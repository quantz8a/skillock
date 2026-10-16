"""Constraint solver for `skillock optimize`."""

from __future__ import annotations

from skillock.graph import build_graph


def solve(skills, options, graph=None):
    """Pick a maximal installable subset.

    Lexicographic objectives:
      1. maximize keep count
      2. minimize startup tokens
      3. stable path order among ties
    """
    from skillock.engine import (
        Drop,
        Plan,
        _concrete,
        _content_words,
        _fits_harness,
        _intersection,
        _jaccard,
        _merged_pins,
        _spec_reason,
        estimate_tokens,
        intersect,
        pins_from_metadata,
        pins_from_text,
        ranges_overlap,
        satisfies,
    )

    tokenizer = getattr(options, "tokenizer", "budget") or "budget"
    strict = getattr(options, "strict_conflicts", False)

    candidates = []
    dropped = []
    for skill in skills:
        reason = _spec_reason(skill)
        if reason is not None:
            dropped.append(Drop(skill, reason[0], reason[1]))
            continue
        pinmap = _merged_pins(skill)
        if pinmap is None:
            dropped.append(Drop(skill, "pin-unsatisfiable", "pins inside this skill cannot all hold"))
            continue
        if options.harness and not _fits_harness(pinmap, options.harness):
            outside = []
            for product, version in sorted(options.harness.items()):
                pin = pinmap.get(product)
                if pin is not None and not satisfies(version, pin.range):
                    outside.append(f"installed {product} {version} is outside {pin.raw}")
            dropped.append(Drop(skill, "pin-drift", "; ".join(outside)))
            continue
        candidates.append(skill)

    pin_pairs = _pin_pairs(candidates, pins_from_text, pins_from_metadata, ranges_overlap, intersect)
    if graph is None:
        graph = build_graph(candidates, _content_words, _jaccard, pin_conflict_pairs=pin_pairs)

    hard_edges = [(e.left, e.right, e) for e in graph.edges if e.hard or (strict and not e.hard)]
    n = len(candidates)
    if n == 0:
        return _finish([], dropped, options, tokenizer, Plan, _merged_pins, _intersection, _concrete, estimate_tokens)

    if n <= 20:
        best = _enumerate(candidates, hard_edges, options, tokenizer, _merged_pins, _intersection, estimate_tokens)
    else:
        best = _branch_bound(candidates, hard_edges, options, tokenizer, _merged_pins, _intersection, estimate_tokens)

    kept_set = set(best)
    for i, skill in enumerate(candidates):
        if i in kept_set:
            continue
        reason, detail = _drop_reason(i, hard_edges, graph, candidates, options, kept_set, _merged_pins, _fits_harness)
        dropped.append(Drop(skill, reason, detail))

    kept = [candidates[i] for i in best]
    by_name = {}
    final_kept = []
    for skill in sorted(kept, key=lambda s: str(s.path)):
        if skill.name in by_name:
            dropped.append(
                Drop(skill, "duplicate-name", f"kept {by_name[skill.name].path} for name `{skill.name}`")
            )
            continue
        by_name[skill.name] = skill
        final_kept.append(skill)

    while len(final_kept) > 1 and _startup_sum(final_kept, tokenizer, estimate_tokens) > options.startup_budget:
        final_kept.sort(key=lambda skill: (-_token_startup(skill, tokenizer, estimate_tokens), str(skill.path)))
        skill = final_kept.pop(0)
        dropped.append(
            Drop(
                skill,
                "startup-budget",
                f"startup {_token_startup(skill, tokenizer, estimate_tokens)} tokens, removed to fit {options.startup_budget}",
            )
        )

    final_kept.sort(key=lambda skill: str(skill.path))
    dropped.sort(key=lambda item: (item.reason, str(item.skill.path)))
    return _finish(final_kept, dropped, options, tokenizer, Plan, _merged_pins, _intersection, _concrete, estimate_tokens)


def _token_startup(skill, tokenizer, estimate_tokens):
    return estimate_tokens(skill.name, tokenizer) + estimate_tokens(skill.description, tokenizer)


def _startup_sum(skills, tokenizer, estimate_tokens):
    return sum(_token_startup(s, tokenizer, estimate_tokens) for s in skills)


def _pin_pairs(skills, pins_from_text, pins_from_metadata, ranges_overlap, intersect):
    owned = []
    for idx, skill in enumerate(skills):
        collected = []
        if skill.compatibility:
            collected.extend(pins_from_text(skill.compatibility))
        collected.extend(pins_from_metadata(skill.metadata))
        by_product = {}
        for pin in collected:
            if "unsatisfiable" in pin.raw:
                continue
            prev = by_product.get(pin.product)
            if prev is None:
                by_product[pin.product] = {
                    "index": idx,
                    "range": pin.range,
                    "raw": pin.raw,
                    "product": pin.product,
                    "skill": skill.name,
                }
            else:
                merged = intersect(prev["range"], pin.range)
                if merged is None:
                    continue
                prev["range"] = merged
                prev["raw"] = f"{prev['raw']}, {pin.raw}"
        owned.extend(by_product.values())
    pairs = []
    grouped = {}
    for pin in owned:
        grouped.setdefault(pin["product"], []).append(pin)
    for product, group in grouped.items():
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                if not ranges_overlap(group[i]["range"], group[j]["range"]):
                    reason = (
                        f"{product} pins do not overlap: {group[i]['skill']} wants {group[i]['raw']}, "
                        f"{group[j]['skill']} wants {group[j]['raw']}"
                    )
                    pairs.append((group[i]["index"], group[j]["index"], reason))
    return pairs


def _feasible(mask, n, hard_edges, candidates, options, tokenizer, _merged_pins, _intersection, estimate_tokens):
    for a, b, _edge in hard_edges:
        if (mask & (1 << a)) and (mask & (1 << b)):
            return False
    chosen = [i for i in range(n) if mask & (1 << i)]
    names = {}
    for i in chosen:
        name = candidates[i].name
        if name in names:
            return False
        names[name] = i
    if chosen:
        pinmaps = [_merged_pins(candidates[i]) for i in chosen]
        if _intersection(pinmaps) is None:
            return False
    startup = sum(_token_startup(candidates[i], tokenizer, estimate_tokens) for i in chosen)
    if startup > options.startup_budget:
        return False
    return True


def _enumerate(candidates, hard_edges, options, tokenizer, _merged_pins, _intersection, estimate_tokens):
    n = len(candidates)
    best_mask = 0
    best_key = (-1, 10**18, "")
    for mask in range(1 << n):
        if not _feasible(mask, n, hard_edges, candidates, options, tokenizer, _merged_pins, _intersection, estimate_tokens):
            continue
        chosen = [i for i in range(n) if mask & (1 << i)]
        count = len(chosen)
        startup = sum(_token_startup(candidates[i], tokenizer, estimate_tokens) for i in chosen)
        pathkey = ",".join(sorted(str(candidates[i].path) for i in chosen))
        key = (-count, startup, pathkey)
        if key < best_key:
            best_key = key
            best_mask = mask
    return [i for i in range(n) if best_mask & (1 << i)]


def _branch_bound(candidates, hard_edges, options, tokenizer, _merged_pins, _intersection, estimate_tokens):
    order = sorted(
        range(len(candidates)),
        key=lambda i: (_token_startup(candidates[i], tokenizer, estimate_tokens), str(candidates[i].path)),
    )
    n = len(candidates)
    best = []
    best_key = (-1, 10**18, "")

    def rec(idx, chosen):
        nonlocal best, best_key
        if idx == n:
            mask = 0
            for i in chosen:
                mask |= 1 << i
            if not _feasible(
                mask, n, hard_edges, candidates, options, tokenizer, _merged_pins, _intersection, estimate_tokens
            ):
                return
            count = len(chosen)
            startup = sum(_token_startup(candidates[i], tokenizer, estimate_tokens) for i in chosen)
            pathkey = ",".join(sorted(str(candidates[i].path) for i in chosen))
            key = (-count, startup, pathkey)
            if key < best_key:
                best_key = key
                best = list(chosen)
            return
        rec(idx + 1, chosen)
        i = order[idx]
        conflict = False
        for a, b, _ in hard_edges:
            if (a == i and b in chosen) or (b == i and a in chosen):
                conflict = True
                break
        if not conflict:
            name = candidates[i].name
            if any(candidates[j].name == name for j in chosen):
                conflict = True
        if not conflict:
            chosen.append(i)
            rec(idx + 1, chosen)
            chosen.pop()

    rec(0, [])
    return best


def _drop_reason(index, hard_edges, graph, candidates, options, kept_set, _merged_pins, _fits_harness):
    name = candidates[index].name
    for other in kept_set:
        if candidates[other].name == name:
            return "duplicate-name", f"kept {candidates[other].path} for name `{name}`"
    for a, b, edge in hard_edges:
        if index in (a, b):
            other = b if a == index else a
            if other in kept_set:
                return edge.kind, f"{edge.id}: removed so the remaining set stays feasible"
    for edge in graph.edges:
        if index in (edge.left, edge.right):
            other = edge.right if edge.left == index else edge.left
            if other in kept_set:
                return edge.kind, f"{edge.id}: removed while optimizing keep/startup"
    pinmap = _merged_pins(candidates[index])
    if options.harness and pinmap is not None and not _fits_harness(pinmap, options.harness):
        return "pin-drift", "outside installed harness"
    return "optimize", "not in maximal feasible set"


def _finish(kept, dropped, options, tokenizer, Plan, _merged_pins, _intersection, _concrete, estimate_tokens):
    pinmaps = [_merged_pins(skill) for skill in kept]
    resolved = _intersection(pinmaps) or {}
    chosen = {}
    for product, span in sorted(resolved.items()):
        installed = options.harness.get(product)
        version = _concrete(span, installed)
        if version is not None:
            chosen[product] = version
    startup = sum(_token_startup(skill, tokenizer, estimate_tokens) for skill in kept)
    body = sum(estimate_tokens(skill.body, tokenizer) for skill in kept)
    over_body = [
        skill for skill in kept if estimate_tokens(skill.body, tokenizer) > options.body_budget
    ]
    over_body.sort(key=lambda skill: (-estimate_tokens(skill.body, tokenizer), str(skill.path)))
    dropped.sort(key=lambda item: (item.reason, str(item.skill.path)))
    return Plan(kept, dropped, chosen, startup, body, over_body)

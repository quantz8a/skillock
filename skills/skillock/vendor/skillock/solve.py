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
        risk = _risk_reason(skill, options)
        if risk is not None:
            dropped.append(Drop(skill, risk[0], risk[1]))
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

    best = _branch_bound(candidates, hard_edges, options, tokenizer, _merged_pins, intersect, estimate_tokens)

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


def _risk_reason(skill, options):
    """Error-level dangerous instructions make a skill unsafe to keep."""
    if getattr(options, "keep_risky", False):
        return None
    from skillock.risk import message, scan_skill

    display = str(skill.path).replace("\\", "/")
    for hit in scan_skill(skill):
        if hit["level"] == "error":
            return hit["code"], message(display, hit)
    return None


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


def _branch_bound(candidates, hard_edges, options, tokenizer, _merged_pins, intersect, estimate_tokens):
    """Exact branch-and-bound for the lexicographic optimize objectives.

    Objectives: keep as many skills as possible, then spend the fewest startup
    tokens, then prefer the lexicographically smallest sorted list of skill
    paths. Each node is pruned with an optimistic count bound (the cheapest
    compatible remaining skills that fit the budget, capped by a greedy
    clique cover of their conflict graph), then a token bound and a
    path-order bound when only a tie is left.
    """
    n = len(candidates)
    tokens = [_token_startup(skill, tokenizer, estimate_tokens) for skill in candidates]
    pinmaps = [_merged_pins(skill) for skill in candidates]

    # Hard conflicts: solver edges plus duplicate names (keep at most one).
    conflict = [0] * n
    for a, b, _edge in hard_edges:
        if a != b:
            conflict[a] |= 1 << b
            conflict[b] |= 1 << a
    by_name = {}
    for index, skill in enumerate(candidates):
        by_name.setdefault(skill.name, []).append(index)
    for group in by_name.values():
        if len(group) < 2:
            continue
        bits = 0
        for index in group:
            bits |= 1 << index
        for index in group:
            conflict[index] |= bits ^ (1 << index)

    # Smaller paths get higher bits, so maximizing the lex mask over
    # equal-size sets picks the lexicographically smallest sorted path list.
    by_path = sorted(range(n), key=lambda index: str(candidates[index].path))
    path_rank = [0] * n
    lex_bit = [0] * n
    for rank, index in enumerate(by_path):
        path_rank[index] = rank
        lex_bit[index] = 1 << (n - 1 - rank)

    # Cheapest first finds a strong incumbent early.
    order = sorted(range(n), key=lambda index: (tokens[index], path_rank[index]))

    budget = options.startup_budget
    best_count = -1
    best_tokens = 0
    best_lex = -1
    best = []

    def clique_cover(mask):
        """Greedy partition of mask into cliques; any independent set takes at most one per clique."""
        cliques = 0
        remaining = mask
        while remaining:
            first = remaining & -remaining
            vertex = first.bit_length() - 1
            clique = first
            candidates = conflict[vertex] & remaining
            while candidates:
                pick = candidates & -candidates
                other = pick.bit_length() - 1
                clique |= pick
                candidates &= conflict[other]
            remaining &= ~clique
            cliques += 1
        return cliques

    def pin_compatible(index, merged):
        for product, pin in pinmaps[index].items():
            current = merged.get(product)
            if current is not None and intersect(current, pin.range) is None:
                return False
        return True

    def merge_pins(index, merged):
        updated = dict(merged)
        for product, pin in pinmaps[index].items():
            current = updated.get(product)
            if current is None:
                updated[product] = pin.range
            else:
                both = intersect(current, pin.range)
                if both is None:
                    return None
                updated[product] = both
        return updated

    def search(position, count, spent, chosen_mask, chosen_lex, merged, chosen):
        nonlocal best_count, best_tokens, best_lex, best
        if (
            count > best_count
            or (
                count == best_count
                and (spent < best_tokens or (spent == best_tokens and chosen_lex > best_lex))
            )
        ):
            best_count = count
            best_tokens = spent
            best_lex = chosen_lex
            best = list(chosen)

        if position == n:
            return
        left = budget - spent

        free = []
        free_mask = 0
        free_conflicts = 0
        for later in range(position, n):
            index = order[later]
            if conflict[index] & chosen_mask:
                continue
            if tokens[index] > left:
                continue
            if not pin_compatible(index, merged):
                continue
            free.append(index)
            free_mask |= 1 << index
            free_conflicts |= conflict[index]

        free_tokens = sorted(tokens[index] for index in free)
        affordable = 0
        running = 0
        for cost in free_tokens:
            if running + cost > left:
                break
            running += cost
            affordable += 1
        if count + affordable < best_count:
            return
        if free_conflicts:
            upper = count + min(affordable, clique_cover(free_mask))
        else:
            upper = count + affordable
        if upper < best_count:
            return
        if upper == best_count:
            need = best_count - count
            if need <= 0:
                return
            extra = sum(free_tokens[:need])
            if spent + extra > best_tokens:
                return
            if spent + extra == best_tokens:
                top = sorted(free, key=lambda index: path_rank[index])[:need]
                optimistic = chosen_lex
                for index in top:
                    optimistic |= lex_bit[index]
                if optimistic <= best_lex:
                    return

        index = order[position]
        if not (conflict[index] & chosen_mask) and tokens[index] <= left:
            updated = merge_pins(index, merged)
            if updated is not None:
                chosen.append(index)
                search(
                    position + 1,
                    count + 1,
                    spent + tokens[index],
                    chosen_mask | (1 << index),
                    chosen_lex | lex_bit[index],
                    updated,
                    chosen,
                )
                chosen.pop()
        search(position + 1, count, spent, chosen_mask, chosen_lex, merged, chosen)

    search(0, 0, 0, 0, 0, {}, [])
    return sorted(best)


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
    lock_harness = dict(options.harness)
    lock_harness.update(chosen)
    return Plan(kept, dropped, chosen, startup, body, over_body, tokenizer,
                startup_budget=options.startup_budget,
                body_budget=options.body_budget,
                lock_harness=lock_harness)

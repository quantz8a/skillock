"""Prompt-prefix order for KV-cache hits.

A harness loads every skill name and description before it picks one. That
text is a prefix: the cache hits only while the next skill is the same
bytes as last time. A changed skill in the middle throws away every token
after it. Layout keeps unchanged skills in their previous order and moves
changed or new skills to the end.
"""

from __future__ import annotations

from dataclasses import dataclass

from skillock.engine import Finding, Summary, estimate_tokens


@dataclass
class Slot:
    path: str
    name: str
    sha256: str
    startup_tokens: int
    skill: object = None


@dataclass
class CacheStatus:
    hit_tokens: int
    total_tokens: int
    stable_tokens: int
    ordered: list
    unchanged: list
    changed: list
    new: list
    finding: Finding | None


def slots_from_skills(skills, path_of, tokenizer="budget"):
    found = []
    for skill in skills:
        startup = getattr(skill, "startup_tokens", None)
        if startup is None:
            startup = estimate_tokens(skill.name, tokenizer) + estimate_tokens(skill.description, tokenizer)
        found.append(
            Slot(
                path=path_of(skill),
                name=skill.name,
                sha256=skill.sha256,
                startup_tokens=startup,
                skill=skill,
            )
        )
    return found


def cache_prefix(slots, lock):
    """Compare a locked prompt order with the skills on disk.

    ``lock`` entries need ``path``, ``sha256``, and ``name``, in prompt order.
    """
    by_path = {slot.path: slot for slot in slots}
    total = sum(slot.startup_tokens for slot in slots)
    hit = []
    break_at = None
    for index, entry in enumerate(lock):
        slot = by_path.get(entry["path"])
        if slot is None or slot.sha256 != entry["sha256"]:
            break_at = index
            break
        hit.append(slot)
    stranded = None
    break_name = None
    if break_at is not None:
        break_name = lock[break_at].get("name") or lock[break_at]["path"]
        for entry in lock[break_at + 1 :]:
            slot = by_path.get(entry["path"])
            if slot is not None and slot.sha256 == entry["sha256"]:
                stranded = slot
                break
    unchanged = []
    changed = []
    seen = set()
    for entry in lock:
        slot = by_path.get(entry["path"])
        if slot is None:
            continue
        seen.add(entry["path"])
        if slot.sha256 == entry["sha256"]:
            unchanged.append(slot)
        else:
            changed.append(slot)
    fresh = [slot for slot in slots if slot.path not in seen]
    fresh.sort(key=lambda slot: slot.path)
    ordered = unchanged + changed + fresh
    finding = None
    if stranded is not None:
        finding = Finding(
            "warning",
            "cache-order",
            "prefix holds {hit} of {total} startup tokens; {break_name} breaks the cache before unchanged {stranded}. run `skillock layout`".format(
                hit=sum(slot.startup_tokens for slot in hit),
                total=total,
                break_name=break_name,
                stranded=stranded.name or stranded.path,
            ),
        )
    return CacheStatus(
        hit_tokens=sum(slot.startup_tokens for slot in hit),
        total_tokens=total,
        stable_tokens=sum(slot.startup_tokens for slot in unchanged),
        ordered=ordered,
        unchanged=unchanged,
        changed=changed,
        new=fresh,
        finding=finding,
    )


def summaries_in_order(status, tokenizer="budget"):
    rows = []
    for slot in status.ordered:
        skill = slot.skill
        body = getattr(skill, "body_tokens", None)
        if body is None and skill is not None and hasattr(skill, "body"):
            body = estimate_tokens(skill.body, tokenizer)
        rows.append(
            Summary(
                slot.name,
                getattr(skill, "path", slot.path),
                slot.sha256,
                slot.startup_tokens,
                body or 0,
            )
        )
    return rows


def render_layout(status):
    lines = [
        "layout · cache hit {hit}/{total} startup tokens · stable front {stable} tokens · dirty {dirty}\n".format(
            hit=status.hit_tokens,
            total=status.total_tokens,
            stable=status.stable_tokens,
            dirty=len(status.changed) + len(status.new),
        )
    ]
    if status.unchanged:
        lines.append("\nstable prefix\n")
        for slot in status.unchanged:
            lines.append(f"  {slot.startup_tokens:6}  {slot.name}  {slot.path}\n")
    if status.changed or status.new:
        lines.append("\nafter the prefix\n")
        for slot in status.changed + status.new:
            lines.append(f"  {slot.startup_tokens:6}  {slot.name}  {slot.path}\n")
    if status.finding:
        lines.append("\n")
        lines.append(f"{status.finding.level}  {status.finding.code}  {status.finding.message}\n")
    return "".join(lines)

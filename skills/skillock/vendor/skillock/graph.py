"""Conflict graph over installed skills: soft edges + hard pin edges."""

from __future__ import annotations

from dataclasses import dataclass, field

# Tool families that clash when both sides declare them.
TOOL_FAMILIES = {
    "shell": {"bash", "shell", "terminal", "exec"},
    "write": {"write", "edit", "apply_patch", "applypatch", "strreplace", "create"},
    "readonly": {"readonly", "read-only", "read_only", "read", "grep", "glob", "search"},
}

_NORMALIZED_FAMILIES = {
    family: {member.replace("-", "").replace("_", "") for member in members}
    for family, members in TOOL_FAMILIES.items()
}

# Pairs of families that should not co-activate.
FAMILY_CLASHES = (("shell", "readonly"), ("write", "readonly"))

# Opposite path intents in skill bodies (phrase → polarity).
PATH_INTENTS = (
    (("force push", "git push --force", "git push -f"), "force-push"),
    (("never force push", "do not force push", "don't force push", "禁止 force push"), "no-force-push"),
    (("always commit", "must commit", "git commit", "提交到当前分支"), "commit"),
    (("never commit", "do not commit", "don't commit", "不要提交", "禁止提交"), "no-commit"),
    (("delete lock", "remove lock", "rm lock", "删除 lock"), "delete-lock"),
    (("keep lock", "do not delete lock", "don't delete lock", "保留 lock"), "keep-lock"),
)

PATH_OPPOSITES = {
    ("force-push", "no-force-push"),
    ("commit", "no-commit"),
    ("delete-lock", "keep-lock"),
}


@dataclass
class Edge:
    kind: str
    hard: bool
    left: int
    right: int
    reason: str
    id: str = ""

    def __post_init__(self):
        if not self.id:
            a, b = sorted((self.left, self.right))
            self.id = f"{self.kind}:{a}↔{b}"


@dataclass
class Graph:
    edges: list = field(default_factory=list)
    nodes: list = field(default_factory=list)

    @property
    def hard_count(self):
        return sum(1 for edge in self.edges if edge.hard)

    @property
    def soft_count(self):
        return len(self.edges) - self.hard_count

    def to_dict(self, skills):
        return {
            "hard": self.hard_count,
            "soft": self.soft_count,
            "edges": [
                {
                    "id": edge.id,
                    "kind": edge.kind,
                    "hard": edge.hard,
                    "left": _node(skills, edge.left),
                    "right": _node(skills, edge.right),
                    "reason": edge.reason,
                }
                for edge in self.edges
            ],
        }


def _node(skills, index):
    skill = skills[index]
    return {"index": index, "name": skill.name, "path": str(skill.path).replace("\\", "/")}


def _label(skill):
    return skill.name or str(skill.path).replace("\\", "/")


def _pair_label(left, right):
    if left.name and left.name == right.name:
        return str(left.path).replace("\\", "/"), str(right.path).replace("\\", "/")
    return _label(left), _label(right)


def _derive(skill, content_words):
    """Per-skill text work, done once instead of once per pair."""
    lines = []
    for sentence in _sentences(skill.body):
        polarity = _polarity(sentence)
        if polarity is None:
            continue
        words = content_words(sentence)
        if len(words) < 3:
            continue
        lines.append((polarity, words, sentence[:120]))
    return {
        "words": content_words(f"{skill.name} {skill.description}"),
        "lines": lines,
        "tools": _tool_families(getattr(skill, "allowed_tools", None)),
        "paths": _path_intents(skill.body),
    }


def build_graph(skills, content_words, jaccard, pin_conflict_pairs=None):
    """Build the conflict graph.

    ``pin_conflict_pairs`` is an optional list of (i, j, reason) hard edges from pin analysis.
    Soft edges: trigger-overlap, instruction-conflict, tool-clash, path-conflict.
    """
    edges = []
    seen = set()

    def add(edge: Edge):
        key = (edge.kind, min(edge.left, edge.right), max(edge.left, edge.right), edge.reason)
        if key in seen:
            return
        seen.add(key)
        edges.append(edge)

    derived = [_derive(skill, content_words) for skill in skills]

    for i in range(len(skills)):
        for j in range(i + 1, len(skills)):
            _trigger_overlap(skills, derived, i, j, jaccard, add)
            _instruction_conflict(skills, derived, i, j, jaccard, add)
            _tool_clash(skills, derived, i, j, add)
            _path_conflict(skills, derived, i, j, add)

    for i, j, reason in pin_conflict_pairs or ():
        add(Edge("pin-conflict", True, i, j, reason))

    edges.sort(key=lambda e: (0 if e.hard else 1, e.kind, e.id, e.reason))
    nodes = [_node(skills, index) for index in range(len(skills))]
    return Graph(edges, nodes)


def _trigger_overlap(skills, derived, i, j, jaccard, add):
    left, right = skills[i], skills[j]
    words_i = derived[i]["words"]
    words_j = derived[j]["words"]
    if len(words_i) < 6 or len(words_j) < 6:
        return
    score, shared = jaccard(words_i, words_j)
    if len(shared) >= 4 and score >= 0.5:
        a, b = _pair_label(left, right)
        add(
            Edge(
                "trigger-overlap",
                False,
                i,
                j,
                f"{a} and {b} may activate on the same request (shared: {', '.join(shared[:8])})",
            )
        )


def _polarity(sentence):
    lower = sentence.lower()
    forbid_en = any(phrase in lower for phrase in ("must not", "do not", "don't", "never"))
    require_en = ("always" in lower or "must" in lower) and "must not" not in lower
    forbid_zh = any(phrase in sentence for phrase in ("禁止", "不要", "绝不", "切勿"))
    require_zh = any(phrase in sentence for phrase in ("必须", "永远", "务必", "应当"))
    forbid = forbid_en or forbid_zh
    require = require_en or require_zh
    if require == forbid:
        return None
    return "require" if require else "forbid"


def _sentences(body):
    out = []
    start = 0
    for i, ch in enumerate(body):
        if ch in ".!?\n。！？":
            sentence = body[start:i].strip()
            if sentence:
                out.append(sentence)
            start = i + 1
    tail = body[start:].strip()
    if tail:
        out.append(tail)
    return out


def _instruction_conflict(skills, derived, i, j, jaccard, add):
    for left in derived[i]["lines"]:
        for right in derived[j]["lines"]:
            if left[0] == right[0]:
                continue
            score, shared = jaccard(left[1], right[1])
            if len(shared) >= 3 and score >= 0.6:
                add(
                    Edge(
                        "instruction-conflict",
                        False,
                        i,
                        j,
                        f"{_label(skills[i])} says \"{left[2]}\", "
                        f"{_label(skills[j])} says \"{right[2]}\"",
                    )
                )


def _tool_families(tools):
    found = set()
    for tool in tools or []:
        key = tool.strip().lower().replace("-", "").replace("_", "")
        # also try with hyphens
        raw = tool.strip().lower()
        for family, members in TOOL_FAMILIES.items():
            if key in _NORMALIZED_FAMILIES[family] or raw in members:
                found.add(family)
    return found


def _tool_clash(skills, derived, i, j, add):
    left = derived[i]["tools"]
    right = derived[j]["tools"]
    if not left or not right:
        return
    for a, b in FAMILY_CLASHES:
        if (a in left and b in right) or (b in left and a in right):
            la, lb = _pair_label(skills[i], skills[j])
            add(
                Edge(
                    "tool-clash",
                    False,
                    i,
                    j,
                    f"{la} allows {a} tools while {lb} allows {b} tools",
                )
            )


def _path_intents(body):
    lower = body.lower()
    found = set()
    for phrases, intent in PATH_INTENTS:
        for phrase in phrases:
            if phrase.isascii():
                if phrase in lower:
                    found.add(intent)
                    break
            elif phrase in body:
                found.add(intent)
                break
    return found


def _path_conflict(skills, derived, i, j, add):
    left = derived[i]["paths"]
    right = derived[j]["paths"]
    for a, b in PATH_OPPOSITES:
        if (a in left and b in right) or (b in left and a in right):
            la, lb = _pair_label(skills[i], skills[j])
            add(
                Edge(
                    "path-conflict",
                    False,
                    i,
                    j,
                    f"{la} and {lb} give opposite path intents ({a} vs {b})",
                )
            )


def edges_to_findings(graph, Finding):
    """Convert graph edges into Finding objects (code = edge kind)."""
    findings = []
    for edge in graph.edges:
        level = "error" if edge.hard else "warning"
        findings.append(Finding(level, edge.kind, edge.reason))
    return findings

"""Checks shared with the Rust build: tokens, pins, overlap, contradictions."""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path

PRODUCTS = (
    ("deepseek harness", "dsh"),
    ("deepseek-harness", "dsh"),
    ("deepseek", "dsh"),
    ("dsh", "dsh"),
    ("claude code", "claude"),
    ("claude-code", "claude"),
    ("open claw", "openclaw"),
    ("openclaw", "openclaw"),
    ("open code", "opencode"),
    ("opencode", "opencode"),
    ("codex", "codex"),
    ("gemini", "gemini"),
    ("hermes", "hermes"),
    ("kiro", "kiro"),
    ("claude", "claude"),
)

STOPWORDS = {
    "a", "an", "the", "and", "or", "to", "for", "of", "in", "on", "with", "when", "use", "used",
    "using", "user", "users", "this", "that", "from", "into", "by", "is", "are", "be", "as", "at",
    "it", "if", "do", "does", "skill", "skills", "agent", "agents", "you", "your", "they", "their",
    "not", "than", "then", "so", "can", "its", "per",
}

SKIP_DIRS = {".git", "target", "node_modules"}

# DeepSeek Harness ignores a whole skill file when its frontmatter uses one of
# these legacy invocation fields, or gives a current one a non-boolean value.
DSH_LEGACY_INVOCATION_KEYS = ("disableModelInvocation", "modelInvocable", "userInvocable")
DSH_INVOCATION_KEYS = ("disable-model-invocation", "user-invocable")
DSH_BOOLEAN_VALUES = {"true", "false", "1", "0", "yes", "no", "on", "off"}

# The smallest message size a DeepSeek Harness exec-host connection accepts.
# Discovery over such a connection answers with every skill file of a root, so
# a root above this budget is dropped as a whole.
DSH_EXEC_HOST_MESSAGE_BYTES = 64 * 1024
DSH_ENTRY_OVERHEAD_UNITS = 128


@dataclass
class Version:
    parts: tuple

    @classmethod
    def parse(cls, text):
        raw = text.strip().lstrip("vV")
        if not raw:
            return None
        parts = []
        for piece in raw.split("."):
            if not piece or not piece.isdigit():
                return None
            parts.append(int(piece))
        return cls(tuple(parts)) if parts else None

    def cmp(self, other):
        n = max(len(self.parts), len(other.parts))
        for i in range(n):
            a = self.parts[i] if i < len(self.parts) else 0
            b = other.parts[i] if i < len(other.parts) else 0
            if a != b:
                return -1 if a < b else 1
        return 0

    def __str__(self):
        return ".".join(str(part) for part in self.parts)


@dataclass
class Range:
    min: Version
    max: Version | None


@dataclass
class Pin:
    product: str
    range: Range
    raw: str


def canonical_product(name):
    key = name.strip().lower().replace("_", "-")
    for phrase, ident in PRODUCTS:
        if phrase == key:
            return ident
    return key


def _zero():
    return Version((0,))


def _bump_at(version, index):
    parts = list(version.parts or (0,))
    index = min(index, len(parts) - 1)
    parts = parts[: index + 1]
    parts[index] += 1
    return Version(tuple(parts))


def _bump_last(version):
    return _bump_at(version, max(len(version.parts) - 1, 0))


def _prefix(version):
    return Range(version, _bump_last(version))


def _caret(version):
    if version.parts and version.parts[0] == 0:
        if len(version.parts) > 1 and version.parts[1] == 0:
            cap = _bump_last(version)
        else:
            cap = _bump_at(version, min(1, len(version.parts) - 1))
    else:
        cap = _bump_at(version, 0)
    return Range(version, cap)


def parse_constraint(text):
    s = text.strip()
    op = ""
    rest = s
    for candidate in (">=", "<=", "==", ">", "<", "^"):
        if s.startswith(candidate):
            op = candidate
            rest = s[len(candidate) :].strip()
            break
    version = Version.parse(rest)
    if version is None:
        return None
    if op == ">=":
        return Range(version, None)
    if op == ">":
        return Range(_bump_last(version), None)
    if op == "<":
        return Range(_zero(), version)
    if op == "<=":
        return Range(_zero(), _bump_last(version))
    if op == "^":
        return _caret(version)
    return _prefix(version)


def ranges_overlap(a, b):
    if b.max is not None and a.min.cmp(b.max) >= 0:
        return False
    if a.max is not None and b.min.cmp(a.max) >= 0:
        return False
    return True


def satisfies(version, span):
    if version.cmp(span.min) < 0:
        return False
    if span.max is not None and version.cmp(span.max) >= 0:
        return False
    return True


def intersect(a, b):
    low = b.min if a.min.cmp(b.min) < 0 else a.min
    if a.max is None:
        high = b.max
    elif b.max is None:
        high = a.max
    else:
        high = a.max if a.max.cmp(b.max) < 0 else b.max
    if high is not None and low.cmp(high) >= 0:
        return None
    return Range(low, high)


def _take_constraint(text):
    s = text.lstrip(" \t:(")
    if not s:
        return None
    op = ""
    rest = s
    for candidate in (">=", "<=", "==", ">", "<", "^"):
        if s.startswith(candidate):
            op = candidate
            rest = s[len(candidate) :].lstrip()
            break
    rest = rest.lstrip("vV")
    if not rest or not rest[0].isdigit():
        return None
    end = 0
    while end < len(rest) and (rest[end].isdigit() or rest[end] == "."):
        end += 1
    ver = rest[:end].rstrip(".")
    if not ver:
        return None
    span = parse_constraint(f"{op}{ver}")
    if span is None:
        return None
    raw = ver if not op else f"{op}{ver}"
    return span, raw


def pins_from_text(text):
    lower = text.lower()
    pins = []
    i = 0
    while i < len(lower):
        matched = False
        before_ok = i == 0 or not lower[i - 1].isalnum()
        if before_ok:
            for phrase, ident in PRODUCTS:
                end = i + len(phrase)
                if lower.startswith(phrase, i) and (end >= len(lower) or not lower[end].isalnum()):
                    taken = _take_constraint(lower[end:])
                    if taken:
                        span, raw = taken
                        pins.append(Pin(ident, span, f"{ident} {raw}"))
                    i = end
                    matched = True
                    break
        if not matched:
            i += 1
    return pins


def pins_from_metadata(metadata):
    pins = []
    known = {phrase: ident for phrase, ident in PRODUCTS if " " not in phrase}
    known.update({ident: ident for _, ident in PRODUCTS})
    for key, value in metadata.items():
        stripped = key.strip()
        if stripped.startswith("skillock."):
            stripped = stripped[len("skillock.") :]
        if stripped.lower() not in known and canonical_product(stripped) not in {ident for _, ident in PRODUCTS}:
            if stripped.lower() not in {phrase for phrase, _ in PRODUCTS}:
                continue
        if stripped.lower() not in known and stripped.lower() not in {ident for _, ident in PRODUCTS}:
            continue
        product = canonical_product(stripped)
        span = None
        raws = []
        bad = False
        for piece in value.split(","):
            piece = piece.strip()
            if not piece:
                continue
            nxt = parse_constraint(piece)
            if nxt is None:
                continue
            raws.append(piece)
            span = nxt if span is None else intersect(span, nxt)
            if span is None:
                pins.append(Pin(product, Range(_zero(), _zero()), f"{product} unsatisfiable ({value})"))
                bad = True
                break
        if bad or span is None:
            continue
        pins.append(Pin(product, span, f"{key} {','.join(raws)}"))
    return pins


def estimate_tokens(text, tokenizer="budget"):
    if tokenizer == "budget":
        return _estimate_budget(text)
    if tokenizer == "cl100k":
        return _estimate_cl100k(text)
    raise ValueError(f"unknown tokenizer `{tokenizer}` (want budget or cl100k)")


def _estimate_budget(text):
    tokens = 0
    ascii_run = 0
    for ch in text:
        if ch.isascii():
            if ch.isspace():
                tokens += (ascii_run + 3) // 4
                ascii_run = 0
            else:
                ascii_run += 1
        else:
            tokens += (ascii_run + 3) // 4
            ascii_run = 0
            tokens += 1
    return tokens + (ascii_run + 3) // 4


def _estimate_cl100k(text):
    try:
        import tiktoken
    except ImportError as err:
        raise ImportError(
            "tokenizer cl100k needs tiktoken; install with: pip install 'skillock[tokens]'"
        ) from err
    enc = tiktoken.get_encoding("cl100k_base")
    return len(enc.encode(text))


@dataclass
class Frontmatter:
    name: str | None = None
    description: str | None = None
    license: str | None = None
    compatibility: str | None = None
    allowed_tools: list = field(default_factory=list)
    metadata: dict = field(default_factory=dict)
    body: str = ""
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    body_line: int = 1
    dsh_ignored: list = field(default_factory=list)


def _dsh_framing(raw):
    """DeepSeek Harness needs `---` on the very first line of the file."""
    if raw.startswith("\ufeff"):
        return ["a byte-order mark before `---` makes DeepSeek Harness skip the file"]
    if raw[:1] in ("\n", "\r"):
        return ["a blank line before `---` makes DeepSeek Harness skip the file"]
    return []


def parse_document(raw):
    framing = _dsh_framing(raw)
    front, body = _split_frontmatter(raw)
    doc = _parse_frontmatter(front)
    doc.dsh_ignored = framing + doc.dsh_ignored
    lead = len(body) - len(body.lstrip())
    # File line of the first body character, so findings can point at a line.
    doc.body_line = 3 + front.count("\n") + body.count("\n", 0, lead)
    doc.body = body.strip()
    return doc


def _split_frontmatter(raw):
    if raw.startswith("\ufeff"):
        raw = raw[1:]
    raw = raw.lstrip("\n\r")
    if not raw.startswith("---"):
        raise ValueError("missing opening ---")
    rest = raw[3:]
    if rest.startswith("\r"):
        rest = rest[1:]
    if not rest.startswith("\n"):
        raise ValueError("missing newline after opening ---")
    rest = rest[1:]
    offset = 0
    for line in rest.splitlines(keepends=True):
        if line.rstrip("\n\r") == "---":
            return rest[:offset], rest[offset + len(line) :]
        offset += len(line)
    raise ValueError("unclosed frontmatter")


def _parse_frontmatter(front):
    lines = [line.rstrip("\r") for line in front.split("\n")]
    doc = Frontmatter()
    seen = set()
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        if line[:1] in " \t":
            doc.errors.append(f"unexpected indent in frontmatter: {line}")
            i += 1
            continue
        key, value = _split_key(line)
        if key is None:
            doc.errors.append(f"expected key: value, got {line}")
            i += 1
            continue
        if key in seen:
            doc.errors.append(f"duplicate field `{key}`")
        seen.add(key)
        if key in DSH_LEGACY_INVOCATION_KEYS:
            doc.dsh_ignored.append(
                f"frontmatter field `{key}` is unsupported; use `disable-model-invocation` or `user-invocable`"
            )
        elif key in DSH_INVOCATION_KEYS and _unquote(value).strip().lower() not in DSH_BOOLEAN_VALUES:
            doc.dsh_ignored.append(f"frontmatter field `{key}` must be a boolean")
        if value in {">", ">-", ">+", "|", "|-", "|+"}:
            text, i = _read_block(lines, i + 1, value.startswith(">"))
            _assign(doc, key, text)
            continue
        if value == "":
            if key == "metadata":
                meta, i, warnings = _read_metadata(lines, i + 1)
                doc.warnings.extend(warnings)
                doc.metadata.update(meta)
            else:
                i = _skip_nested(lines, i + 1, 0)
            continue
        text, i = _read_plain(lines, i + 1, _unquote(value))
        _assign(doc, key, text)
    doc.dsh_ignored.extend(_yaml_notes(lines))
    return doc


def _split_key(line):
    if ":" not in line:
        return None, None
    key, value = line.split(":", 1)
    key = key.strip()
    if not key or " " in key:
        return None, None
    return key, value.strip()


def _unquote(value):
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] == '"':
        inner = value[1:-1]
        out = []
        i = 0
        while i < len(inner):
            if inner[i] == "\\" and i + 1 < len(inner):
                nxt = inner[i + 1]
                out.append({"n": "\n", "t": "\t"}.get(nxt, nxt))
                i += 2
            else:
                out.append(inner[i])
                i += 1
        return "".join(out)
    if len(value) >= 2 and value[0] == value[-1] == "'":
        return value[1:-1].replace("''", "'")
    return value


# DeepSeek Harness parses frontmatter with a real YAML parser and drops the
# whole skill on any syntax error. Skillock reads a YAML subset, so these
# checks name the constructs that make the two disagree.
YAML_PLAIN_INDICATORS = "@%`,]}*"
YAML_PLAIN_PAIRS = ("-", "?", ":")


def _yaml_notes(lines):
    """Frontmatter constructs DeepSeek Harness's YAML parser rejects."""
    notes = []
    for line in lines:
        indent = line[: len(line) - len(line.lstrip(" \t"))]
        if "\t" in indent:
            notes.append("frontmatter indentation uses a tab, which YAML does not allow")
            break
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip() or line[:1] in " \t":
            i += 1
            continue
        key, value = _split_key(line)
        if key is None:
            i += 1
            continue
        chunk, i = _yaml_chunk(lines, i + 1, value)
        if value[:1] in ("|", ">"):
            bad = _yaml_block_header(value)
            if bad:
                notes.append(bad)
            continue
        if value:
            notes.extend(_yaml_scalar_notes(chunk))
    return notes


def _yaml_chunk(lines, start, value):
    """The value with its indented continuation lines, and the next line."""
    chunk = [value]
    i = start
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            chunk.append("")
            i += 1
            continue
        if line[:1] not in " \t":
            break
        chunk.append(line.strip())
        i += 1
    while chunk and chunk[-1] == "":
        chunk.pop()
    return chunk, i


def _yaml_block_header(value):
    rest = value[1:]
    if rest[:1] in ("+", "-"):
        rest = rest[1:]
    while rest[:1].isdigit():
        rest = rest[1:]
    rest = rest.strip()
    if rest and not rest.startswith("#"):
        return f"block scalar header `{value}` has extra characters"
    return None


def _yaml_scalar_notes(chunk):
    first = chunk[0]
    if first[:1] == "#":
        return ["an unquoted `#` starts a YAML comment, so the field is empty"]
    if first[:1] in ('"', "'"):
        return _yaml_quoted_notes(chunk)
    if first[:1] in ("[", "{"):
        return _yaml_flow_notes(chunk)
    if first[:1] in YAML_PLAIN_INDICATORS:
        return [f"an unquoted value cannot start with `{first[0]}` in YAML"]
    if first[:1] in YAML_PLAIN_PAIRS and (len(first) == 1 or first[1] in " \t"):
        return [f"an unquoted value cannot start with `{first[0]}` in YAML"]
    for piece in chunk:
        text = _strip_yaml_comment(piece).rstrip()
        if not text:
            continue
        if text.endswith(":") or ": " in text or ":\t" in text:
            return ["an unquoted `:` followed by a space starts a nested mapping in YAML"]
    return []


def _strip_yaml_comment(text):
    if text.startswith("#"):
        return ""
    for i in range(1, len(text)):
        if text[i] == "#" and text[i - 1] in " \t":
            return text[:i]
    return text


def _yaml_closing_quote(text, quote):
    i = 1
    while i < len(text):
        ch = text[i]
        if quote == '"' and ch == "\\":
            i += 2
            continue
        if ch == quote:
            if quote == "'" and i + 1 < len(text) and text[i + 1] == "'":
                i += 2
                continue
            return i
        i += 1
    return None


def _yaml_quoted_notes(chunk):
    joined = "\n".join(chunk)
    end = _yaml_closing_quote(joined, joined[0])
    if end is None:
        return ["the quoted value never closes"]
    for line in joined[end + 1 :].split("\n"):
        if _strip_yaml_comment(line.strip()).strip():
            return ["text after the closing quote"]
    return []


def _yaml_flow_notes(chunk):
    joined = "\n".join(chunk)
    depth = 0
    quote = None
    i = 0
    while i < len(joined):
        ch = joined[i]
        if quote:
            if quote == '"' and ch == "\\":
                i += 2
                continue
            if ch == quote:
                if quote == "'" and i + 1 < len(joined) and joined[i + 1] == "'":
                    i += 2
                    continue
                quote = None
            i += 1
            continue
        if ch in '"\'':
            quote = ch
            i += 1
            continue
        if ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
            if depth == 0:
                for line in joined[i + 1 :].split("\n"):
                    if _strip_yaml_comment(line.strip()).strip():
                        return ["text after the closing bracket"]
                return []
        i += 1
    return ["the flow collection never closes"]


# Keys DeepSeek Harness rejects and the current field each one maps to.
LEGACY_INVOCATION_FIXES = (
    ("modelInvocable", "disable-model-invocation", True),
    ("disableModelInvocation", "disable-model-invocation", False),
    ("userInvocable", "user-invocable", False),
)
YAML_BOOLEAN_TRUE = {"true", "1", "yes", "on"}
YAML_BOOLEAN_FALSE = {"false", "0", "no", "off"}
YAML_FIXABLE_NOTES = (
    "an unquoted `#` starts a YAML comment",
    "an unquoted value cannot start with",
    "an unquoted `:` followed by a space",
)


def fix_document(raw):
    """Rewrite deterministic frontmatter problems DeepSeek Harness rejects.

    Returns (text, changes) where changes is a list of human-readable edit
    descriptions. Files with no fixable problem come back unchanged.
    """
    changes = []
    has_bom = raw.startswith("\ufeff")
    body = raw[1:] if has_bom else raw
    candidate = body.lstrip("\r\n")
    if not candidate.startswith("---"):
        return raw, changes
    first_line = candidate.split("\n", 1)[0].rstrip("\r")
    if first_line != "---":
        return raw, changes
    base_lines = candidate.split("\n")
    close = None
    for index in range(1, len(base_lines)):
        if base_lines[index].rstrip("\r") == "---":
            close = index
            break
    if close is None:
        return raw, changes
    text = candidate
    if has_bom:
        changes.append("removed the byte-order mark before ---")
    if len(text) != len(body):
        changes.append("removed blank lines before ---")
    lines = text.split("\n")
    front = [line.rstrip("\r") for line in lines[1:close]]
    keys = set()
    for line in front:
        if not line.strip() or line[:1] in (" ", "\t"):
            continue
        key, _value = _split_key(line)
        if key is not None:
            keys.add(key)
    for offset, line in enumerate(front):
        if not line.strip() or line[:1] in (" ", "\t"):
            continue
        key, value = _split_key(line)
        if key is None or value == "":
            continue
        line_index = 1 + offset
        cr = "\r" if lines[line_index].endswith("\r") else ""
        converted = _fix_legacy_key(key, value, keys)
        if converted is not None:
            new_key, new_value = converted
            bare_line = lines[line_index][:-1] if cr else lines[line_index]
            colon = bare_line.index(":")
            if new_value != value:
                lines[line_index] = f"{new_key}: {new_value}{cr}"
            else:
                lines[line_index] = f"{new_key}:{bare_line[colon + 1:]}{cr}"
            keys.add(new_key)
            changes.append(
                f"line {offset + 2}: renamed legacy field `{key}` to `{new_key}`"
            )
            continue
        chunk, _next = _yaml_chunk(front, offset + 1, value)
        if len(chunk) != 1:
            continue
        notes = _yaml_scalar_notes(chunk)
        if not notes or not any(note.startswith(YAML_FIXABLE_NOTES) for note in notes):
            continue
        fixed_value = "'" + value.replace("'", "''") + "'"
        lines[line_index] = f"{key}: {fixed_value}{cr}"
        changes.append(f"line {offset + 2}: quoted the frontmatter value of `{key}`")
    return "\n".join(lines), changes


def _fix_legacy_key(key, value, keys):
    for legacy, current, invert in LEGACY_INVOCATION_FIXES:
        if key != legacy:
            continue
        if current in keys:
            return None
        token = _unquote(value).strip().lower()
        if invert:
            if token in YAML_BOOLEAN_TRUE:
                return current, "false"
            if token in YAML_BOOLEAN_FALSE:
                return current, "true"
            return None
        return current, value
    return None


def _read_plain(lines, start, first):
    text = first
    i = start
    while i < len(lines):
        line = lines[i]
        if not line or line[:1] not in " \t":
            break
        trimmed = line.strip()
        if trimmed:
            if text and not text.endswith(" "):
                text += " "
            text += trimmed
        i += 1
    return text, i


def _read_block(lines, start, fold):
    collected = []
    i = start
    while i < len(lines):
        line = lines[i]
        if not line:
            collected.append("")
            i += 1
            continue
        if line[:1] not in " \t":
            break
        collected.append(line.strip())
        i += 1
    while collected and collected[-1] == "":
        collected.pop()
    if not fold:
        return "\n".join(collected), i
    out = []
    for line in collected:
        if line == "":
            if out and not out[-1].endswith("\n"):
                out.append("\n")
        elif not out or out[-1].endswith("\n"):
            out.append(line)
        else:
            out.append(" " + line)
    return "".join(out), i


def _indent(line):
    return len(line) - len(line.lstrip(" \t"))


def _read_metadata(lines, start):
    meta = {}
    warnings = []
    i = start
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        indent = _indent(line)
        if indent == 0:
            break
        trimmed = line.strip()
        if trimmed.startswith("- "):
            warnings.append("skipped a list item directly under metadata")
            i += 1
            continue
        key, value = _split_key(trimmed)
        if key is None:
            warnings.append(f"skipped metadata line `{trimmed}`")
            i += 1
            continue
        if value == "":
            flat, i = _flatten(lines, i + 1, indent)
            warnings.append(f"metadata.{key} is not a string; flattened to `{flat}`")
            meta[key] = flat
        else:
            meta[key] = _unquote(value)
            i += 1
    return meta, i, warnings


def _flatten(lines, start, parent):
    parts = []
    i = start
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        if _indent(line) <= parent:
            break
        trimmed = line.strip()
        if trimmed.startswith("- "):
            parts.append(_unquote(trimmed[2:].strip()))
        else:
            _key, value = _split_key(trimmed)
            if value:
                parts.append(_unquote(value))
        i += 1
    return ",".join(parts), i


def _skip_nested(lines, start, parent):
    i = start
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        if _indent(line) <= parent:
            break
        i += 1
    return i


def _assign(doc, key, value):
    value = value.strip()
    if key == "name":
        doc.name = value
    elif key == "description":
        doc.description = value
    elif key == "license":
        doc.license = value
    elif key == "compatibility":
        doc.compatibility = value
    elif key == "allowed-tools":
        doc.allowed_tools = value.split()
    elif key == "metadata":
        doc.warnings.append("metadata must be a map of strings, not a scalar")


@dataclass
class Skill:
    path: Path
    name: str
    description: str
    compatibility: str | None
    metadata: dict
    body: str
    sha256: str
    parse_errors: list
    parse_warnings: list
    allowed_tools: list = field(default_factory=list)
    body_line: int = 1
    dsh_ignored: list = field(default_factory=list)


@dataclass
class Finding:
    level: str
    code: str
    message: str


@dataclass
class Summary:
    name: str
    path: Path
    sha256: str
    startup_tokens: int
    body_tokens: int


@dataclass
class Report:
    skills: list
    findings: list
    startup_tokens: int
    body_tokens: int
    graph: object = None
    tokenizer: str = "budget"
    cache_hit: int = 0
    cache_total: int = 0
    harness: dict = field(default_factory=dict)
    startup_budget: int = 4000
    body_budget: int = 5000
    risks: list = field(default_factory=list)


@dataclass
class Options:
    startup_budget: int = 4000
    body_budget: int = 5000
    harness: dict = field(default_factory=dict)
    tokenizer: str = "budget"
    strict_conflicts: bool = False
    keep_risky: bool = False


def discover(roots):
    found = []
    seen = set()
    user_dsh = dsh_user_root()
    for root in roots:
        root = Path(root)
        if root.is_file():
            if root.name == "SKILL.md" or _is_flat_skill(root):
                _push(root, found, seen)
            continue
        # The user DSH root keeps its built-in .system child out of the catalog.
        skip_system = user_dsh is not None and _resolved(root) == _resolved(user_dsh)
        _walk(root, 0, found, seen, skip_system)
        _flat_skills(root, found, seen)
    found.sort()
    return found


def _resolved(path):
    try:
        return Path(path).resolve()
    except OSError:
        return Path(path)


def _is_flat_skill(path):
    """DeepSeek Harness also loads a skill from `<root>/<name>.md`.

    Only a file directly inside a directory named `skills` counts, and only
    when its stem is a valid skill name, so a stray README.md next to the
    skills is not mistaken for one.
    """
    if path.suffix != ".md" or path.name == "SKILL.md":
        return False
    if path.parent.name != "skills":
        return False
    return _valid_name(path.stem)


def _flat_skills(root, found, seen):
    """Collect `<root>/<name>.md` from a scanned root named `skills`."""
    if root.name != "skills" or not root.is_dir():
        return
    try:
        entries = list(root.iterdir())
    except OSError:
        return
    for path in entries:
        if path.name.startswith(".") or path.is_symlink():
            continue
        if path.is_file() and _is_flat_skill(path):
            _push(path, found, seen)


def _walk(directory, depth, found, seen, skip_system=False):
    if depth > 8 or not directory.is_dir():
        return
    try:
        entries = list(directory.iterdir())
    except OSError:
        return
    for path in entries:
        if path.name in SKIP_DIRS or path.is_symlink():
            continue
        if depth == 0 and skip_system and path.name == ".system":
            continue
        if path.is_dir():
            _walk(path, depth + 1, found, seen, False)
        elif path.name == "SKILL.md":
            _push(path, found, seen)


def _push(path, found, seen):
    try:
        key = path.resolve()
    except OSError:
        key = path
    if key not in seen:
        seen.add(key)
        found.append(path)


PROJECT_ROOTS = (".agents/skills", ".claude/skills", ".codex/skills", ".dsh/skills", "skills", "examples")


def project_root(cwd):
    """Nearest ancestor containing `.git`, or None when there is none.

    DeepSeek Harness resolves the project root this way, so a run from a
    subdirectory still has to see the project's skill roots.
    """
    current = Path(cwd).absolute()
    while True:
        if (current / ".git").exists():
            return current
        parent = current.parent
        if parent == current:
            return None
        current = parent


def local_roots(cwd):
    """Project skill roots under `cwd` and under the nearest `.git` ancestor."""
    roots = []
    seen = set()
    bases = [Path(cwd)]
    root = project_root(cwd)
    if root is not None and _resolved(root) != _resolved(Path(cwd)):
        bases.append(root)
    for base in bases:
        for rel in PROJECT_ROOTS:
            path = base / rel
            if not path.is_dir():
                continue
            key = _resolved(path)
            if key not in seen:
                seen.add(key)
                roots.append(path)
    return roots


def _home():
    """The OS home directory, or None when it is unset or blank."""
    for name in ("HOME", "USERPROFILE"):
        value = os.environ.get(name)
        if value and value.strip():
            return value
    return None


def _home_env(name):
    """A home override from the environment, or None when it is unset or blank.

    DeepSeek Harness treats an empty or whitespace-only override as unset and
    expands a leading `~` against the OS home, so a blank value never turns
    into a relative root under the current directory.
    """
    value = os.environ.get(name)
    if value is None or not value.strip():
        return None
    home = _home()
    if home and value == "~":
        value = home
    elif home and value[:2] in ("~/", "~\\"):
        value = str(Path(home) / value[2:])
    return os.path.abspath(value)


def dsh_user_root():
    """`$DSH_HOME/skills` (default `~/.dsh/skills`), or None without a home."""
    home = _home()
    dsh_home = _home_env("DSH_HOME") or (str(Path(home) / ".dsh") if home else None)
    return Path(dsh_home) / "skills" if dsh_home else None


def agents_user_root():
    """`$DSH_AGENTS_HOME/skills` (default `~/.agents/skills`), or None without a home."""
    home = _home()
    agents_home = _home_env("DSH_AGENTS_HOME") or (str(Path(home) / ".agents") if home else None)
    return Path(agents_home) / "skills" if agents_home else None


def user_roots():
    home = _home()
    roots = []
    seen = set()

    def add(path):
        if path.is_dir():
            key = _resolved(path)
            if key not in seen:
                seen.add(key)
                roots.append(path)

    if home:
        for rel in (".agents/skills", ".claude/skills", ".codex/skills"):
            add(Path(home) / rel)
    # DeepSeek Harness keeps user skills in $DSH_HOME/skills and $DSH_AGENTS_HOME/skills.
    for path in (dsh_user_root(), agents_user_root()):
        if path is not None:
            add(path)
    return roots


def _is_dsh_root(root, harness=None):
    """Whether DeepSeek Harness reads this root: a DSH or agents root, or a run pinned to dsh."""
    if harness and "dsh" in harness:
        return True
    for candidate in (dsh_user_root(), agents_user_root()):
        if candidate is not None and _resolved(root) == _resolved(candidate):
            return True
    return Path(root).parent.name in (".dsh", ".agents")


def _within(root, path):
    try:
        resolved = _resolved(path)
        base = _resolved(root)
    except OSError:
        return False
    return resolved == base or base in resolved.parents


def dsh_exec_host_findings(roots, skills, harness=None):
    """Warn when a DeepSeek Harness root would be dropped on an exec-host connection.

    Discovery over an exec host answers with every skill file of a root in one
    message. The smallest accepted message is 64 KiB, which leaves
    (65536 - 4096) / 2 units for paths, contents and a per-entry overhead. Above
    that the whole root fails, so no skill in it is offered.
    """
    limit = (DSH_EXEC_HOST_MESSAGE_BYTES - 4096) // 2
    findings = []
    for root in roots:
        root = Path(root)
        if not _is_dsh_root(root, harness):
            continue
        entries = [skill for skill in skills if _within(root, skill.path)]
        if not entries:
            continue
        approx = 0
        for skill in entries:
            try:
                size = skill.path.stat().st_size
            except OSError:
                size = 0
            locator = str(skill.path)
            directory = str(skill.path.parent if skill.path.name == "SKILL.md" else root)
            approx += size + len(locator) * 2 + len(directory) + DSH_ENTRY_OVERHEAD_UNITS
        if approx <= limit:
            continue
        total = 0
        largest = ("", 0)
        for skill in entries:
            try:
                content = skill.path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                content = ""
            locator = str(skill.path)
            directory = str(skill.path.parent if skill.path.name == "SKILL.md" else root)
            units = (
                len(locator)
                + len(directory)
                + len(str(_resolved(skill.path)))
                + len(content)
                + DSH_ENTRY_OVERHEAD_UNITS
            )
            total += units
            if units > largest[1]:
                largest = (locator, units)
        if total > limit:
            findings.append(
                Finding(
                    "warning",
                    "dsh-exec-host-limit",
                    f"{_display(root)}: {total} units of skill content exceed the {limit}-unit discovery "
                    f"response limit; on a DeepSeek Harness exec-host connection with the minimum 64 KiB "
                    f"message size the whole root is dropped (largest: {largest[0]})",
                )
            )
    return findings


def load_skill(path):
    path = Path(path)
    try:
        data = path.read_bytes()
    except OSError as err:
        return Skill(path, "", "", None, {}, "", "", [f"unreadable: {err}"], [], [])
    digest = hashlib.sha256(data).hexdigest()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return Skill(path, "", "", None, {}, "", digest, ["file is not UTF-8"], [], [])
    try:
        doc = parse_document(text)
    except ValueError as err:
        return Skill(path, "", "", None, {}, "", digest, [str(err)], [], [])
    return Skill(
        path,
        doc.name or "",
        doc.description or "",
        doc.compatibility,
        doc.metadata,
        doc.body,
        digest,
        doc.errors,
        doc.warnings,
        list(doc.allowed_tools),
        doc.body_line,
        list(getattr(doc, "dsh_ignored", [])),
    )


def _display(path):
    return str(path).replace("\\", "/")


def _relative(cwd, path):
    path = Path(path)
    try:
        rel = path.relative_to(cwd)
    except ValueError:
        rel = path
    return str(rel).replace("\\", "/")


def _label(skill):
    return skill.name or _display(skill.path)


def _expected_name(path):
    """Where the skill name has to come from: the directory for SKILL.md, the
    file stem for the flat `<name>.md` layout."""
    if path.name == "SKILL.md":
        return path.parent.name, "parent directory"
    return path.stem, "file name"


def _valid_name(name):
    if not name or len(name) > 64 or name.startswith("-") or name.endswith("-") or "--" in name:
        return False
    return all(ch.islower() or ch.isdigit() or ch == "-" for ch in name) and name.isascii()


def _content_words(text):
    words = []
    ascii_buf = []

    def flush():
        token = "".join(ascii_buf)
        ascii_buf.clear()
        if len(token) >= 2 and token not in STOPWORDS:
            words.append(token)

    for ch in text:
        if ch.isascii() and ch.isalnum():
            ascii_buf.append(ch.lower())
        elif not ch.isascii() and ch.isalnum():
            flush()
            token = ch
            if token not in STOPWORDS:
                words.append(token)
        else:
            flush()
    flush()
    return words


def _jaccard(a, b):
    left, right = set(a), set(b)
    shared = sorted(left & right)
    union = len(left | right)
    score = 0 if union == 0 else len(shared) / union
    return score, shared


def analyze(skills, opts):
    from skillock.graph import build_graph, edges_to_findings
    from skillock.risk import message as risk_message, scan_skill

    tokenizer = getattr(opts, "tokenizer", "budget") or "budget"
    findings = []
    risks = []
    summaries = []
    startup_tokens = 0
    body_tokens = 0
    for skill in skills:
        startup = estimate_tokens(skill.name, tokenizer) + estimate_tokens(skill.description, tokenizer)
        body = estimate_tokens(skill.body, tokenizer)
        startup_tokens += startup
        body_tokens += body
        summaries.append(Summary(skill.name, skill.path, skill.sha256, startup, body))
        for err in skill.parse_errors:
            findings.append(Finding("error", "spec-frontmatter", f"{_display(skill.path)}: {err}"))
        for warning in skill.parse_warnings:
            findings.append(Finding("warning", "spec-metadata", f"{_display(skill.path)}: {warning}"))
        _validate(skill, findings)
        for hit in scan_skill(skill):
            risks.append(dict(hit, path=_display(skill.path), skill=_label(skill)))
            findings.append(Finding(hit["level"], hit["code"], risk_message(_display(skill.path), hit)))
        if body > opts.body_budget:
            findings.append(
                Finding(
                    "warning",
                    "body-budget",
                    f"{_label(skill)} body is {body} tokens, over the {opts.body_budget} token activation budget",
                )
            )
    if startup_tokens > opts.startup_budget:
        findings.append(
            Finding(
                "warning",
                "startup-budget",
                f"startup metadata is {startup_tokens} tokens, over the {opts.startup_budget} token budget. Agents load every name and description before a skill is chosen",
            )
        )
    _duplicates(skills, findings)
    pin_pairs = _pins(skills, opts, findings)
    graph = build_graph(skills, _content_words, _jaccard, pin_conflict_pairs=pin_pairs)
    findings.extend(edges_to_findings(graph, Finding))
    findings.sort(key=lambda item: (0 if item.level == "error" else 1, item.code, item.message))
    summaries.sort(key=lambda item: (-item.body_tokens, _display(item.path)))
    return Report(summaries, findings, startup_tokens, body_tokens, graph, tokenizer,
                  harness=dict(opts.harness) if hasattr(opts, "harness") else {},
                  startup_budget=getattr(opts, "startup_budget", 4000),
                  body_budget=getattr(opts, "body_budget", 5000),
                  risks=risks)


def _validate(skill, findings):
    if not skill.name:
        findings.append(Finding("error", "spec-name", f"{_display(skill.path)}: name is required"))
    elif not _valid_name(skill.name):
        findings.append(
            Finding(
                "error",
                "spec-name",
                f"{_display(skill.path)}: name `{skill.name}` must be 1-64 lowercase letters, numbers, or single hyphens",
            )
        )
    expected, kind = _expected_name(skill.path)
    if skill.name and expected != skill.name:
        findings.append(
            Finding(
                "error",
                "spec-dir",
                f"{_display(skill.path)}: name `{skill.name}` does not match {kind} `{expected}`",
            )
        )
    desc_len = len(skill.description)
    if desc_len == 0 or desc_len > 1024:
        findings.append(
            Finding(
                "error",
                "spec-description",
                f"{_label(skill)}: description must be 1-1024 characters (got {desc_len})",
            )
        )
    if skill.compatibility is not None and (len(skill.compatibility) == 0 or len(skill.compatibility) > 500):
        findings.append(
            Finding(
                "error",
                "spec-compatibility",
                f"{_label(skill)}: compatibility must be 1-500 characters when present",
            )
        )
    for reason in getattr(skill, "dsh_ignored", []):
        findings.append(
            Finding(
                "warning",
                "dsh-ignored",
                f"{_display(skill.path)}: DeepSeek Harness ignores this skill: {reason}",
            )
        )


def _duplicates(skills, findings):
    groups = {}
    for skill in skills:
        if skill.name:
            groups.setdefault(skill.name, []).append(skill)
    for name, group in groups.items():
        if len(group) < 2:
            continue
        paths = ", ".join(_display(skill.path) for skill in group)
        findings.append(Finding("error", "duplicate-name", f"name `{name}` is used by {paths}"))


def _pins(skills, opts, findings):
    """Emit pin-unsatisfiable / pin-drift findings. Return pin-conflict pairs for the graph."""
    owned = []
    index_of = {id(skill): idx for idx, skill in enumerate(skills)}
    for skill in skills:
        collected = []
        if skill.compatibility:
            collected.extend(pins_from_text(skill.compatibility))
        collected.extend(pins_from_metadata(skill.metadata))
        by_product = {}
        for pin in collected:
            if "unsatisfiable" in pin.raw:
                findings.append(Finding("error", "pin-unsatisfiable", f"{_label(skill)}: {pin.raw}"))
                continue
            prev = by_product.get(pin.product)
            if prev is None:
                by_product[pin.product] = {
                    "skill": _label(skill),
                    "skill_index": index_of[id(skill)],
                    "product": pin.product,
                    "range": pin.range,
                    "raw": pin.raw,
                }
            else:
                merged = intersect(prev["range"], pin.range)
                if merged is None:
                    findings.append(
                        Finding(
                            "error",
                            "pin-unsatisfiable",
                            f"{_label(skill)} pins {prev['raw']} and {pin.raw} cannot both hold",
                        )
                    )
                else:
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
                    pairs.append((group[i]["skill_index"], group[j]["skill_index"], reason))
        installed = opts.harness.get(product)
        if installed is None:
            continue
        for pin in group:
            if not satisfies(installed, pin["range"]):
                findings.append(
                    Finding(
                        "error",
                        "pin-drift",
                        f"installed {product} {installed} is outside {pin['skill']} pin {pin['raw']}",
                    )
                )
    return pairs


def render(report):
    errors = sum(1 for item in report.findings if item.level == "error")
    warnings = len(report.findings) - errors
    graph = getattr(report, "graph", None)
    tokenizer = getattr(report, "tokenizer", "budget") or "budget"
    head = (
        f"{len(report.skills)} skills · startup {report.startup_tokens} tokens · "
        f"bodies {report.body_tokens} tokens · {errors} errors · {warnings} warnings"
    )
    if graph is not None:
        head += f" · {len(graph.edges)} conflicts · hard {graph.hard_count} · soft {graph.soft_count}"
    risks = getattr(report, "risks", None) or []
    if risks:
        head += f" · risks {len(risks)}"
    if tokenizer != "budget":
        head += f" · tokenizer {tokenizer}"
    cache_total = getattr(report, "cache_total", 0) or 0
    if cache_total:
        head += f" · cache hit {getattr(report, 'cache_hit', 0)}/{cache_total} startup tokens"
    lines = [head + "\n"]
    if report.skills:
        lines.append("\nlargest bodies\n")
        for skill in report.skills[:5]:
            lines.append(f"  {skill.body_tokens:6}  {_display(skill.path)}\n")
    if report.findings:
        lines.append("\n")
        for finding in report.findings:
            lines.append(f"{finding.level}  {finding.code}  {finding.message}\n")
    return "".join(lines)


def to_json(report):
    import json

    payload = {
        "startup_tokens": report.startup_tokens,
        "body_tokens": report.body_tokens,
        "tokenizer": getattr(report, "tokenizer", "budget") or "budget",
        "cache_hit": getattr(report, "cache_hit", 0) or 0,
        "cache_total": getattr(report, "cache_total", 0) or 0,
        "skills": [
            {
                "name": skill.name,
                "path": _display(skill.path),
                "sha256": skill.sha256,
                "startup_tokens": skill.startup_tokens,
                "body_tokens": skill.body_tokens,
            }
            for skill in report.skills
        ],
        "findings": [
            {"level": finding.level, "code": finding.code, "message": finding.message}
            for finding in report.findings
        ],
        "risks": [
            {
                "code": hit["code"],
                "level": hit["level"],
                "summary": hit["summary"],
                "path": hit["path"],
                "line": hit["line"],
                "where": hit["where"],
                "evidence": hit["evidence"],
            }
            for hit in (getattr(report, "risks", None) or [])
        ],
    }
    graph = getattr(report, "graph", None)
    if graph is not None:
        # Graph edges index skills in discovery order; report.skills is sorted
        # by body size, so take the nodes recorded by build_graph.
        nodes = list(graph.nodes)
        payload["graph"] = {
            "hard": graph.hard_count,
            "soft": graph.soft_count,
            "edges": [
                {
                    "id": edge.id,
                    "kind": edge.kind,
                    "hard": edge.hard,
                    "left": edge.left,
                    "right": edge.right,
                    "reason": edge.reason,
                }
                for edge in graph.edges
            ],
            "nodes": nodes,
        }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def write_lock(path, cwd, report, preserve_order=False):
    path = Path(path)
    skills = list(report.skills)
    if not preserve_order:
        skills = sorted(skills, key=lambda skill: _relative(cwd, skill.path))
    tokenizer = getattr(report, "tokenizer", "budget") or "budget"
    startup_budget = getattr(report, "startup_budget", 4000)
    body_budget = getattr(report, "body_budget", 5000)
    lines = [
        "# Generated by skillock. Do not edit by hand.",
        "version = 2",
        f"startup_tokens = {report.startup_tokens}",
        f"body_tokens = {report.body_tokens}",
        f"skill_count = {len(skills)}",
        f'tokenizer = "{_escape_toml(tokenizer)}"',
        f"startup_budget = {startup_budget}",
        f"body_budget = {body_budget}",
    ]
    harness = getattr(report, "harness", None)
    if harness:
        lines.append("")
        lines.append("[harness]")
        for product in sorted(harness):
            lines.append(f'{product} = "{_escape_toml(str(harness[product]))}"')
    for skill in skills:
        lines.append("")
        lines.append("[[skills]]")
        lines.append(f'name = "{_escape_toml(skill.name)}"')
        lines.append(f'path = "{_escape_toml(_relative(cwd, skill.path))}"')
        lines.append(f'sha256 = "{skill.sha256}"')
        lines.append(f"startup_tokens = {skill.startup_tokens}")
        lines.append(f"body_tokens = {skill.body_tokens}")
    text = "\n".join(lines) + "\n"
    if path.parent.as_posix() not in ("", "."):
        path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def read_lock(path):
    text = Path(path).read_text(encoding="utf-8")
    entries = []
    name = rel = sha = None
    in_skills = False

    def flush():
        nonlocal name, rel, sha
        if name is not None and rel is not None and sha is not None:
            entries.append({"name": name, "path": rel, "sha256": sha})
        name = rel = sha = None

    for line in text.splitlines():
        stripped = line.strip()
        if stripped == "[[skills]]":
            flush()
            in_skills = True
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            flush()
            in_skills = False
            continue
        if not in_skills:
            continue
        if stripped.startswith("name = "):
            name = _unquote_toml(stripped[len("name = "):])
        elif stripped.startswith("path = "):
            rel = _unquote_toml(stripped[len("path = "):])
        elif stripped.startswith("sha256 = "):
            sha = _unquote_toml(stripped[len("sha256 = "):])
    flush()
    return entries


def read_lock_meta(path):
    """Read top-level metadata and [harness] section from a lockfile.

    Returns dict with keys: version, tokenizer, startup_budget, body_budget, harness.
    """
    text = Path(path).read_text(encoding="utf-8")
    version = 1
    tokenizer = "budget"
    startup_budget = 4000
    body_budget = 5000
    harness = {}

    section = None  # None = top-level, "harness", "skills", or other

    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        # Detect section headers
        if stripped.startswith("[[") and stripped.endswith("]]"):
            section = stripped[2:-2]
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            section = stripped[1:-1]
            continue
        # Parse key = value
        if "=" not in stripped:
            continue
        key, _, raw = stripped.partition("=")
        key = key.strip()
        raw = raw.strip()

        if section is None:
            # Top-level scalars
            if key == "version":
                try:
                    version = int(raw)
                except (ValueError, TypeError):
                    pass
            elif key == "tokenizer":
                val = _unquote_toml(raw)
                if val in ("budget", "cl100k"):
                    tokenizer = val
            elif key == "startup_budget":
                try:
                    startup_budget = int(raw)
                except (ValueError, TypeError):
                    pass
            elif key == "body_budget":
                try:
                    body_budget = int(raw)
                except (ValueError, TypeError):
                    pass
        elif section == "harness":
            product = canonical_product(key)
            val = _unquote_toml(raw)
            parsed = Version.parse(val)
            if parsed is not None:
                harness[product] = parsed

    return {
        "version": version,
        "tokenizer": tokenizer,
        "startup_budget": startup_budget,
        "body_budget": body_budget,
        "harness": harness,
    }


def diff_lock(cwd, report, lock):
    findings = []
    current = {_relative(cwd, skill.path): skill for skill in report.skills}
    locked = {entry["path"]: entry for entry in lock}
    for path, skill in current.items():
        entry = locked.get(path)
        if entry is None:
            findings.append(Finding("warning", "lock-new", f"{path} is not in the lockfile ({skill.name})"))
        elif entry["sha256"] != skill.sha256:
            findings.append(Finding("warning", "lock-drift", f"{path} changed since the lockfile"))
    for entry in lock:
        if entry["path"] not in current:
            findings.append(
                Finding("warning", "lock-removed", f"{entry['path']} was locked and is no longer present")
            )
    findings.sort(key=lambda item: (item.code, item.message))
    return findings


def _escape_toml(value):
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _unquote_toml(value):
    value = value.strip()
    if value.startswith('"') and value.endswith('"'):
        value = value[1:-1]
    return value.replace('\\"', '"').replace("\\\\", "\\")


class Drop:
    def __init__(self, skill, reason, detail):
        self.skill = skill
        self.reason = reason
        self.detail = detail


class Plan:
    def __init__(self, kept, dropped, harness, startup_tokens, body_tokens, over_body,
                 tokenizer="budget", startup_budget=4000, body_budget=5000, lock_harness=None):
        self.kept = kept
        self.dropped = dropped
        self.harness = harness
        self.startup_tokens = startup_tokens
        self.body_tokens = body_tokens
        self.over_body = over_body
        self.tokenizer = tokenizer
        self.startup_budget = startup_budget
        self.body_budget = body_budget
        self.lock_harness = lock_harness


def _startup_of(skill, tokenizer="budget"):
    return estimate_tokens(skill.name, tokenizer) + estimate_tokens(skill.description, tokenizer)


def _body_of(skill, tokenizer="budget"):
    return estimate_tokens(skill.body, tokenizer)


def _merged_pins(skill):
    collected = []
    if skill.compatibility:
        collected.extend(pins_from_text(skill.compatibility))
    collected.extend(pins_from_metadata(skill.metadata))
    by_product = {}
    for pin in collected:
        if "unsatisfiable" in pin.raw:
            return None
        prev = by_product.get(pin.product)
        if prev is None:
            by_product[pin.product] = pin
            continue
        merged = intersect(prev.range, pin.range)
        if merged is None:
            return None
        by_product[pin.product] = Pin(pin.product, merged, f"{prev.raw}, {pin.raw}")
    return by_product


def _fits_harness(pinmap, harness):
    if pinmap is None:
        return False
    for product, version in harness.items():
        pin = pinmap.get(product)
        if pin is not None and not satisfies(version, pin.range):
            return False
    return True


def _intersection(pinmaps):
    acc = {}
    for pinmap in pinmaps:
        for product, pin in pinmap.items():
            current = acc.get(product)
            if current is None:
                acc[product] = pin.range
                continue
            merged = intersect(current, pin.range)
            if merged is None:
                return None
            acc[product] = merged
    return acc


def _conflict_count(index, pinmaps):
    count = 0
    mine = pinmaps[index]
    for product, pin in mine.items():
        for other_index, other in enumerate(pinmaps):
            if other_index == index:
                continue
            theirs = other.get(product)
            if theirs is not None and not ranges_overlap(pin.range, theirs.range):
                count += 1
    return count


def _just_under(version):
    parts = list(version.parts) or [0]
    if parts[-1] > 0:
        parts[-1] -= 1
        return Version(tuple(parts))
    if len(parts) == 1 and parts[0] > 0:
        return Version((parts[0] - 1,))
    return Version((0,))


def _concrete(span, installed):
    if installed is not None and satisfies(installed, span):
        return installed
    if span.max is None or span.min.cmp(span.max) < 0:
        if span.max is not None and span.min.cmp(_zero()) == 0:
            under = _just_under(span.max)
            if satisfies(under, span):
                return under
        return span.min
    return None


def _spec_reason(skill):
    if not skill.name or not _valid_name(skill.name):
        return "spec-name", f"name `{skill.name}` is not a valid skill name"
    expected, kind = _expected_name(skill.path)
    if expected != skill.name:
        return "spec-dir", f"name `{skill.name}` does not match {kind} `{expected}`"
    return None


def optimize(skills, options):
    from skillock.solve import solve

    return solve(skills, options)


def plan_report(plan):
    tokenizer = getattr(plan, "tokenizer", "budget") or "budget"
    summaries = []
    for skill in plan.kept:
        summaries.append(
            Summary(
                skill.name,
                skill.path,
                skill.sha256,
                _startup_of(skill, tokenizer),
                _body_of(skill, tokenizer),
            )
        )
    harness = plan.lock_harness if plan.lock_harness is not None else getattr(plan, "harness", {})
    return Report(
        summaries, [], plan.startup_tokens, plan.body_tokens,
        tokenizer=tokenizer,
        harness=harness,
        startup_budget=getattr(plan, "startup_budget", 4000),
        body_budget=getattr(plan, "body_budget", 5000),
    )


def render_plan(plan):
    tokenizer = getattr(plan, "tokenizer", "budget") or "budget"
    head = (
        f"optimize · keep {len(plan.kept)} · drop {len(plan.dropped)} · "
        f"startup {plan.startup_tokens} tokens · bodies {plan.body_tokens} tokens"
    )
    if tokenizer != "budget":
        head += f" · tokenizer {tokenizer}"
    lines = [head + "\n"]
    if plan.harness:
        lines.append("\nharness\n")
        for product, version in plan.harness.items():
            lines.append(f"  {product} {version}\n")
    if plan.dropped:
        lines.append("\ndrop\n")
        for item in plan.dropped:
            lines.append(f"  {item.reason}  {_label(item.skill)}  {item.detail}\n")
    if plan.kept:
        lines.append("\nkeep\n")
        for skill in plan.kept:
            lines.append(f"  {_startup_of(skill, tokenizer):6}  {_label(skill)}  {_display(skill.path)}\n")
    if plan.over_body:
        lines.append("\nstill over the body budget\n")
        for skill in plan.over_body:
            lines.append(f"  {_body_of(skill, tokenizer):6}  {_label(skill)}\n")
    return "".join(lines)

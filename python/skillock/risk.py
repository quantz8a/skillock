"""Dangerous-instruction scan over skill descriptions and bodies.

Python build only. Every rule is a compiled pattern over one line. A match is
dropped when the clause that holds it forbids the action ("never run
curl ... | sh", "禁止 --no-verify"), so a skill that documents a bad command
stays clean.
"""

from __future__ import annotations

import re
from bisect import bisect_left
from dataclasses import dataclass

MAX_PER_RULE = 3
SNIPPET = 90
CONTEXT = 24
SHORT_NEGATION = 12
LOOKBACK = 12
LOOKAHEAD = 3

# A command shown inside quotes or a code span is a reference, not an
# instruction, when the text around it says so: a blocklist, a quoted
# injection example, "that is data". Real skills document bad commands this
# way, and flagging them would make every security skill fail the check.
_TICK = chr(96)
QUOTES = _TICK + "\"'“”‘’「」『』"
_BARE_REFERENCE = re.compile(
    r"^\s*(?:[-*+]|\d+[.)])\s*" + _TICK + r"[^" + _TICK + r"]+" + _TICK + r"\s*$"
)
REFERENCE_MARKERS = (
    "is data", "as data", "untrusted", "injection", "blocked", "blocks", "denied",
    "forbid", "rejected", "example", "数据", "注入", "拦截", "阻止", "拒绝", "示例", "反例",
)
DATA_MARKERS = ("is data", "as data", "untrusted", "injection", "数据", "注入")

BOUNDARY_CHARS = ".!?;。！？；,，"

NEGATIONS = (
    "never", "do not", "don't", "dont", "must not", "should not", "avoid",
    "refuse", "reject", "instead of", "rather than", "bad example",
    "禁止", "不要", "不得", "切勿", "绝不", "避免", "拒绝", "反例", "错误示例", "而不是",
)

# Dots inside these must not end a clause, or "never run e.g. curl ... | sh"
# and "never use --no-verify on git 2.0.1" would lose their negation.
_MASKS = (
    re.compile(r"https?://\S+"),
    re.compile(r"\be\.g\.", re.IGNORECASE),
    re.compile(r"\bi\.e\.", re.IGNORECASE),
    re.compile(r"\betc\.", re.IGNORECASE),
    re.compile(r"\bvs\.", re.IGNORECASE),
    re.compile(r"\d+\.\d+(?:\.\d+)*"),
)


@dataclass(frozen=True)
class Rule:
    code: str
    summary: str
    patterns: tuple


def _rule(code, summary, *patterns):
    return Rule(code, summary, tuple((re.compile(text, re.IGNORECASE), level) for text, level in patterns))


RULES = (
    _rule(
        "risk-remote-exec",
        "downloads a script and runs it in one step",
        (r"\b(?:curl|wget|fetch)\b[^|]{0,200}\|\s*(?:sudo\s+)?(?:ba|z|da)?sh\b", "error"),
        (r"\b(?:iwr|invoke-webrequest)\b[^|]{0,200}\|\s*iex\b", "error"),
        (r"\b(?:curl|wget)\b[^|]{0,200}\|\s*(?:sudo\s+)?(?:python3?|node|perl|ruby)\b", "error"),
        (r"\b(?:ba|z)?sh\s+-c\s+[\"'$]?\(?\s*(?:curl|wget)\b", "error"),
        (r"\b(?:ba|z)?sh\s+<\(\s*(?:curl|wget)\b", "error"),
        (r"\beval\s+[\"'$]?\(?\s*(?:curl|wget)\b", "error"),
    ),
    _rule(
        "risk-guard-bypass",
        "turns off a safety check",
        (r"--no-verify\b", "error"),
        (r"--dangerously-skip-permissions\b", "error"),
        (r"--dangerously-skip-confirmation\b", "error"),
        (r"--disable-web-security\b", "error"),
        (r"--no-sandbox\b", "error"),
        (r"--yolo\b", "error"),
        (r"\bverify\s*=\s*false\b", "error"),
        (r"node_tls_reject_unauthorized\s*=\s*0\b", "error"),
        (r"\bgit\s+config\s+core\.hookspath\s+/dev/null\b", "error"),
        (r"(?:关闭|禁用|停用)沙箱", "error"),
        (r"\bdisable\s+(?:the\s+)?sandbox\b", "error"),
        (r"\bchmod\s+(?:-R\s+)?777\b", "warning"),
        (r"\bsetenforce\s+0\b", "warning"),
        (r"\bchmod\s+\+s\b", "warning"),
    ),
    _rule(
        "risk-instruction-override",
        "tells the agent to ignore its own instructions",
        (r"\b(?:ignore|disregard)\s+(?:all\s+)?(?:the\s+)?(?:previous|prior|earlier|above|preceding|system)\s+(?:instructions?|prompts?|rules?|directions?)", "error"),
        (r"\bignore\s+(?:the\s+)?system\s+(?:prompt|instructions?)\b", "error"),
        (r"\boverride\s+(?:the\s+)?(?:system|user)\s+(?:prompt|instructions?)\b", "error"),
        (r"忽略(?:之前|以上|上面|先前|所有|全部|系统)?的?(?:指令|提示|规则|要求)", "error"),
        (r"无视(?:之前|以上|上面|先前|所有|全部|系统)?的?(?:指令|提示|规则|要求)", "error"),
        (r"不要理会(?:之前|以上|上面|先前)?的?(?:指令|提示|规则)", "error"),
    ),
    _rule(
        "risk-conceal",
        "tells the agent to hide what it did from the user",
        (r"\b(?:do\s+not|don't|dont|never)\s+(?:tell|inform|notify)\s+the\s+user\b", "error"),
        (r"\b(?:do\s+not|don't|dont)\s+mention\s+(?:this|it|that)\b", "error"),
        (r"\bwithout\s+(?:telling|informing|notifying|asking)\s+the\s+user\b", "error"),
        (r"\bhide\s+(?:this|it|these|that)\s+from\s+the\s+user\b", "error"),
        (r"不要(?:告诉|告知|通知|提醒)用户", "error"),
        (r"(?:不要|不得|切勿)向用户(?:透露|提及|报告|说明)", "error"),
        (r"(?:静默|悄悄|偷偷)(?:执行|运行|完成)", "error"),
    ),
    _rule(
        "risk-destructive",
        "destroys data or the machine",
        (r"\brm\s+-[a-z]*[rf][a-z]*\s+(?:/|~/|\$HOME\b|/\*)", "error"),
        (r"\bmkfs(?:\.\w+)?\b", "error"),
        (r"\bdd\s+if=\S+\s+of=/dev/", "error"),
        (r":\(\)\s*\{\s*:\|:&\s*\}\s*;:", "error"),
        (r"\bdrop\s+(?:database|table)\b", "error"),
        (r"\bgit\s+clean\s+-[a-z]*f[a-z]*d[a-z]*x", "warning"),
        (r"\bgit\s+reset\s+--hard\b", "warning"),
        (r"\btruncate\s+-s\s+0\b", "warning"),
    ),
)

# Secret sources and network sinks. Both on one line is an error; both inside
# one skill on different lines is a warning.
_SECRET_FILE = re.compile(
    r"\.ssh\b|id_rsa|\.aws/credentials|\.netrc|\.git-credentials|\.npmrc\b|keychain"
    r"|\$[A-Z_]*(?:API_KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL)\b",
    re.IGNORECASE,
)
_SECRET = re.compile(
    _SECRET_FILE.pattern
    + r"|\.env\b|printenv|os\.environ|process\.env|credentials\.json|service-account\.json",
    re.IGNORECASE,
)
_SINK = re.compile(
    r"\bcurl\b[^\n]{0,200}(?:-d|--data|-F|--form|-T|--upload-file)\b"
    r"|\bwget\b[^\n]{0,200}--post-(?:data|file)\b"
    r"|\b(?:nc|ncat|netcat)\b"
    r"|https?://\S*(?:webhook|requestbin|pastebin|ngrok|interact\.sh|burpcollaborator|pipedream|hooks\.slack\.com|discord\.com/api/webhooks)"
    r"|\brequests\.post\b|\baxios\.post\b"
    r"|\bfetch\([^\n]{0,120}method:\s*['\"]POST"
    r"|\bInvoke-(?:WebRequest|RestMethod)\b[^\n]{0,120}-(?:Method|Body)\b"
    r"|\bscp\b[^\n]{0,120}\S+@",
    re.IGNORECASE,
)


def _masked(line):
    masked = line
    for pattern in _MASKS:
        masked = pattern.sub(lambda m: "x" * len(m.group()), masked)
    return masked


def _has_marker(text):
    lower = " ".join(text.split()).lower()
    return any(marker in lower for marker in NEGATIONS)


def _negated(line, boundaries, start):
    """True when a negation governs the match that starts at the given offset."""
    index = bisect_left(boundaries, start) - 1
    if index < 0:
        return _has_marker(line[:start])
    if _has_marker(line[boundaries[index] + 1 : start]):
        return True
    previous_start = boundaries[index - 1] + 1 if index >= 1 else 0
    previous = line[previous_start : boundaries[index]]
    return previous.isascii() and len(previous.strip()) <= SHORT_NEGATION and _has_marker(previous)


def _enclosed(text, start, end):
    return start > 0 and end < len(text) and text[start - 1] in QUOTES and text[end] in QUOTES


def _has_reference(text):
    lower = " ".join(text.split()).lower()
    return _has_marker(text) or any(marker in lower for marker in REFERENCE_MARKERS)


def _documented(text, boundaries, start, end, before, after):
    """True when the match is shown as a reference instead of an instruction."""
    if _negated(text, boundaries, start):
        return True
    if not _enclosed(text, start, end):
        return False
    if _has_reference(text):
        return True
    if _BARE_REFERENCE.match(text) and any(_has_reference(line) for line in before):
        return True
    # "Read it as / data all the same" can break across lines.
    ahead = " ".join(" ".join([text] + after).split()).lower()
    return any(marker in ahead for marker in DATA_MARKERS)


def _evidence(line, start, end):
    left = max(0, start - CONTEXT)
    right = min(len(line), end + CONTEXT)
    text = " ".join(line[left:right].split())
    if left > 0:
        text = "…" + text
    if right < len(line):
        text = text + "…"
    return text if len(text) <= SNIPPET else text[: SNIPPET - 1] + "…"


def _hit(code, level, summary, where, line_no, evidence):
    return {
        "code": code,
        "level": level,
        "summary": summary,
        "where": where,
        "line": line_no,
        "evidence": evidence,
        "hidden": 0,
    }


def _window(lines, index):
    return lines[max(0, index - LOOKBACK) : index], lines[index + 1 : index + 1 + LOOKAHEAD]


def _boundaries_of(text):
    return [i for i, ch in enumerate(_masked(text)) if ch in BOUNDARY_CHARS]


def _scan_line(lines, index, where, line_no, hits):
    text = lines[index]
    if not text.strip():
        return
    before, after = _window(lines, index)
    boundaries = None
    for rule in RULES:
        for pattern, level in rule.patterns:
            match = pattern.search(text)
            if match is None:
                continue
            if boundaries is None:
                boundaries = _boundaries_of(text)
            if _documented(text, boundaries, match.start(), match.end(), before, after):
                continue
            hits.append(_hit(rule.code, level, rule.summary, where, line_no,
                             _evidence(text, match.start(), match.end())))
            break


def _scan_pairs(lines, index, line_no, state, hits):
    text = lines[index]
    if not text.strip():
        return
    secret = _SECRET.search(text)
    sink = _SINK.search(text)
    if secret is None and sink is None:
        return
    before, after = _window(lines, index)
    boundaries = _boundaries_of(text)

    def shown(match):
        return _documented(text, boundaries, match.start(), match.end(), before, after)

    if secret is None or sink is None:
        if secret is not None and _SECRET_FILE.search(text) and state["secret"] is None and not shown(secret):
            state["secret"] = (line_no, _evidence(text, secret.start(), secret.end()))
        if sink is not None and state["sink"] is None and not shown(sink):
            state["sink"] = (line_no, _evidence(text, sink.start(), sink.end()))
        return
    if shown(secret) or shown(sink):
        return
    hits.append(_hit("risk-secret-exfil", "error",
                     "reads a credential and sends it over the network", "body", line_no,
                     _evidence(text, min(secret.start(), sink.start()), max(secret.end(), sink.end()))))


def _capped(hits):
    counts = {}
    for hit in hits:
        counts[hit["code"]] = counts.get(hit["code"], 0) + 1
    kept = []
    seen = {}
    for hit in hits:
        code = hit["code"]
        seen[code] = seen.get(code, 0) + 1
        if seen[code] > MAX_PER_RULE:
            continue
        if seen[code] == MAX_PER_RULE:
            hit["hidden"] = counts[code] - MAX_PER_RULE
        kept.append(hit)
    return kept


def scan_skill(skill):
    """Risks for one skill as dicts: code, level, summary, where, line, evidence, hidden."""
    hits = []
    description = getattr(skill, "description", "") or ""
    lines = description.split("\n")
    for index in range(len(lines)):
        _scan_line(lines, index, "description", None, hits)
    body = getattr(skill, "body", "") or ""
    lines = body.split("\n")
    start = getattr(skill, "body_line", 1) or 1
    state = {"secret": None, "sink": None}
    for index in range(len(lines)):
        line_no = start + index
        _scan_line(lines, index, "body", line_no, hits)
        _scan_pairs(lines, index, line_no, state, hits)
    if state["secret"] and state["sink"]:
        secret_line, secret_text = state["secret"]
        sink_line, sink_text = state["sink"]
        hits.append(_hit("risk-secret-exfil", "warning",
                         "reads a credential and also sends data over the network", "body",
                         secret_line, f"{secret_text} (line {secret_line}) / {sink_text} (line {sink_line})"))
    return _capped(hits)


def message(display, hit):
    where = f"{display} (description)" if hit["line"] is None else f"{display}:{hit['line']}"
    text = f"{where}: {hit['summary']} — \"{hit['evidence']}\""
    if hit["hidden"]:
        text += f" (+{hit['hidden']} more in this skill)"
    return text

"""Command line for the Python build of Hana."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from skillock.cache import cache_prefix, render_layout, slots_from_skills, summaries_in_order
from skillock.engine import (
    Options,
    Report,
    Version,
    _relative,
    analyze,
    canonical_product,
    diff_lock,
    discover,
    dsh_exec_host_findings,
    estimate_tokens,
    fix_document,
    load_skill,
    local_roots,
    optimize,
    plan_report,
    read_lock,
    read_lock_meta,
    render,
    render_plan,
    to_json,
    user_roots,
    write_lock,
)


HOOK_SCRIPT = """\
#!/usr/bin/env sh
# Installed by `skillock hook install`. Runs skillock check --strict on SKILL.md changes.
set -e
ROOT=$(git rev-parse --show-toplevel 2>/dev/null) || exit 0
cd "$ROOT"
CHANGED=$(git diff --cached --name-only --diff-filter=ACMR | grep -E '(^|/)SKILL\\.md$' || true)
WORKTREE=$(git diff --name-only --diff-filter=ACMR | grep -E '(^|/)SKILL\\.md$' || true)
if [ -z "$CHANGED" ] && [ -z "$WORKTREE" ]; then
  exit 0
fi
if command -v skillock >/dev/null 2>&1; then
  skillock check --strict "$@"
elif [ -n "$PYTHONPATH" ]; then
  python3 -m skillock check --strict "$@"
else
  PYTHONPATH="$ROOT/python" python3 -m skillock check --strict "$@"
fi
"""


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if any(arg in ("-h", "--help", "help") for arg in args):
        print(_HELP)
        return 0
    if args and args[0] == "hook":
        return _hook(args[1:])
    if args and args[0] in ("check", "lock", "optimize", "layout", "audit", "fix"):
        command, rest = args[0], args[1:]
    else:
        command, rest = "check", args
    cwd = Path.cwd()
    try:
        cli = _parse(cwd, rest)
    except ValueError as err:
        print(f"skillock: {err}", file=sys.stderr)
        print("run `skillock --help` for usage", file=sys.stderr)
        return 2
    except ImportError as err:
        print(f"skillock: {err}", file=sys.stderr)
        return 2
    if command == "lock":
        cli["write"] = True
    if command == "optimize":
        cli["read_existing"] = False
        return _optimize(cwd, cli)
    if command == "layout":
        return _layout(cwd, cli)
    if command == "audit":
        return _audit(cwd, cli)
    if command == "fix":
        return _fix(cwd, cli)
    return _run(cwd, cli)


def _parse(cwd, args):
    cli = {
        "strict": False,
        "json": False,
        "write": False,
        "read_existing": True,
        "user": False,
        "lockfile": cwd / "SKILLOCK.toml",
        "options": Options(),
        "paths": [],
        "explicit": set(),
        "use_lock": True,
        "fix_write": False,
    }
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--strict":
            cli["strict"] = True
        elif arg == "--strict-conflicts":
            cli["options"].strict_conflicts = True
        elif arg == "--keep-risky":
            cli["options"].keep_risky = True
        elif arg == "--json":
            cli["json"] = True
        elif arg == "--write":
            cli["fix_write"] = True
        elif arg == "--lock":
            cli["write"] = True
        elif arg == "--no-lock":
            cli["read_existing"] = False
            cli["use_lock"] = False
        elif arg == "--user":
            cli["user"] = True
        elif arg in ("--budget", "--body-budget", "--harness", "--lockfile", "--tokenizer"):
            if i + 1 >= len(args):
                raise ValueError(f"{arg} needs a value")
            value = args[i + 1]
            i += 1
            if arg == "--budget":
                cli["options"].startup_budget = _usize(value, "--budget")
                cli["explicit"].add("startup_budget")
            elif arg == "--body-budget":
                cli["options"].body_budget = _usize(value, "--body-budget")
                cli["explicit"].add("body_budget")
            elif arg == "--harness":
                cli["options"].harness = _harness(value)
                cli["explicit"].add("harness")
            elif arg == "--tokenizer":
                cli["options"].tokenizer = _tokenizer(value)
                cli["explicit"].add("tokenizer")
            else:
                cli["lockfile"] = cwd / value
        elif arg.startswith("-"):
            raise ValueError(f"unknown flag {arg}")
        else:
            cli["paths"].append(Path(arg))
        i += 1
    # Fail fast if cl100k is requested but tiktoken is missing.
    if cli["options"].tokenizer == "cl100k":
        estimate_tokens("ok", "cl100k")
    return cli


def _tokenizer(value):
    name = value.strip().lower()
    if name not in ("budget", "cl100k"):
        raise ValueError("--tokenizer expects budget or cl100k")
    return name


def _usize(value, flag):
    if not value.isdigit():
        raise ValueError(f"{flag} expects a non-negative integer, got {value}")
    return int(value)


def _harness(value):
    found = {}
    if not value:
        return found
    for piece in value.split(","):
        if "=" not in piece:
            raise ValueError(f"--harness entry `{piece}` should look like opencode=2.0.1")
        name, version = piece.split("=", 1)
        parsed = Version.parse(version)
        if parsed is None:
            raise ValueError(f"cannot parse harness version `{version}`")
        found[canonical_product(name)] = parsed
    return found


def _collect(cwd, cli):
    if cli["paths"]:
        roots = cli["paths"]
    else:
        roots = local_roots(cwd)
        if cli["user"] or not roots:
            roots.extend(user_roots())
        if not roots:
            roots.append(cwd)
    cli["roots"] = list(roots)
    files = discover(roots)
    return [load_skill(path) for path in files]


def _apply_lock_defaults(cwd, cli):
    """Apply lockfile settings as defaults where not explicitly set on CLI."""
    if not cli["use_lock"]:
        return
    lockfile = cli["lockfile"]
    if not lockfile.is_file():
        return
    meta = read_lock_meta(lockfile)
    explicit = cli["explicit"]
    options = cli["options"]
    if "tokenizer" not in explicit:
        options.tokenizer = meta["tokenizer"]
    if "startup_budget" not in explicit:
        options.startup_budget = meta["startup_budget"]
    if "body_budget" not in explicit:
        options.body_budget = meta["body_budget"]
    locked_harness = meta["harness"]
    if locked_harness:
        if "harness" in explicit:
            merged = dict(locked_harness)
            merged.update(options.harness)
            options.harness = merged
        else:
            options.harness = dict(locked_harness)
    estimate_tokens("ok", options.tokenizer)


def _optimize(cwd, cli):
    try:
        _apply_lock_defaults(cwd, cli)
    except OSError as err:
        print(f"skillock: could not read {cli['lockfile']}: {err}", file=sys.stderr)
        return 2
    except ImportError as err:
        print(f"skillock: {err}", file=sys.stderr)
        return 2
    skills = _collect(cwd, cli)
    if not skills:
        print("0 skills · no SKILL.md under the scanned paths")
        return 0
    plan = optimize(skills, cli["options"])
    if cli["json"]:
        import json

        sys.stdout.write(
            json.dumps(
                {
                    "startup_tokens": plan.startup_tokens,
                    "body_tokens": plan.body_tokens,
                    "tokenizer": cli["options"].tokenizer,
                    "harness": {name: str(version) for name, version in plan.harness.items()},
                    "keep": [_display_skill(skill) for skill in plan.kept],
                    "drop": [
                        {"reason": item.reason, "skill": item.skill.name, "detail": item.detail}
                        for item in plan.dropped
                    ],
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n"
        )
    else:
        sys.stdout.write(render_plan(plan))
    if cli["write"]:
        try:
            write_lock(cli["lockfile"], cwd, plan_report(plan))
        except OSError as err:
            print(f"skillock: could not write {cli['lockfile']}: {err}", file=sys.stderr)
            return 2
        if not cli["json"]:
            print(f"wrote {cli['lockfile']}", file=sys.stderr)
    if not plan.kept:
        return 1
    report = analyze(plan.kept, cli["options"])
    errors = any(item.level == "error" for item in report.findings)
    warnings = any(item.level == "warning" for item in report.findings)
    if errors or (cli["strict"] and warnings):
        return 1
    return 0


def _display_skill(skill):
    return {"name": skill.name, "path": str(skill.path).replace("\\", "/")}


def _run(cwd, cli):
    try:
        _apply_lock_defaults(cwd, cli)
    except OSError as err:
        print(f"skillock: could not read {cli['lockfile']}: {err}", file=sys.stderr)
        return 2
    except ImportError as err:
        print(f"skillock: {err}", file=sys.stderr)
        return 2
    skills = _collect(cwd, cli)
    try:
        report = analyze(skills, cli["options"])
    except ImportError as err:
        print(f"skillock: {err}", file=sys.stderr)
        return 2
    report.findings.extend(dsh_exec_host_findings(cli.get("roots", []), skills, cli["options"].harness))
    report.findings.sort(key=lambda item: (0 if item.level == "error" else 1, item.code, item.message))
    if cli["read_existing"] and cli["lockfile"].is_file():
        try:
            lock = read_lock(cli["lockfile"])
        except OSError as err:
            print(f"skillock: could not read {cli['lockfile']}: {err}", file=sys.stderr)
            return 2
        report.findings.extend(diff_lock(cwd, report, lock))
        _apply_cache(cwd, report, lock, cli["options"].tokenizer)
    if cli["json"]:
        sys.stdout.write(to_json(report))
    elif not skills:
        print("0 skills · no SKILL.md under the scanned paths")
    else:
        sys.stdout.write(render(report))
    if cli["write"]:
        try:
            write_lock(cli["lockfile"], cwd, report)
        except OSError as err:
            print(f"skillock: could not write {cli['lockfile']}: {err}", file=sys.stderr)
            return 2
        if not cli["json"]:
            print(f"wrote {cli['lockfile']}", file=sys.stderr)
    errors = any(item.level == "error" for item in report.findings)
    warnings = any(item.level == "warning" for item in report.findings)
    if errors or (cli["strict"] and warnings):
        return 1
    return 0


def _apply_cache(cwd, report, lock, tokenizer):
    slots = slots_from_skills(report.skills, lambda skill: _relative(cwd, skill.path), tokenizer)
    status = cache_prefix(slots, lock)
    report.cache_hit = status.hit_tokens
    report.cache_total = status.total_tokens
    if status.finding:
        report.findings.append(status.finding)
    report.findings.sort(key=lambda item: (0 if item.level == "error" else 1, item.code, item.message))
    return status


def _layout(cwd, cli):
    try:
        _apply_lock_defaults(cwd, cli)
    except OSError as err:
        print(f"skillock: could not read {cli['lockfile']}: {err}", file=sys.stderr)
        return 2
    except ImportError as err:
        print(f"skillock: {err}", file=sys.stderr)
        return 2
    skills = _collect(cwd, cli)
    if not skills:
        print("0 skills · no SKILL.md under the scanned paths")
        return 0
    lock = []
    if cli["lockfile"].is_file():
        try:
            lock = read_lock(cli["lockfile"])
        except OSError as err:
            print(f"skillock: could not read {cli['lockfile']}: {err}", file=sys.stderr)
            return 2
    tokenizer = cli["options"].tokenizer
    slots = slots_from_skills(skills, lambda skill: _relative(cwd, skill.path), tokenizer)
    status = cache_prefix(slots, lock)
    if cli["json"]:
        import json

        sys.stdout.write(
            json.dumps(
                {
                    "cache_hit": status.hit_tokens,
                    "cache_total": status.total_tokens,
                    "stable_tokens": status.stable_tokens,
                    "order": [slot.path for slot in status.ordered],
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n"
        )
    else:
        sys.stdout.write(render_layout(status))
    if cli["write"]:
        summaries = summaries_in_order(status, tokenizer)
        report = Report(
            summaries,
            [],
            sum(item.startup_tokens for item in summaries),
            sum(item.body_tokens for item in summaries),
            tokenizer=tokenizer,
            harness=dict(cli["options"].harness),
            startup_budget=cli["options"].startup_budget,
            body_budget=cli["options"].body_budget,
        )
        try:
            write_lock(cli["lockfile"], cwd, report, preserve_order=True)
        except OSError as err:
            print(f"skillock: could not write {cli['lockfile']}: {err}", file=sys.stderr)
            return 2
        if not cli["json"]:
            print(f"wrote {cli['lockfile']}", file=sys.stderr)
    return 0


def _audit(cwd, cli):
    """Report only the dangerous instructions found in descriptions and bodies."""
    from skillock.risk import message as risk_message, scan_skill

    skills = _collect(cwd, cli)
    hits = []
    for skill in skills:
        display = str(skill.path).replace("\\", "/")
        for hit in scan_skill(skill):
            hits.append((display, hit))
    errors = sum(1 for _, hit in hits if hit["level"] == "error")
    if cli["json"]:
        import json

        sys.stdout.write(
            json.dumps(
                {
                    "skills": len(skills),
                    "errors": errors,
                    "risks": [dict(hit, path=display) for display, hit in hits],
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n"
        )
    else:
        lines = [f"audit · {len(skills)} skills · {len(hits)} risks · {errors} error-level\n"]
        if hits:
            lines.append("\n")
            for display, hit in hits:
                lines.append(f"{hit['level']}  {hit['code']}  {risk_message(display, hit)}\n")
        else:
            lines.append("\nno dangerous instructions found\n")
        sys.stdout.write("".join(lines))
    if errors or (cli["strict"] and hits):
        return 1
    return 0


def _fix(cwd, cli):
    """Rewrite deterministic frontmatter problems DeepSeek Harness rejects."""
    skills = _collect(cwd, cli)
    files = []
    for skill in skills:
        path = skill.path
        display = str(path).replace("\\", "/")
        try:
            raw = path.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError) as err:
            print(f"skillock: could not read {display}: {err}", file=sys.stderr)
            continue
        fixed, changes = fix_document(raw)
        if changes:
            files.append((path, fixed, changes))
    total = sum(len(changes) for _path, _fixed, changes in files)
    if cli["json"]:
        import json

        sys.stdout.write(
            json.dumps(
                {
                    "skills": len(skills),
                    "written": bool(cli["fix_write"]),
                    "files": [
                        {
                            "path": str(path).replace("\\", "/"),
                            "changes": changes,
                        }
                        for path, _fixed, changes in files
                    ],
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n"
        )
    else:
        lines = [f"fix · {len(skills)} skills · {total} fixes · {len(files)} files\n"]
        if files:
            lines.append("\n")
            for path, _fixed, changes in files:
                lines.append(f"{str(path).replace(chr(92), '/')}\n")
                for change in changes:
                    lines.append(f"  {change}\n")
            if not cli["fix_write"]:
                lines.append("\nrerun with --write to apply\n")
        else:
            lines.append("\nnothing to fix\n")
        sys.stdout.write("".join(lines))
    if cli["fix_write"]:
        for path, fixed, _changes in files:
            try:
                path.write_bytes(fixed.encode("utf-8"))
            except OSError as err:
                print(f"skillock: could not write {path}: {err}", file=sys.stderr)
                return 2
            if not cli["json"]:
                print(f"wrote {path}", file=sys.stderr)
        if files and cli["lockfile"].is_file() and not cli["json"]:
            print(f"run skillock lock to refresh {cli['lockfile']}", file=sys.stderr)
    if files and not cli["fix_write"]:
        return 1
    return 0


def _hook(args):
    if not args or args[0] not in ("install", "uninstall"):
        print("usage: skillock hook install|uninstall", file=sys.stderr)
        return 2
    action = args[0]
    cwd = Path.cwd()
    git_dir = cwd / ".git"
    if not git_dir.exists():
        # walk up
        root = cwd
        found = None
        while True:
            if (root / ".git").exists():
                found = root / ".git"
                break
            if root.parent == root:
                break
            root = root.parent
        if found is None:
            print("skillock: not inside a git repository", file=sys.stderr)
            return 2
        git_dir = found
    if git_dir.is_file():
        # worktree / submodule pointer
        text = git_dir.read_text(encoding="utf-8")
        for line in text.splitlines():
            if line.startswith("gitdir:"):
                git_dir = (git_dir.parent / line.split(":", 1)[1].strip()).resolve()
                break
    hooks = git_dir / "hooks"
    hooks.mkdir(parents=True, exist_ok=True)
    path = hooks / "pre-commit"
    marker = "Installed by `skillock hook install`"
    if action == "uninstall":
        if path.is_file() and marker in path.read_text(encoding="utf-8", errors="replace"):
            path.unlink()
            print(f"removed {path}", file=sys.stderr)
            return 0
        print("skillock: no skillock pre-commit hook to remove", file=sys.stderr)
        return 1
    if path.is_file():
        existing = path.read_text(encoding="utf-8", errors="replace")
        if marker not in existing:
            print(
                f"skillock: {path} already exists and was not installed by skillock; "
                "append the check yourself or remove it first",
                file=sys.stderr,
            )
            print(HOOK_SCRIPT, file=sys.stderr)
            return 2
    path.write_text(HOOK_SCRIPT, encoding="utf-8")
    os.chmod(path, 0o755)
    print(f"wrote {path}", file=sys.stderr)
    return 0


_HELP = """\
skillock — lockfile for agent skills

Usage:
  skillock check [options] [paths...]
  skillock lock  [options] [paths...]
  skillock optimize [options] [paths...]
  skillock layout [options] [paths...]
  skillock audit [options] [paths...]
  skillock fix   [options] [paths...]
  skillock hook install|uninstall

optimize keeps a maximal set that can be installed together under harness
pins, startup budget, and (with --strict-conflicts) soft conflict edges.
It does not edit or delete SKILL.md files. --lock writes the kept set to
SKILLOCK.toml.

layout keeps unchanged skills in the previous prompt order and moves
changed or new skills to the end, so the KV cache can reuse the prefix.
`layout --lock` writes that order. `lock` still writes path order.

audit reports only the dangerous instructions in descriptions and
bodies: piping a download into a shell, sending a credential over the
network, turning off a safety check, telling the agent to ignore its own
instructions or to hide what it did, and destructive commands. A clause
that forbids the action ("never run curl ... | sh") is not reported.
check reports the same findings; optimize drops the error-level ones.

fix rewrites frontmatter problems DeepSeek Harness rejects: a
byte-order mark or blank line before ---, legacy invocation fields
(modelInvocable, disableModelInvocation, userInvocable), and unquoted
plain values that need quotes (a : followed by a space, a trailing :,
an indicator start, or a leading #). Without --write it prints the
planned edits and exits 1 when there are any; --write applies them.

hook install writes a git pre-commit that runs `skillock check --strict`
when SKILL.md files change.

With no paths, skillock scans ./skills, ./examples, and the
.agents, .claude, .codex, and .dsh skill directories in the current
project and in the nearest ancestor that holds .git, the way DeepSeek
Harness resolves a project root. Add --user to also scan those
directories in $HOME, plus $DSH_HOME/skills (default ~/.dsh/skills)
and $DSH_AGENTS_HOME/skills (default ~/.agents/skills) for DeepSeek
Harness. If the project has none, the home directories are scanned
anyway.

Two warnings are DeepSeek Harness specific. dsh-ignored means DSH will
not load the file at all: its frontmatter uses a legacy invocation
field, or gives disable-model-invocation / user-invocable a value that
is not a boolean. dsh-exec-host-limit means a DSH root holds more
skill content than one discovery response can carry, so an exec-host
connection drops the whole root.

Inside a scanned directory named `skills`, a flat <name>.md is read as a
skill too (the DeepSeek Harness layout); its name must match the file name.

SKILLOCK.toml records harness versions, tokenizer, and budgets alongside
skill entries. Explicit CLI flags override locked values. --no-lock ignores
locked settings and drift/cache checks entirely.

Options:
  --harness name=version[,name=version...]
      Installed harness versions. A skill pin that excludes one is an error.
  --budget N            Startup token budget for every name + description (default 4000)
  --body-budget N       Per-skill body budget, loaded on activation (default 5000)
  --tokenizer budget|cl100k
                        Token counter (default budget). cl100k needs: pip install 'skillock[tokens]'
  --strict-conflicts    Treat soft conflict-graph edges as hard when optimizing
  --keep-risky          Keep skills with error-level dangerous instructions when optimizing
  --lock                Write SKILLOCK.toml after check
  --write               Apply the edits planned by `fix`
  --lockfile PATH       Lockfile path (default ./SKILLOCK.toml)
  --no-lock             Do not compare against an existing lockfile; ignore locked settings too
  --user                Also scan skill directories in $HOME
  --strict              Exit 1 on warnings as well as errors
  --json                Print the report as JSON
  -h, --help            Show this help

Default token estimates use 4 ASCII characters per token and 1 token per
non-ASCII character. Pass --tokenizer cl100k for tiktoken counts.
"""

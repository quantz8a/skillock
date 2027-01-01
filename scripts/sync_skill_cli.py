#!/usr/bin/env python3
"""Mirror the Python CLI into the skill directory.

Skill-only installs (npx skills add, DSH plugin markets) copy just
`skills/skillock/`, so that directory carries its own copy of the
zero-dependency Python package under `vendor/skillock/`.

Usage:
    python3 scripts/sync_skill_cli.py          # copy
    python3 scripts/sync_skill_cli.py --check  # exit 1 when out of sync
"""

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "python" / "skillock"
BUNDLED = ROOT / "skills" / "skillock" / "vendor" / "skillock"


def py_files(directory):
    if not directory.is_dir():
        return {}
    return {path.name: path.read_bytes() for path in sorted(directory.glob("*.py"))}


def differences():
    source = py_files(SOURCE)
    bundled = py_files(BUNDLED)
    problems = []
    for name, data in source.items():
        if name not in bundled:
            problems.append(f"missing: {name}")
        elif bundled[name] != data:
            problems.append(f"stale: {name}")
    for name in bundled:
        if name not in source:
            problems.append(f"extra: {name}")
    return problems


def sync():
    source = py_files(SOURCE)
    BUNDLED.mkdir(parents=True, exist_ok=True)
    for path in BUNDLED.glob("*.py"):
        if path.name not in source:
            path.unlink()
    for name, data in source.items():
        target = BUNDLED / name
        if not target.exists() or target.read_bytes() != data:
            target.write_bytes(data)
            print(f"copied: {name}")


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if "--check" in args:
        problems = differences()
        if problems:
            for problem in problems:
                print(f"skills/skillock/vendor/skillock: {problem}", file=sys.stderr)
            print("run: python3 scripts/sync_skill_cli.py", file=sys.stderr)
            return 1
        return 0
    sync()
    problems = differences()
    if problems:
        for problem in problems:
            print(problem, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

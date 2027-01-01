#!/usr/bin/env python3
"""Build the DSH skill pack zip for plugin markets.

The pack layout matches the `pack` registry format:

    manifest.json
    skills/skillock/SKILL.md
    skills/skillock/scripts/run.py
    skills/skillock/vendor/skillock/*.py

Usage:
    python3 scripts/build_dsh_pack.py [--out dist/skillock-dsh-pack-0.1.0.zip]
"""

import json
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL_DIR = ROOT / "skills" / "skillock"
sys.path.insert(0, str(ROOT / "scripts"))

import sync_skill_cli  # noqa: E402

ZIP_DATE = (2026, 1, 1, 0, 0, 0)


def read_frontmatter():
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    if not text.startswith("---"):
        raise SystemExit("skills/skillock/SKILL.md has no frontmatter")
    lines = text.splitlines()
    end = next((i for i, line in enumerate(lines[1:], 1) if line.strip() == "---"), None)
    if end is None:
        raise SystemExit("skills/skillock/SKILL.md frontmatter is not closed")
    header = "\n".join(lines[1:end])
    description = re.search(r"^description:\s*(.+)$", header, re.M)
    version = re.search(r"^\s*version:\s*[\"']?([^\"'\n]+?)[\"']?\s*$", header, re.M)
    if not description or not version:
        raise SystemExit("skills/skillock/SKILL.md is missing description or metadata.version")
    return description.group(1).strip(), version.group(1).strip()


def pack_files():
    for path in sorted(SKILL_DIR.rglob("*")):
        if not path.is_file():
            continue
        if "__pycache__" in path.parts or path.suffix == ".pyc":
            continue
        yield path, path.relative_to(ROOT).as_posix()


def build(out_path):
    if sync_skill_cli.main(["--check"]) != 0:
        raise SystemExit("bundled CLI is out of sync; run python3 scripts/sync_skill_cli.py")
    description, version = read_frontmatter()
    manifest = {
        "id": "skillock",
        "name": "skillock",
        "version": version,
        "description": description,
        "author": {"name": "quantz8a", "url": "https://github.com/quantz8a"},
        "license": "MIT",
        "skills": ["skillock"],
        "presets": [],
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as archive:
        info = zipfile.ZipInfo("manifest.json", date_time=ZIP_DATE)
        archive.writestr(info, json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
        for path, relative in pack_files():
            info = zipfile.ZipInfo(relative, date_time=ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, path.read_bytes())
    return out_path, manifest


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    out = None
    if "--out" in args:
        index = args.index("--out")
        if index + 1 >= len(args):
            print("--out needs a path", file=sys.stderr)
            return 2
        out = Path(args[index + 1])
    version = read_frontmatter()[1]
    if out is None:
        out = ROOT / "dist" / f"skillock-dsh-pack-{version}.zip"
    out_path, manifest = build(out)
    print(f"built {out_path} (skillock {manifest['version']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

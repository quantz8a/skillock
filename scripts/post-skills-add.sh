#!/usr/bin/env sh
# After `npx skills add …`, verify the installed set and refresh the lockfile.
# Usage:
#   npx skills add quantz8a/some-skill -g -y
#   ./scripts/post-skills-add.sh
# Or with an explicit harness:
#   ./scripts/post-skills-add.sh --harness opencode=2.0.1

set -eu

ROOT=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
export PYTHONPATH="${PYTHONPATH:-$ROOT/python}"

if command -v skillock >/dev/null 2>&1; then
  SKILLOCK=skillock
else
  SKILLOCK="python3 -m skillock"
fi

$SKILLOCK check --user --lock "$@"
echo "skillock: post-add check finished" >&2

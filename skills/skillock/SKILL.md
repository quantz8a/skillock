---
name: skillock
description: Check agent skills for token budget, conflicting instructions, duplicate names, tool clashes, and incompatible harness version pins. Use when installing skills, when an agent gets slower after skills are added, or when a skill breaks after a harness upgrade.
license: MIT
metadata:
  author: skillock
  version: "0.1.0"
---

After installing a new skill or upgrading a harness, run `skillock check` in the directory that contains the skills. Pass installed harness versions with `--harness opencode=2.0.1,claude=2.1.299`.

The first line of the report is the budget and conflict-graph counts. Errors mean duplicate names, a broken Agent Skills manifest, version pins that cannot be true together, or an installed harness sitting outside a pin. Warnings mean trigger overlap, opposite instructions (including Chinese 必须/禁止), tool-family clashes, opposite path intents, or a body over the activation budget.

Optional: `skillock optimize --lock` keeps a maximal set that can be installed together and writes `SKILLOCK.toml`. With `--strict-conflicts`, soft conflict edges become hard constraints.

Optional: `skillock layout --lock` puts unchanged skills first and changed skills last so the prompt prefix can stay in the KV cache. A `cache-order` warning means a dirty skill still sits in front of an unchanged one.

Optional: `skillock hook install` installs a git pre-commit that re-runs the check when `SKILL.md` changes. After `npx skills add`, run `scripts/post-skills-add.sh` (or `skillock check --user --lock`).

Write `SKILLOCK.toml` with `skillock lock` after accepting the report. Do not edit that file by hand. The lockfile also stores the tokenizer, budgets, and `[harness]` versions that were in effect; later runs reuse them unless a flag overrides them, and `--no-lock` ignores them.

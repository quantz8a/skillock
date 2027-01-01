---
name: skillock
description: Check agent skills for token budget, conflicting instructions, duplicate names, tool clashes, and incompatible harness version pins. Use when installing skills, when an agent gets slower after skills are added, or when a skill breaks after a harness upgrade.
license: MIT
metadata:
  author: skillock
  version: "0.1.0"
---

After installing a new skill or upgrading a harness, run `skillock check` in the directory that contains the skills. Pass installed harness versions with `--harness opencode=2.0.1,claude=2.1.299`. If `skillock` is not on PATH, run the copy bundled with this skill: `python3 <this skill's directory>/scripts/run.py check .` (Python 3.9+; after a DeepSeek Harness install the path is `python3 ~/.dsh/skills/skillock/scripts/run.py check .`).

The first line of the report is the budget and conflict-graph counts. Errors mean duplicate names, a broken Agent Skills manifest, version pins that cannot be true together, or an installed harness sitting outside a pin. Warnings mean trigger overlap, opposite instructions (including Chinese 必须/禁止), tool-family clashes, opposite path intents, or a body over the activation budget.

Optional: `skillock optimize --lock` keeps a maximal set that can be installed together and writes `SKILLOCK.toml`. With `--strict-conflicts`, soft conflict edges become hard constraints. A skill with an error-level dangerous instruction is dropped unless `--keep-risky` is passed.

Optional: `skillock audit` reports only dangerous instructions in descriptions and bodies: piping a download into a shell, sending a credential over the network, turning off a safety check, telling the agent to ignore its own instructions or to hide what it did, and destructive commands. A clause that forbids the action, or a command quoted as an example or a blocklist entry, is not reported.

Optional: `skillock layout --lock` puts unchanged skills first and changed skills last so the prompt prefix can stay in the KV cache. A `cache-order` warning means a dirty skill still sits in front of an unchanged one.

Optional: `skillock fix --write` rewrites frontmatter problems DeepSeek Harness rejects: a BOM or blank line before `---`, legacy invocation fields, and unquoted plain values that need quotes. Without `--write` it only prints the planned edits and exits 1.

Optional: `skillock hook install` installs a git pre-commit that re-runs the check when `SKILL.md` changes. After `npx skills add`, run `scripts/post-skills-add.sh` in the skillock repository (or `skillock check --user --lock`).

DeepSeek Harness skills under `.dsh/skills` and `$DSH_HOME/skills` (default `~/.dsh/skills`) are scanned too, and `--harness dsh=0.2.1` accepts `dsh`, `deepseek` or `deepseek-harness`. A flat `<root>/<name>.md` directly inside a directory named `skills` is read as a skill as well; its `name` must match the file name. Project roots follow the nearest `.git` ancestor, `$DSH_AGENTS_HOME/skills` is read too, the user DSH root skips `.system`, a blank `$DSH_HOME`/`$DSH_AGENTS_HOME` counts as unset, and two warnings are DSH specific: `dsh-ignored` (legacy or non-boolean invocation fields, plus YAML frontmatter DSH's parser rejects, including a BOM or blank line before `---`) and `dsh-exec-host-limit`.

Write `SKILLOCK.toml` with `skillock lock` after accepting the report. Do not edit that file by hand. The lockfile also stores the tokenizer, budgets, and `[harness]` versions that were in effect; later runs reuse them unless a flag overrides them, and `--no-lock` ignores them.

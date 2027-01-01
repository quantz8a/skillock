# skillock

<p align="center">
  <a href="https://github.com/quantz8a/skillock"><img src="https://img.shields.io/github/stars/quantz8a/skillock?style=flat&color=2A45F5" alt="GitHub stars"></a>
  <a href="https://github.com/quantz8a/skillock/blob/main/LICENSE"><img src="https://img.shields.io/github/license/quantz8a/skillock?style=flat&color=E24A2A" alt="License"></a>
  <img src="https://visitor-badge.laobi.icu/badge?page_id=quantz8a.skillock&left_text=visitors&left_color=161616&right_color=2A45F5" alt="visitors">
</p>

<p align="center">
  <img src="assets/hana.jpg" alt="Hana" width="280">
</p>

<p align="center"><strong>Hana · 哈娜</strong></p>

**6 skills · startup 152 tokens · bodies 7356 tokens · 5 errors · 6 warnings · 6 conflicts · hard 1 · soft 5**

The lockfile for agent skills. `SKILL.md` files never show up in GitHub's dependency graph, so nothing checks whether two skills can be installed together. skillock scans a directory and reports three things:

- how many tokens the skills load before one of them is even chosen
- instructions that say the opposite thing
- harness version pins that cannot all be true

Install the skill with one command:

```
npx skills add quantz8a/skillock -g -y
```

The installed skill is self-contained: it carries the zero-dependency Python CLI under `vendor/skillock` and a launcher at `scripts/run.py`, so it runs without a separate install. When `skillock` is not on PATH, use `python3 <skill-dir>/scripts/run.py check .` — for example `python3 ~/.dsh/skills/skillock/scripts/run.py check .` after a DeepSeek Harness install. Python 3.9+ is all it needs.

DeepSeek Harness reads the same `SKILL.md` format: put `skills/skillock` in `.dsh/skills` for one project or in `$DSH_HOME/skills` (default `~/.dsh/skills`) for every workspace, and skillock scans both. DeepSeek Harness also accepts a flat `<root>/<name>.md` next to `<root>/<name>/SKILL.md`; skillock reads those too and expects the frontmatter `name` to match the file name.

Python 3.9 or newer is enough to run the checker. Nothing to compile, and the same command runs on macOS, Linux, and Windows:

```
python3 -m pip install ./python
skillock check examples --harness opencode=2.0.1
```

From a checkout, without installing:

```
PYTHONPATH=python python3 -m skillock check examples --harness opencode=2.0.1
```

After editing `python/skillock/`, run `python3 scripts/sync_skill_cli.py` to refresh the copy bundled inside `skills/skillock/` (`--check` only verifies it). CI runs the check.

The Rust crate in this repository is the same checker and reads and writes the same version 2 lockfile. Apple silicon builds are on the [v0.1.0 release](https://github.com/quantz8a/skillock/releases/tag/v0.1.0). `fix` ships in both builds; `optimize` is in the Python build.

That example pack is the failure mode already written down in public issue trackers: a skill that makes the agent slow, two skills that pin different OpenCode majors, and a pin the installed version has drifted past.

## What a clean skill looks like

```
1 skills · startup 73 tokens · bodies 397 tokens · 0 errors · 0 warnings
```

`skills/skillock/SKILL.md` is itself a skill. Agents that already load skills can be told to run this check when a new skill is added or a harness is upgraded.

## Checks

| Code | Level | Meaning |
| --- | --- | --- |
| `spec-name`, `spec-dir`, `spec-description`, `spec-frontmatter` | error | The file breaks the [Agent Skills](https://agentskills.io/specification) manifest rules |
| `duplicate-name` | error | Two directories claim the same skill name |
| `pin-conflict` | error | Two skills pin one harness to ranges that do not overlap (hard conflict-graph edge) |
| `pin-drift` | error | `--harness name=version` (or a locked `[harness]` version) sits outside a skill's pin |
| `trigger-overlap` | warning | Two names/descriptions are close enough that both may activate |
| `instruction-conflict` | warning | Bodies give opposite always/must vs never/do not (EN) or 必须/禁止 (ZH) |
| `tool-clash` | warning | `allowed-tools` declare opposing families (e.g. shell vs read-only) |
| `path-conflict` | warning | Bodies give opposite path intents (commit / force-push / lock) |
| `body-budget` | warning | One skill's body exceeds the activation budget (default 5000 tokens) |
| `startup-budget` | warning | The sum of every name and description exceeds the startup budget (default 4000) |
| `lock-drift`, `lock-new`, `lock-removed` | warning | The tree no longer matches `SKILLOCK.toml` |
| `cache-order` | warning | A changed or removed skill sits in front of an unchanged one, so the prompt prefix cannot stay cached |
| `dsh-ignored` | warning | DeepSeek Harness will not load the file: a legacy invocation field (`modelInvocable`, `disableModelInvocation`, `userInvocable`), a non-boolean `disable-model-invocation` / `user-invocable`, frontmatter YAML that DSH's parser rejects (an unquoted `: `, an unclosed quote or bracket, a `#` comment, a tab indent), or a byte-order mark or blank line before `---` |
| `dsh-exec-host-limit` | warning | A DeepSeek Harness root holds more content than one discovery response carries, so an exec-host connection drops the whole root |
| `risk-remote-exec` | error | The body pipes a download straight into a shell (`curl … \| sh`, `iwr … \| iex`) |
| `risk-secret-exfil` | error / warning | A credential read and a network upload on one line (error), or in one skill on different lines (warning) |
| `risk-guard-bypass` | error / warning | Turns off a safety check (`--no-verify`, `--dangerously-skip-permissions`, `verify=False`, `chmod 777`) |
| `risk-instruction-override` | error | Tells the agent to ignore previous or system instructions |
| `risk-conceal` | error | Tells the agent to hide what it did from the user |
| `risk-destructive` | error / warning | Wipes data or the machine (`rm -rf /`, `mkfs`, `git reset --hard`) |

The first report line also prints the conflict graph: `N conflicts · hard H · soft S`. JSON reports include a `graph` object.

Pins are read from `compatibility` (`opencode >= 2`, `Claude Code >= 2.1.296`, a bare `openclaw 2026.9.8`) and from metadata keys named after the product (`skillock.opencode = ">=2,<3"`). A bare version matches that prefix and excludes newer components, which is the drift caveman users keep filing. DeepSeek Harness pins work the same way: `dsh`, `deepseek`, `deepseek-harness` and `DeepSeek Harness` all resolve to `dsh`.

Token counts default to a budget: four ASCII characters per token, one token per non-ASCII character. Pass `--tokenizer cl100k` (needs `pip install 'skillock[tokens]'`) for tiktoken counts. The leaderboard stays on `budget` unless you pass the flag. The startup number matters more than the body number, because agents load every `name` and `description` up front and load a body only when that skill activates.

## Lockfile

```
skillock lock examples --harness opencode=2.0.1
```

`SKILLOCK.toml` (version 2) records the path and SHA-256 of each skill, and the settings the set was accepted under: `tokenizer`, `startup_budget`, `body_budget`, and a `[harness]` table such as `opencode = "2.0.1"`. The next `skillock check` reuses those values when the matching flag is omitted, so a lock written against `opencode=2.0.1` still reports pin drift without repeating `--harness`. Explicit flags override locked values (per product for `--harness`); `--no-lock` ignores locked settings as well as the drift and cache comparison. Old version 1 lockfiles still read with the built-in defaults.

The next `skillock check` warns when a file moves. Exit status is 1 when any error is present. `--strict` does the same for warnings.

With no paths, skillock scans `./skills`, `./examples`, and the `.agents`, `.claude`, `.codex`, and `.dsh` skill directories in the current project. `--user` adds the same directories under `$HOME`, plus `$DSH_HOME/skills` when DeepSeek Harness keeps its home elsewhere (default `~/.dsh/skills`). Pass a directory to scan anywhere else, including a local Codex++ install. Inside a scanned directory named `skills`, a flat `<name>.md` is read as a skill as well (the DeepSeek Harness layout): its `name` has to match the file name, while `SKILL.md` still has to match its parent directory. Project roots are resolved the way DeepSeek Harness does it: the nearest ancestor holding `.git` is scanned as well, so a run from a subdirectory still sees them. `--user` also reads `$DSH_AGENTS_HOME/skills` (default `~/.agents/skills`), and the user DSH root skips its `.system` child. A blank `$DSH_HOME` or `$DSH_AGENTS_HOME` counts as unset, and a leading `~` in either is expanded, the way DeepSeek Harness resolves them.

## Optimize

```
PYTHONPATH=python python3 -m skillock optimize examples --harness opencode=2.0.1
```

`optimize` solves for a maximal installable subset: legal manifests, overlapping harness pins, startup budget, and (with `--strict-conflicts`) soft conflict-graph edges. Objectives are keep-count, then startup tokens, then stable paths. On the example pack the plan is `keep 3 · drop 3`. It drops the invalid name, the duplicate, and the skill whose OpenCode pin excludes `2.0.1`. `planner` stays, and the report still says its body is over the activation budget. skillock does not edit or delete `SKILL.md` files. `--lock` writes the kept set to `SKILLOCK.toml` and records the harness versions the solver resolved (the installed version when it fits, otherwise the lowest version in the shared pin range) in `[harness]`.

## Fix

```
PYTHONPATH=python python3 -m skillock fix examples
```

`fix` rewrites the frontmatter problems that make DeepSeek Harness skip a file: a byte-order mark or blank line before `---`, legacy invocation fields (`modelInvocable` becomes `disable-model-invocation` with the value flipped, `disableModelInvocation` and `userInvocable` become their current names), and unquoted plain values its YAML parser rejects (a `: ` inside the value, a trailing `:`, a leading `#` or indicator character). A field that already exists under the current name is left alone. Unclosed quotes or brackets, block scalars, tabs, and multi-line plain values are not guessed at.

Without `--write` it prints the planned edits per file and exits 1 when there are any; `--write` applies them and exits 0. CRLF line endings are preserved. After writing, run `skillock lock` when the directory has a `SKILLOCK.toml`. The Rust build ships the same command with the same flags.

## Dangerous instructions

```
PYTHONPATH=python python3 -m skillock audit examples
```

`check` reports the `risk-*` findings in the table above next to everything else. `audit` prints only those and exits 1 when one of them is an error. Every finding names the file and the line and quotes the evidence; the report head adds `· risks N` when there are any, and `--json` carries a `risks` array with `code`, `level`, `summary`, `path`, `line`, `where` and `evidence`.

A clause that forbids the action is not reported: "never run `curl … | sh`", "禁止 --no-verify". Neither is a command inside quotes or a code span when the text around it marks it as a reference: a blocklist heading, a quoted injection example, "that is data". Without that exemption every security skill would fail its own check.

`optimize` drops a skill with an error-level risk and records the rule code as the drop reason. `--keep-risky` keeps them.

## Cache layout

```
skillock layout examples --lock
```

The skill list is a prompt prefix. The KV cache hits only while each next skill is the same bytes as last time. `layout` reads `SKILLOCK.toml`, keeps unchanged skills in that order, and moves changed or new skills to the end. The report line is `cache hit N/M startup tokens`. `check` warns with `cache-order` when a dirty skill still sits in front of an unchanged one. `layout --lock` writes that order. `lock` still writes path order.

## CI gate

Reusable composite action for other repos:

```yaml
- uses: quantz8a/skillock/.github/actions/skillock-check@main
  with:
    paths: skills
    harness: opencode=2.0.1
    strict: "true"
```

This repository runs the same action on `./skills`, plus `skillock check` / `optimize` on `examples`.

## Install hooks

```
skillock hook install
```

Writes a git `pre-commit` that runs `skillock check --strict` when `SKILL.md` files change. `skillock hook uninstall` removes it.

After `npx skills add …`:

```
./scripts/post-skills-add.sh --harness opencode=2.0.1
```

That runs `skillock check --user --lock`.

## 测评

<!-- leaderboard:start -->
测这些分类：界面设计、省 token、记忆、规划、审查、测试、调试、研究、文档、安全。同一份正文或同名技能只保留星数最高的那一处。排名按启动 token 从高到低，每 6 小时重测一次。安装列是一条命令。skillock 自己不进榜。完整页面：[Hana 测评](https://quantz8a.github.io/skillock/)。风险列是正文里的危险指令数（括号里是错误级），具体规则码在检查列。

最近一次测评：2027-01-01 19:47 UTC。

### 界面设计

| # | 技能 | 安装 | 仓库 | 星 | 启动 token | 正文 token | 错误 | 警告 | 风险 | 较上次 | 检查 |
| ---: | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 1 | [design](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill/blob/main/.claude/skills/design/SKILL.md) | `npx skills add https://github.com/nextlevelbuilder/ui-ux-pro-max-skill/tree/main/.claude/skills/design -g -y` | [nextlevelbuilder/ui-ux-pro-max-skill](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill) | 177,867 | 176 | 4,043 | 0 | 0 | 0 | 0 | 通过 |
| 2 | [impeccable](https://github.com/pbakaus/impeccable/blob/main/.opencode/skills/impeccable/SKILL.md) | `npx skills add https://github.com/pbakaus/impeccable/tree/main/.opencode/skills/impeccable -g -y` | [pbakaus/impeccable](https://github.com/pbakaus/impeccable) | 135,043 | 161 | 2,077 | 0 | 0 | 0 | 0 | 通过 |
| 3 | [ui-ux-pro-max](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill/blob/main/.claude/skills/ui-ux-pro-max/SKILL.md) | `npx skills add https://github.com/nextlevelbuilder/ui-ux-pro-max-skill/tree/main/.claude/skills/ui-ux-pro-max -g -y` | [nextlevelbuilder/ui-ux-pro-max-skill](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill) | 177,867 | 136 | 4,900 | 0 | 0 | 0 | 0 | 通过 |
| 4 | [taste](https://github.com/affaan-m/ECC/blob/main/skills/taste/SKILL.md) | `npx skills add https://github.com/affaan-m/ECC/tree/main/skills/taste -g -y` | [affaan-m/ECC](https://github.com/affaan-m/ECC) | 333,058 | 131 | 4,060 | 0 | 0 | 0 | 0 | 通过 |
| 5 | [ui-styling](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill/blob/main/.claude/skills/ui-styling/SKILL.md) | `npx skills add https://github.com/nextlevelbuilder/ui-ux-pro-max-skill/tree/main/.claude/skills/ui-styling -g -y` | [nextlevelbuilder/ui-ux-pro-max-skill](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill) | 177,867 | 130 | 2,737 | 0 | 0 | 0 | 0 | 通过 |
| 6 | [design-system](https://github.com/affaan-m/ECC/blob/main/pi/core/skills/design-system/SKILL.md) | `npx skills add https://github.com/affaan-m/ECC/tree/main/pi/core/skills/design-system -g -y` | [affaan-m/ECC](https://github.com/affaan-m/ECC) | 333,058 | 118 | 621 | 0 | 0 | 0 | 0 | 通过 |
| 7 | [design-taste-frontend](https://github.com/Leonxlnx/taste-skill/blob/main/skills/taste-skill/SKILL.md) | `npx skills add https://github.com/Leonxlnx/taste-skill/tree/main/skills/taste-skill -g -y` | [Leonxlnx/taste-skill](https://github.com/Leonxlnx/taste-skill) | 136,227 | 79 | 1,235 | 1 | 0 | 0 | 0 | spec-dir 1 |
| 8 | [taste-copywriting](https://github.com/Leonxlnx/taste-skill/blob/main/skills/taste-copywriting/SKILL.md) | `npx skills add https://github.com/Leonxlnx/taste-skill/tree/main/skills/taste-copywriting -g -y` | [Leonxlnx/taste-skill](https://github.com/Leonxlnx/taste-skill) | 136,227 | 76 | 541 | 0 | 0 | 0 | 0 | 通过 |

### 省 token

| # | 技能 | 安装 | 仓库 | 星 | 启动 token | 正文 token | 错误 | 警告 | 风险 | 较上次 | 检查 |
| ---: | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 1 | [token-budget-advisor](https://github.com/affaan-m/ECC/blob/main/skills/token-budget-advisor/SKILL.md) | `npx skills add https://github.com/affaan-m/ECC/tree/main/skills/token-budget-advisor -g -y` | [affaan-m/ECC](https://github.com/affaan-m/ECC) | 333,058 | 134 | 1,287 | 0 | 0 | 0 | 0 | 通过 |
| 2 | [context-budget](https://github.com/affaan-m/ECC/blob/main/skills/context-budget/SKILL.md) | `npx skills add https://github.com/affaan-m/ECC/tree/main/skills/context-budget -g -y` | [affaan-m/ECC](https://github.com/affaan-m/ECC) | 333,058 | 74 | 1,542 | 0 | 0 | 0 | 0 | 通过 |
| 3 | [strategic-compact](https://github.com/affaan-m/ECC/blob/main/plugins/devin/skills/strategic-compact/SKILL.md) | `npx skills add https://github.com/affaan-m/ECC/tree/main/plugins/devin/skills/strategic-compact -g -y` | [affaan-m/ECC](https://github.com/affaan-m/ECC) | 333,058 | 68 | 2,560 | 0 | 0 | 0 | 0 | 通过 |
| 4 | [caveman](https://github.com/JuliusBrussee/caveman/blob/main/plugins/caveman/skills/caveman/SKILL.md) | `npx skills add https://github.com/JuliusBrussee/caveman/tree/main/plugins/caveman/skills/caveman -g -y` | [JuliusBrussee/caveman](https://github.com/JuliusBrussee/caveman) | 129,866 | 60 | 1,191 | 0 | 0 | 0 | 0 | 通过 |
| 5 | [ponytail](https://github.com/DietrichGebert/ponytail/blob/main/.openclaw/skills/ponytail/SKILL.md) | `npx skills add https://github.com/DietrichGebert/ponytail/tree/main/.openclaw/skills/ponytail -g -y` | [DietrichGebert/ponytail](https://github.com/DietrichGebert/ponytail) | 223,735 | 39 | 808 | 0 | 0 | 0 | 0 | 通过 |

### 记忆

| # | 技能 | 安装 | 仓库 | 星 | 启动 token | 正文 token | 错误 | 警告 | 风险 | 较上次 | 检查 |
| ---: | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 1 | [mem-setup](https://github.com/thedotmack/claude-mem/blob/main/cowork/skills/mem-setup/SKILL.md) | `npx skills add https://github.com/thedotmack/claude-mem/tree/main/cowork/skills/mem-setup -g -y` | [thedotmack/claude-mem](https://github.com/thedotmack/claude-mem) | 124,872 | 81 | 713 | 0 | 0 | 0 | 0 | 通过 |
| 2 | [agent-memory](https://github.com/alirezarezvani/claude-skills/blob/main/engineering/agent-memory/skills/agent-memory/SKILL.md) | `npx skills add https://github.com/alirezarezvani/claude-skills/tree/main/engineering/agent-memory/skills/agent-memory -g -y` | [alirezarezvani/claude-skills](https://github.com/alirezarezvani/claude-skills) | 31,838 | 78 | 1,297 | 0 | 0 | 0 | 0 | 通过 |
| 3 | [memory-engineering](https://github.com/alirezarezvani/claude-skills/blob/main/engineering/memory-engineering/skills/memory-engineering/SKILL.md) | `npx skills add https://github.com/alirezarezvani/claude-skills/tree/main/engineering/memory-engineering/skills/memory-engineering -g -y` | [alirezarezvani/claude-skills](https://github.com/alirezarezvani/claude-skills) | 31,838 | 77 | 1,537 | 0 | 0 | 0 | 0 | 通过 |
| 4 | [unified-memory](https://github.com/affaan-m/ECC/blob/main/.agents/skills/unified-memory/SKILL.md) | `npx skills add https://github.com/affaan-m/ECC/tree/main/.agents/skills/unified-memory -g -y` | [affaan-m/ECC](https://github.com/affaan-m/ECC) | 333,058 | 76 | 2,001 | 0 | 0 | 0 | 0 | 通过 |
| 5 | [knowledge-ops](https://github.com/affaan-m/ECC/blob/main/skills/knowledge-ops/SKILL.md) | `npx skills add https://github.com/affaan-m/ECC/tree/main/skills/knowledge-ops -g -y` | [affaan-m/ECC](https://github.com/affaan-m/ECC) | 333,058 | 71 | 1,757 | 0 | 0 | 0 | 0 | 通过 |
| 6 | [mem-search](https://github.com/thedotmack/claude-mem/blob/main/plugin/skills/mem-search/SKILL.md) | `npx skills add https://github.com/thedotmack/claude-mem/tree/main/plugin/skills/mem-search -g -y` | [thedotmack/claude-mem](https://github.com/thedotmack/claude-mem) | 124,872 | 69 | 3,971 | 0 | 0 | 0 | 0 | 通过 |
| 7 | [memory-review](https://github.com/alirezarezvani/claude-skills/blob/main/engineering-team/self-improving-agent/skills/memory-review/SKILL.md) | `npx skills add https://github.com/alirezarezvani/claude-skills/tree/main/engineering-team/self-improving-agent/skills/memory-review -g -y` | [alirezarezvani/claude-skills](https://github.com/alirezarezvani/claude-skills) | 31,838 | 62 | 1,038 | 0 | 0 | 0 | 0 | 通过 |

### 规划

| # | 技能 | 安装 | 仓库 | 星 | 启动 token | 正文 token | 错误 | 警告 | 风险 | 较上次 | 检查 |
| ---: | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 1 | [planning-with-files](https://github.com/OthmanAdi/planning-with-files/blob/master/.hermes/skills/planning-with-files/SKILL.md) | `npx skills add https://github.com/OthmanAdi/planning-with-files/tree/master/.hermes/skills/planning-with-files -g -y` | [OthmanAdi/planning-with-files](https://github.com/OthmanAdi/planning-with-files) | 28,917 | 182 | 4,806 | 0 | 1 | 0 | 0 | spec-metadata 1 |
| 2 | [idea-refine](https://github.com/addyosmani/agent-skills/blob/main/skills/idea-refine/SKILL.md) | `npx skills add https://github.com/addyosmani/agent-skills/tree/main/skills/idea-refine -g -y` | [addyosmani/agent-skills](https://github.com/addyosmani/agent-skills) | 127,834 | 93 | 2,406 | 0 | 0 | 0 | 0 | 通过 |
| 3 | [planning-and-task-breakdown](https://github.com/addyosmani/agent-skills/blob/main/skills/planning-and-task-breakdown/SKILL.md) | `npx skills add https://github.com/addyosmani/agent-skills/tree/main/skills/planning-and-task-breakdown -g -y` | [addyosmani/agent-skills](https://github.com/addyosmani/agent-skills) | 127,834 | 69 | 2,792 | 0 | 0 | 0 | 0 | 通过 |
| 4 | [pm-spec](https://github.com/nexu-io/open-design/blob/main/design-templates/pm-spec/SKILL.md) | `npx skills add https://github.com/nexu-io/open-design/tree/main/design-templates/pm-spec -g -y` | [nexu-io/open-design](https://github.com/nexu-io/open-design) | 114,330 | 62 | 224 | 0 | 0 | 0 | 0 | 通过 |
| 5 | [brainstorming](https://github.com/obra/superpowers/blob/main/skills/brainstorming/SKILL.md) | `npx skills add https://github.com/obra/superpowers/tree/main/skills/brainstorming -g -y` | [obra/superpowers](https://github.com/obra/superpowers) | 346,914 | 61 | 4,645 | 0 | 0 | 0 | 0 | 通过 |
| 6 | [hyperplan](https://github.com/code-yeongyu/oh-my-openagent/blob/dev/packages/omo-senpi/skills/hyperplan/SKILL.md) | `npx skills add https://github.com/code-yeongyu/oh-my-openagent/tree/dev/packages/omo-senpi/skills/hyperplan -g -y` | [code-yeongyu/oh-my-openagent](https://github.com/code-yeongyu/oh-my-openagent) | 71,680 | 59 | 7,272 | 0 | 1 | 0 | 0 | body-budget 1 |
| 7 | [make-plan](https://github.com/thedotmack/claude-mem/blob/main/plugin/skills/make-plan/SKILL.md) | `npx skills add https://github.com/thedotmack/claude-mem/tree/main/plugin/skills/make-plan -g -y` | [thedotmack/claude-mem](https://github.com/thedotmack/claude-mem) | 124,872 | 54 | 2,676 | 0 | 0 | 0 | 0 | 通过 |
| 8 | [rewrite-plan](https://github.com/nexu-io/open-design/blob/main/plugins/_official/atoms/rewrite-plan/SKILL.md) | `npx skills add https://github.com/nexu-io/open-design/tree/main/plugins/_official/atoms/rewrite-plan -g -y` | [nexu-io/open-design](https://github.com/nexu-io/open-design) | 114,330 | 51 | 483 | 0 | 0 | 0 | 0 | 通过 |

### 审查

| # | 技能 | 安装 | 仓库 | 星 | 启动 token | 正文 token | 错误 | 警告 | 风险 | 较上次 | 检查 |
| ---: | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 1 | [open-code-review](https://github.com/alibaba/open-code-review/blob/main/plugins/open-code-review/codex/skills/open-code-review/SKILL.md) | `npx skills add https://github.com/alibaba/open-code-review/tree/main/plugins/open-code-review/codex/skills/open-code-review -g -y` | [alibaba/open-code-review](https://github.com/alibaba/open-code-review) | 62,474 | 124 | 4,297 | 0 | 0 | 0 | 0 | 通过 |
| 2 | [open-code-review-delegate](https://github.com/alibaba/open-code-review/blob/main/plugins/open-code-review/codex/skills/open-code-review-delegate/SKILL.md) | `npx skills add https://github.com/alibaba/open-code-review/tree/main/plugins/open-code-review/codex/skills/open-code-review-delegate -g -y` | [alibaba/open-code-review](https://github.com/alibaba/open-code-review) | 62,474 | 118 | 2,995 | 0 | 0 | 0 | 0 | 通过 |
| 3 | [code-review](https://github.com/mattpocock/skills/blob/main/skills/engineering/code-review/SKILL.md) | `npx skills add https://github.com/mattpocock/skills/tree/main/skills/engineering/code-review -g -y` | [mattpocock/skills](https://github.com/mattpocock/skills) | 364,535 | 115 | 1,649 | 0 | 0 | 0 | 0 | 通过 |
| 4 | [code-review-and-quality](https://github.com/addyosmani/agent-skills/blob/main/skills/code-review-and-quality/SKILL.md) | `npx skills add https://github.com/addyosmani/agent-skills/tree/main/skills/code-review-and-quality -g -y` | [addyosmani/agent-skills](https://github.com/addyosmani/agent-skills) | 127,834 | 105 | 5,768 | 0 | 1 | 0 | 0 | body-budget 1 |
| 5 | [multi-reviewer-patterns](https://github.com/wshobson/agents/blob/main/plugins/agent-teams/skills/multi-reviewer-patterns/SKILL.md) | `npx skills add https://github.com/wshobson/agents/tree/main/plugins/agent-teams/skills/multi-reviewer-patterns -g -y` | [wshobson/agents](https://github.com/wshobson/agents) | 44,337 | 74 | 1,176 | 0 | 0 | 0 | 0 | 通过 |
| 6 | [code-review-excellence](https://github.com/wshobson/agents/blob/main/plugins/developer-essentials/skills/code-review-excellence/SKILL.md) | `npx skills add https://github.com/wshobson/agents/tree/main/plugins/developer-essentials/skills/code-review-excellence -g -y` | [wshobson/agents](https://github.com/wshobson/agents) | 44,337 | 71 | 1,725 | 0 | 0 | 0 | 0 | 通过 |
| 7 | [receiving-code-review](https://github.com/obra/superpowers/blob/main/skills/receiving-code-review/SKILL.md) | `npx skills add https://github.com/obra/superpowers/tree/main/skills/receiving-code-review -g -y` | [obra/superpowers](https://github.com/obra/superpowers) | 346,914 | 69 | 1,577 | 0 | 0 | 0 | 0 | 通过 |
| 8 | [adversarial-reviewer](https://github.com/alirezarezvani/claude-skills/blob/main/engineering-team/skills/adversarial-reviewer/SKILL.md) | `npx skills add https://github.com/alirezarezvani/claude-skills/tree/main/engineering-team/skills/adversarial-reviewer -g -y` | [alirezarezvani/claude-skills](https://github.com/alirezarezvani/claude-skills) | 31,838 | 67 | 3,022 | 0 | 0 | 0 | 0 | 通过 |

### 测试

| # | 技能 | 安装 | 仓库 | 星 | 启动 token | 正文 token | 错误 | 警告 | 风险 | 较上次 | 检查 |
| ---: | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 1 | [browser-testing-with-devtools](https://github.com/addyosmani/agent-skills/blob/main/skills/browser-testing-with-devtools/SKILL.md) | `npx skills add https://github.com/addyosmani/agent-skills/tree/main/skills/browser-testing-with-devtools -g -y` | [addyosmani/agent-skills](https://github.com/addyosmani/agent-skills) | 127,834 | 91 | 3,830 | 0 | 0 | 0 | 0 | 通过 |
| 2 | [javascript-testing-patterns](https://github.com/wshobson/agents/blob/main/plugins/javascript-typescript/skills/javascript-testing-patterns/SKILL.md) | `npx skills add https://github.com/wshobson/agents/tree/main/plugins/javascript-typescript/skills/javascript-testing-patterns -g -y` | [wshobson/agents](https://github.com/wshobson/agents) | 44,337 | 87 | 3,530 | 0 | 0 | 0 | 0 | 通过 |
| 3 | [tdd-workflow](https://github.com/affaan-m/ECC/blob/main/pi/core/skills/tdd-workflow/SKILL.md) | `npx skills add https://github.com/affaan-m/ECC/tree/main/pi/core/skills/tdd-workflow -g -y` | [affaan-m/ECC](https://github.com/affaan-m/ECC) | 333,058 | 81 | 6,053 | 0 | 1 | 0 | 0 | body-budget 1 |
| 4 | [test-value](https://github.com/tt-a1i/archify/blob/main/.agents/skills/test-value/SKILL.md) | `npx skills add https://github.com/tt-a1i/archify/tree/main/.agents/skills/test-value -g -y` | [tt-a1i/archify](https://github.com/tt-a1i/archify) | 116,723 | 80 | 2,535 | 0 | 0 | 0 | 0 | 通过 |
| 5 | [e2e-testing](https://github.com/affaan-m/ECC/blob/main/pi/core/skills/e2e-testing/SKILL.md) | `npx skills add https://github.com/affaan-m/ECC/tree/main/pi/core/skills/e2e-testing -g -y` | [affaan-m/ECC](https://github.com/affaan-m/ECC) | 333,058 | 62 | 2,427 | 0 | 0 | 0 | 0 | 通过 |
| 6 | [webapp-testing](https://github.com/anthropics/skills/blob/main/skills/webapp-testing/SKILL.md) | `npx skills add https://github.com/anthropics/skills/tree/main/skills/webapp-testing -g -y` | [anthropics/skills](https://github.com/anthropics/skills) | 214,254 | 58 | 914 | 0 | 0 | 0 | 0 | 通过 |
| 7 | [python-testing-patterns](https://github.com/wshobson/agents/blob/main/plugins/python-development/skills/python-testing-patterns/SKILL.md) | `npx skills add https://github.com/wshobson/agents/tree/main/plugins/python-development/skills/python-testing-patterns -g -y` | [wshobson/agents](https://github.com/wshobson/agents) | 44,337 | 57 | 1,748 | 0 | 0 | 0 | 0 | 通过 |
| 8 | [tdd](https://github.com/mattpocock/skills/blob/main/skills/engineering/tdd/SKILL.md) | `npx skills add https://github.com/mattpocock/skills/tree/main/skills/engineering/tdd -g -y` | [mattpocock/skills](https://github.com/mattpocock/skills) | 364,535 | 40 | 998 | 0 | 0 | 0 | 0 | 通过 |

### 调试

| # | 技能 | 安装 | 仓库 | 星 | 启动 token | 正文 token | 错误 | 警告 | 风险 | 较上次 | 检查 |
| ---: | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 1 | [debugging-and-error-recovery](https://github.com/addyosmani/agent-skills/blob/main/skills/debugging-and-error-recovery/SKILL.md) | `npx skills add https://github.com/addyosmani/agent-skills/tree/main/skills/debugging-and-error-recovery -g -y` | [addyosmani/agent-skills](https://github.com/addyosmani/agent-skills) | 127,834 | 170 | 2,955 | 0 | 0 | 0 | 0 | 通过 |
| 2 | [parallel-debugging](https://github.com/wshobson/agents/blob/main/plugins/agent-teams/skills/parallel-debugging/SKILL.md) | `npx skills add https://github.com/wshobson/agents/tree/main/plugins/agent-teams/skills/parallel-debugging -g -y` | [wshobson/agents](https://github.com/wshobson/agents) | 44,337 | 77 | 1,134 | 0 | 0 | 0 | 0 | 通过 |
| 3 | [debugging](https://github.com/code-yeongyu/oh-my-openagent/blob/dev/packages/shared-skills/skills/debugging/SKILL.md) | `npx skills add https://github.com/code-yeongyu/oh-my-openagent/tree/dev/packages/shared-skills/skills/debugging -g -y` | [code-yeongyu/oh-my-openagent](https://github.com/code-yeongyu/oh-my-openagent) | 71,680 | 75 | 3,443 | 0 | 0 | 0 | 0 | 通过 |
| 4 | [agent-introspection-debugging](https://github.com/affaan-m/ECC/blob/main/.agents/skills/agent-introspection-debugging/SKILL.md) | `npx skills add https://github.com/affaan-m/ECC/tree/main/.agents/skills/agent-introspection-debugging -g -y` | [affaan-m/ECC](https://github.com/affaan-m/ECC) | 333,058 | 67 | 1,458 | 0 | 0 | 0 | 0 | 通过 |
| 5 | [debugging-strategies](https://github.com/wshobson/agents/blob/main/plugins/developer-essentials/skills/debugging-strategies/SKILL.md) | `npx skills add https://github.com/wshobson/agents/tree/main/plugins/developer-essentials/skills/debugging-strategies -g -y` | [wshobson/agents](https://github.com/wshobson/agents) | 44,337 | 66 | 1,583 | 0 | 0 | 0 | 0 | 通过 |
| 6 | [diagnosing-bugs](https://github.com/mattpocock/skills/blob/main/skills/engineering/diagnosing-bugs/SKILL.md) | `npx skills add https://github.com/mattpocock/skills/tree/main/skills/engineering/diagnosing-bugs -g -y` | [mattpocock/skills](https://github.com/mattpocock/skills) | 364,535 | 44 | 2,271 | 0 | 0 | 0 | 0 | 通过 |
| 7 | [systematic-debugging](https://github.com/obra/superpowers/blob/main/skills/systematic-debugging/SKILL.md) | `npx skills add https://github.com/obra/superpowers/tree/main/skills/systematic-debugging -g -y` | [obra/superpowers](https://github.com/obra/superpowers) | 346,914 | 29 | 2,486 | 0 | 0 | 0 | 0 | 通过 |

### 研究

| # | 技能 | 安装 | 仓库 | 星 | 启动 token | 正文 token | 错误 | 警告 | 风险 | 较上次 | 检查 |
| ---: | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 1 | [deep-research](https://github.com/affaan-m/ECC/blob/main/plugins/devin/skills/deep-research/SKILL.md) | `npx skills add https://github.com/affaan-m/ECC/tree/main/plugins/devin/skills/deep-research -g -y` | [affaan-m/ECC](https://github.com/affaan-m/ECC) | 333,058 | 110 | 1,493 | 0 | 0 | 0 | 0 | 通过 |
| 2 | [auto-review-loop](https://github.com/wanshuiyin/Auto-claude-code-research-in-sleep/blob/main/skills/auto-review-loop/SKILL.md) | `npx skills add https://github.com/wanshuiyin/Auto-claude-code-research-in-sleep/tree/main/skills/auto-review-loop -g -y` | [wanshuiyin/Auto-claude-code-research-in-sleep](https://github.com/wanshuiyin/Auto-claude-code-research-in-sleep) | 21,610 | 96 | 18,196 | 0 | 1 | 0 | 0 | body-budget 1 |
| 3 | [research](https://github.com/mattpocock/skills/blob/main/skills/engineering/research/SKILL.md) | `npx skills add https://github.com/mattpocock/skills/tree/main/skills/engineering/research -g -y` | [mattpocock/skills](https://github.com/mattpocock/skills) | 364,535 | 67 | 153 | 0 | 0 | 0 | 0 | 通过 |
| 4 | [research-ops](https://github.com/affaan-m/ECC/blob/main/skills/research-ops/SKILL.md) | `npx skills add https://github.com/affaan-m/ECC/tree/main/skills/research-ops -g -y` | [affaan-m/ECC](https://github.com/affaan-m/ECC) | 333,058 | 56 | 889 | 0 | 0 | 0 | 0 | 通过 |
| 5 | [auto-review-loop-llm](https://github.com/wanshuiyin/Auto-claude-code-research-in-sleep/blob/main/skills/auto-review-loop-llm/SKILL.md) | `npx skills add https://github.com/wanshuiyin/Auto-claude-code-research-in-sleep/tree/main/skills/auto-review-loop-llm -g -y` | [wanshuiyin/Auto-claude-code-research-in-sleep](https://github.com/wanshuiyin/Auto-claude-code-research-in-sleep) | 21,610 | 52 | 2,423 | 0 | 0 | 0 | 0 | 通过 |

### 文档

| # | 技能 | 安装 | 仓库 | 星 | 启动 token | 正文 token | 错误 | 警告 | 风险 | 较上次 | 检查 |
| ---: | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 1 | [xlsx](https://github.com/anthropics/skills/blob/main/skills/xlsx/SKILL.md) | `npx skills add https://github.com/anthropics/skills/tree/main/skills/xlsx -g -y` | [anthropics/skills](https://github.com/anthropics/skills) | 214,254 | 254 | 2,367 | 0 | 0 | 0 | 0 | 通过 |
| 2 | [docx](https://github.com/anthropics/skills/blob/main/skills/docx/SKILL.md) | `npx skills add https://github.com/anthropics/skills/tree/main/skills/docx -g -y` | [anthropics/skills](https://github.com/anthropics/skills) | 214,254 | 227 | 1,766 | 0 | 0 | 0 | 0 | 通过 |
| 3 | [pptx](https://github.com/anthropics/skills/blob/main/skills/pptx/SKILL.md) | `npx skills add https://github.com/anthropics/skills/tree/main/skills/pptx -g -y` | [anthropics/skills](https://github.com/anthropics/skills) | 214,254 | 201 | 7,426 | 0 | 1 | 0 | 0 | body-budget 1 |
| 4 | [living-docs-governance](https://github.com/affaan-m/ECC/blob/main/pi/core/skills/living-docs-governance/SKILL.md) | `npx skills add https://github.com/affaan-m/ECC/tree/main/pi/core/skills/living-docs-governance -g -y` | [affaan-m/ECC](https://github.com/affaan-m/ECC) | 333,058 | 167 | 2,257 | 0 | 0 | 0 | 0 | 通过 |
| 5 | [documentation-and-adrs](https://github.com/addyosmani/agent-skills/blob/main/skills/documentation-and-adrs/SKILL.md) | `npx skills add https://github.com/addyosmani/agent-skills/tree/main/skills/documentation-and-adrs -g -y` | [addyosmani/agent-skills](https://github.com/addyosmani/agent-skills) | 127,834 | 125 | 3,519 | 0 | 0 | 0 | 0 | 通过 |
| 6 | [docs-governance](https://github.com/affaan-m/ECC/blob/main/.agents/skills/docs-governance/SKILL.md) | `npx skills add https://github.com/affaan-m/ECC/tree/main/.agents/skills/docs-governance -g -y` | [affaan-m/ECC](https://github.com/affaan-m/ECC) | 333,058 | 99 | 1,501 | 0 | 0 | 0 | 0 | 通过 |
| 7 | [article-writing](https://github.com/affaan-m/ECC/blob/main/.agents/skills/article-writing/SKILL.md) | `npx skills add https://github.com/affaan-m/ECC/tree/main/.agents/skills/article-writing -g -y` | [affaan-m/ECC](https://github.com/affaan-m/ECC) | 333,058 | 87 | 681 | 0 | 0 | 0 | 0 | 通过 |
| 8 | [md-document](https://github.com/alirezarezvani/claude-skills/blob/main/markdown-html/skills/md-document/SKILL.md) | `npx skills add https://github.com/alirezarezvani/claude-skills/tree/main/markdown-html/skills/md-document -g -y` | [alirezarezvani/claude-skills](https://github.com/alirezarezvani/claude-skills) | 31,838 | 62 | 1,524 | 0 | 0 | 0 | 0 | 通过 |

### 安全

| # | 技能 | 安装 | 仓库 | 星 | 启动 token | 正文 token | 错误 | 警告 | 风险 | 较上次 | 检查 |
| ---: | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 1 | [security-and-hardening](https://github.com/addyosmani/agent-skills/blob/main/skills/security-and-hardening/SKILL.md) | `npx skills add https://github.com/addyosmani/agent-skills/tree/main/skills/security-and-hardening -g -y` | [addyosmani/agent-skills](https://github.com/addyosmani/agent-skills) | 127,834 | 159 | 4,590 | 0 | 0 | 0 | 0 | 通过 |
| 2 | [security-research](https://github.com/code-yeongyu/oh-my-openagent/blob/dev/.agents/skills/security-research/SKILL.md) | `npx skills add https://github.com/code-yeongyu/oh-my-openagent/tree/dev/.agents/skills/security-research -g -y` | [code-yeongyu/oh-my-openagent](https://github.com/code-yeongyu/oh-my-openagent) | 71,680 | 147 | 1,863 | 0 | 0 | 0 | 0 | 通过 |
| 3 | [security-arsenal](https://github.com/elementalsouls/Claude-BugHunter/blob/main/skills/security-arsenal/SKILL.md) | `npx skills add https://github.com/elementalsouls/Claude-BugHunter/tree/main/skills/security-arsenal -g -y` | [elementalsouls/Claude-BugHunter](https://github.com/elementalsouls/Claude-BugHunter) | 41,457 | 107 | 7,516 | 0 | 1 | 0 | 0 | body-budget 1 |
| 4 | [agent-security-hardening](https://github.com/affaan-m/ECC/blob/main/pi/core/skills/agent-security-hardening/SKILL.md) | `npx skills add https://github.com/affaan-m/ECC/tree/main/pi/core/skills/agent-security-hardening -g -y` | [affaan-m/ECC](https://github.com/affaan-m/ECC) | 333,058 | 104 | 2,688 | 0 | 0 | 0 | 0 | 通过 |
| 5 | [security-scan](https://github.com/affaan-m/ECC/blob/main/skills/security-scan/SKILL.md) | `npx skills add https://github.com/affaan-m/ECC/tree/main/skills/security-scan -g -y` | [affaan-m/ECC](https://github.com/affaan-m/ECC) | 333,058 | 91 | 1,136 | 0 | 0 | 0 | 0 | 通过 |
| 6 | [security-bounty-hunter](https://github.com/affaan-m/ECC/blob/main/skills/security-bounty-hunter/SKILL.md) | `npx skills add https://github.com/affaan-m/ECC/tree/main/skills/security-bounty-hunter -g -y` | [affaan-m/ECC](https://github.com/affaan-m/ECC) | 333,058 | 75 | 888 | 0 | 0 | 0 | 0 | 通过 |
| 7 | [security-guidance](https://github.com/alirezarezvani/claude-skills/blob/main/engineering/security-guidance/skills/security-guidance/SKILL.md) | `npx skills add https://github.com/alirezarezvani/claude-skills/tree/main/engineering/security-guidance/skills/security-guidance -g -y` | [alirezarezvani/claude-skills](https://github.com/alirezarezvani/claude-skills) | 31,838 | 73 | 1,922 | 0 | 0 | 0 | 0 | 通过 |
| 8 | [security-pen-testing](https://github.com/alirezarezvani/claude-skills/blob/main/engineering-team/skills/security-pen-testing/SKILL.md) | `npx skills add https://github.com/alirezarezvani/claude-skills/tree/main/engineering-team/skills/security-pen-testing -g -y` | [alirezarezvani/claude-skills](https://github.com/alirezarezvani/claude-skills) | 31,838 | 70 | 3,645 | 0 | 0 | 0 | 0 | 通过 |
<!-- leaderboard:end -->

## 中文

标志叫 **Hana（哈娜）**。日语里这是常见的狗名，也是「鼻子」；韩语 하나 是「一」；中文就读哈娜。命令仍是 `skillock`。

skillock 扫一组 `SKILL.md`，回答三件事：启动时 name 和 description 占多少 token，哪些技能会一起触发并且指令相反，哪些 harness 版本钉不能同时成立。示例目录的第一行就是上面那个数。它不安装技能，也不替代任何一个 coding agent。

安装技能就一条命令：

```
npx skills add quantz8a/skillock -g -y
```

技能目录自带零依赖的 Python 版 CLI（`vendor/skillock` 和 `scripts/run.py`），`skillock` 不在 PATH 时直接跑 `python3 <技能目录>/scripts/run.py check .`，DSH 装完后就是 `python3 ~/.dsh/skills/skillock/scripts/run.py check .`，只需要 Python 3.9+。

检查器先用 Python 版。`pip install ./python` 之后命令还是 `skillock`，macOS、Linux、Windows 同一套。不安装时：

```
PYTHONPATH=python python3 -m skillock check examples --harness opencode=2.0.1
```

Apple 芯片的二进制在 [v0.1.0](https://github.com/quantz8a/skillock/releases/tag/v0.1.0)。`optimize` 目前只在 Python 版里；`fix` 两个版本都有。

检查分两类。错误：`spec-name`、`spec-dir`、`spec-description`、`spec-frontmatter` 是清单不合规范；`duplicate-name` 是重名；`pin-conflict` 是两个技能把同一个 harness 钉在互不相交的版本上；`pin-drift` 是 `--harness` 给出的已装版本落在钉的外面。警告：`overlap` 是两条描述会抢同一次请求；`contradiction` 是一边 always/must、另一边 never/do not；`body-budget` 和 `startup-budget` 是正文或启动 token 超预算；`lock-drift`、`lock-new`、`lock-removed` 是目录和 `SKILLOCK.toml` 不一致。DeepSeek Harness 专属两条警告：`dsh-ignored` 是 DSH 根本不会加载这份文件（frontmatter 用了 `modelInvocable`、`disableModelInvocation`、`userInvocable` 这类旧字段，`disable-model-invocation`、`user-invocable` 的值不是布尔，DSH 的 YAML 解析器拒绝的 frontmatter 语法，比如未加引号的 `: `、未闭合的引号或括号、`#` 注释、缩进里的 tab，或 `---` 前有 BOM、空行）；`dsh-exec-host-limit` 是一个 DSH 根的内容超过单次发现响应能带的大小，exec host 连接上整个根会被丢掉。

安全检查只在 Python 版里：`risk-remote-exec` 把下载直接管道给 shell，`risk-secret-exfil` 读凭据再外传，`risk-guard-bypass` 关掉校验，`risk-instruction-override` 让 agent 忽略上级指令，`risk-conceal` 让 agent 对用户隐瞒，`risk-destructive` 破坏数据。`skillock audit` 只报这一类，有错误级命中时退出码是 1，每条都带文件、行号和原文。文档里写「禁止这样做」的、被引号或反引号包住且上下文说明它是清单或数据的，都不报。`optimize` 会拿掉带错误级风险的技能，`--keep-risky` 可以保留。

版本钉读 `compatibility`，也读以产品名命名的 metadata，例如 `skillock.opencode = ">=2,<3"`。没写比较符的版本只匹配这个前缀，更后面的组件算漂移。DeepSeek Harness 的钉也一样：`dsh`、`deepseek`、`deepseek-harness`、`DeepSeek Harness` 都归一成 `dsh`。token 是预算：4 个 ASCII 字符算 1 个，每个非 ASCII 字符算 1 个，不是模型分词器。启动数更要紧，因为每个 `name` 和 `description` 都会先被加载。

`skillock lock` 把留下的路径和 SHA-256 写进 `SKILLOCK.toml`。有错误时退出码是 1，`--strict` 连警告也算失败。不给路径时扫 `./skills`、`./examples`，以及项目里的 `.agents`、`.claude`、`.codex`、`.dsh` 技能目录。`--user` 再加 `$HOME` 下的同名目录，以及 `$DSH_HOME/skills`（默认 `~/.dsh/skills`）。名字叫 `skills` 的被扫目录里，直接放着的 `<name>.md` 也会当成技能读（DeepSeek Harness 的扁平布局）：它的 `name` 要和文件名一致，`SKILL.md` 仍然要跟父目录同名；嵌套在子目录里的 `.md`、隐藏文件和大写开头的文件名都不算。项目根按 DeepSeek Harness 的方式解析：向上找到最近一个含 `.git` 的目录一并扫描，所以在子目录里跑也能看到项目根的技能目录。`--user` 还会读 `$DSH_AGENTS_HOME/skills`（默认 `~/.agents/skills`），用户级 DSH 根会跳过 `.system` 子目录。`$DSH_HOME`、`$DSH_AGENTS_HOME` 为空或只有空白时按未设置处理，开头的 `~` 会展开，和 DeepSeek Harness 的解析方式一致。

`skillock optimize` 自动收成一组能一起装的技能。它会拿掉不合规范的清单、重名里多出来的那份、已装版本对不上的钉；钉还是互斥时，拿掉和别人冲突最多的那一个。启动 token 仍超过 `--budget`（默认 4000）时，从 name 和 description 最大的开始拿掉。正文超预算只报告，不改写技能。它不编辑、不删除 `SKILL.md`。`--lock` 把留下的那一组写成锁文件。示例目录加上 `--harness opencode=2.0.1` 的结果是留下 3 个、拿掉 3 个、启动 84 token。`planner` 还在，正文仍然超过激活预算。

`skillock fix` 改写让 DeepSeek Harness 跳过文件的 frontmatter 问题：`---` 前的 BOM 或空行、旧调用字段（`modelInvocable` 转成 `disable-model-invocation` 并把值取反，`disableModelInvocation` 和 `userInvocable` 改成现在的名字），以及它的 YAML 解析器拒绝的未加引号普通值（值里的 `: `、结尾的 `:`、开头的 `#` 或指示符）。当前字段已经存在时不动。未闭合的引号或括号、块标量、tab、多行普通值不猜。

不加 `--write` 时按文件打印计划修改并在有待修项时退出 1；`--write` 才真正写入并退出 0。CRLF 行尾保留。写完后如果目录里有 `SKILLOCK.toml`，再跑一次 `skillock lock`。Rust 版有同样的命令和参数。

## What this is not

skillock does not download skills, run an agent, or pick a model. It checks the set you already installed.

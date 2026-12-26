# 锁文件不只锁文件：把 opencode 2.0.1 也锁进 SKILLOCK.toml

**摘要：** 以前 --harness 只在这一次命令里有效，下一次 check 就忘了。SKILLOCK.toml v2 把 harness、tokenizer 和预算一起锁进去，不带参数也能报出 pin-drift。

**封面：** 用仓库里的 `assets/hana.jpg`。

**正文图：** `docs/wechat/lock-v2-comic.jpg`（四格漫画，放第一段后）、`docs/wechat/lock-context.png`（放 v2 字段说明前）、`docs/wechat/lock-drift-demo.png`（放演示段后）。

**作者：** Hana

锁文件最容易让人误会的一点：以为锁住文件就锁住了全部。

![四格漫画：旧锁只记文件，v2 把 harness 决定锁进去](lock-v2-comic.jpg)

skillock 的 `optimize --lock` 会挑一组能一起装的技能。带上 `--harness opencode=2.0.1`，把选中的技能写进 `SKILLOCK.toml`。但以前的锁文件只记每个技能的 `path` 和 `sha256`，没有记「这组技能是按 OpenCode 2.0.1 选的」。

第二天 CI 跑 `skillock check`，没人再写一遍 `--harness opencode=2.0.1`。新装进来的技能写着 `opencode <2`，检查结果没有 pin-drift——2.0.1 这个决定被留在了上一次的终端里。

`--budget`、`--body-budget`、`--tokenizer cl100k` 也一样。命令行上说过一次，锁文件里没有痕迹。

![锁文件 v2：除了文件哈希，还记下 tokenizer、预算和 harness](lock-context.png)

## v2 多写了什么

```toml
version = 2
startup_tokens = 22
body_tokens = 21
skill_count = 2
tokenizer = "budget"
startup_budget = 4000
body_budget = 5000

[harness]
opencode = "2.0.1"

[[skills]]
...
```

`tokenizer`、两个预算和 `[harness]` 都是「这次决定」的一部分。下一次 `check`、`lock`、`layout`、`optimize` 在没带对应参数时，直接沿用锁文件里的值。老版本（version 1）的锁没有这些字段，照样能读，按默认值走。

优先级只有一条：**显式参数 > 锁文件 > 默认值**。`--harness` 按产品覆盖：只写 `--harness claude=2.1.299` 时，锁里的 opencode 还在。`--no-lock` 则连锁里的设置一起忽略，回到内置默认值，也不比对锁里的哈希。

`optimize --lock` 还会把求解器解出来的 harness 版本写进 `[harness]`：如果技能钉 `opencode >=2,<3`，又没告诉它本机装的是哪版，锁里就写 `opencode = "2"`。之后不带 `--harness` 的 `check` 会按 2 来查漂移。

## 实际跑一遍

两个小技能 aaa、bbb 都不钉版本，先按 OpenCode 2.0.1 生成锁。

```
$ skillock optimize . --harness opencode=2.0.1 --lock
optimize · keep 2 · drop 0 · startup 22 tokens · bodies 21 tokens
```

锁的开头多了一组设置：`tokenizer = "budget"`、`startup_budget = 4000`、`body_budget = 5000`，以及一张 `[harness]` 表：

```toml
[harness]
opencode = "2.0.1"
```

然后加一个 ccc，它写着 `compatibility: opencode <2`。这回**不带 `--harness`**：

```
$ skillock check .
error  pin-drift  installed opencode 2.0.1 is outside ccc pin opencode <2
warning  lock-new  ccc/SKILL.md is not in the lockfile (ccc)
exit 1
```

同一个目录，加 `--no-lock` 再跑：

```
$ skillock check . --no-lock
3 skills · startup 32 tokens · bodies 30 tokens · 0 errors · 0 warnings · 0 conflicts · hard 0 · soft 0
exit 0
```

文件一个没动，差别只在 2.0.1 有没有被锁记住。旧版锁文件就是右边：检查「失忆」，漂移看不见。

![带锁检查报出 pin-drift，--no-lock 则 0 errors](lock-drift-demo.png)

## 这一版是小模型写的

设计稿写清楚之后，Python 侧 `engine.py`、`solve.py`、`cli.py` 的实现交给本机运行的小模型 **Qwen4-35B-A3B（4-bit，本地 qwen4_server :8000）** 生成；Rust 侧照同一份设计补齐 parity。Hana 修了一处 Python 3.9 的引号语法，再用测试兜底。

验证结果：Python 19 个单元测试通过，Rust 12 个测试通过（11 个单元 + 1 个集成）；`check examples --harness opencode=2.0.1` 仍是 5 errors · 6 warnings · 6 conflicts，退出 1；`optimize examples --harness opencode=2.0.1` 仍是 keep 3 · drop 3 · startup 84，退出 0；skillock 自测 1 skills · startup 73 · bodies 397 · 0 errors · 0 warnings。

小模型写进真实项目，靠的不是模型多大，而是设计够窄、规则够清楚、每一步都有测试能证伪。锁文件 v2 就是这种改动：三个字段、一张表、一条优先级。

## 一条命令

```
npx skills add quantz8a/skillock -g -y
```

或者从仓库装 Python 版：

```
python3 -m pip install "skillock @ git+https://github.com/quantz8a/skillock.git#subdirectory=python"
skillock check
```

榜每 6 小时重测一次：https://quantz8a.github.io/skillock/

仓库：https://github.com/quantz8a/skillock

"""The example pack must report the same gap as the Rust tests."""

import json
import unittest
from pathlib import Path
from unittest import mock

from skillock import engine as engine_module
from skillock.engine import (
    Options,
    Version,
    analyze,
    discover,
    estimate_tokens,
    load_skill,
    optimize,
    parse_constraint,
    parse_document,
    plan_report,
    ranges_overlap,
    render_plan,
    satisfies,
    to_json,
)
from skillock.graph import build_graph
from skillock.engine import _content_words, _jaccard

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "examples"
FIXTURES = Path(__file__).resolve().parent / "fixtures"


class ExamplePackTest(unittest.TestCase):
    def test_reports_the_gap(self):
        files = discover([EXAMPLES])
        self.assertEqual(len(files), 6, files)
        skills = [load_skill(path) for path in files]
        options = Options(harness={"opencode": Version.parse("2.0.1")})
        report = analyze(skills, options)
        found = {item.code for item in report.findings}
        for code in (
            "spec-name",
            "spec-dir",
            "duplicate-name",
            "pin-conflict",
            "pin-drift",
            "trigger-overlap",
            "instruction-conflict",
            "body-budget",
        ):
            self.assertIn(code, found, report.findings)
        self.assertEqual(report.startup_tokens, 152)
        self.assertEqual(report.body_tokens, 7356)
        errors = sum(item.level == "error" for item in report.findings)
        self.assertEqual(errors, 5)
        self.assertIsNotNone(report.graph)
        self.assertGreater(report.graph.hard_count, 0)
        self.assertGreater(report.graph.soft_count, 0)
        self.assertGreater(report.body_tokens, report.startup_tokens)

    def test_json_graph_nodes_match_edge_indices(self):
        skills = [load_skill(path) for path in discover([EXAMPLES])]
        report = analyze(skills, Options(harness={"opencode": Version.parse("2.0.1")}))
        payload = json.loads(to_json(report))
        nodes = payload["graph"]["nodes"]
        self.assertEqual([node["name"] for node in nodes], [skill.name for skill in skills])
        self.assertEqual([node["index"] for node in nodes], list(range(len(skills))))
        for edge in payload["graph"]["edges"]:
            left = nodes[edge["left"]]["name"]
            right = nodes[edge["right"]]["name"]
            if edge["kind"] == "pin-conflict":
                self.assertEqual({left, right}, {"terse-writer", "thorough-writer"})
                self.assertIn("terse-writer", edge["reason"])
                self.assertIn("thorough-writer", edge["reason"])

    def test_pins(self):
        installed = Version.parse("2.0.1")
        lower = parse_constraint(">=2")
        upper = parse_constraint("<2")
        self.assertTrue(satisfies(installed, lower))
        self.assertFalse(satisfies(installed, upper))
        self.assertFalse(ranges_overlap(lower, upper))
        pinned = parse_constraint("2026.9.8")
        self.assertFalse(satisfies(Version.parse("2026.10.3"), pinned))
        self.assertTrue(satisfies(Version.parse("2026.9.8"), pinned))

    def test_plain_description_continues(self):
        doc = parse_document(
            "---\nname: backtest\ndescription: first line\n  second line\n---\n\nbody\n"
        )
        self.assertEqual(doc.description, "first line second line")
        self.assertEqual(doc.body, "body")
        self.assertEqual(doc.errors, [])

    def test_optimize_keeps_a_set_that_can_be_installed(self):
        skills = [load_skill(path) for path in discover([EXAMPLES])]
        plan = optimize(skills, Options(harness={"opencode": Version.parse("2.0.1")}))
        reasons = {item.skill.name: item.reason for item in plan.dropped}
        self.assertEqual(reasons["thorough-writer"], "pin-drift")
        self.assertEqual(reasons["Bad_Name"], "spec-name")
        self.assertEqual(reasons["same-name"], "duplicate-name")
        kept = {skill.name for skill in plan.kept}
        self.assertIn("terse-writer", kept)
        self.assertIn("planner", kept)
        self.assertIn("same-name", kept)
        self.assertNotIn("thorough-writer", kept)
        self.assertGreaterEqual(len(plan.kept), 3)
        report = analyze(plan.kept, Options(harness={"opencode": Version.parse("2.0.1")}))
        self.assertFalse(any(item.level == "error" for item in report.findings))
        self.assertLessEqual(plan.startup_tokens, 4000)
        self.assertEqual(str(plan.harness["opencode"]), "2.0.1")

    def test_token_budget_rounds_up(self):
        self.assertEqual(estimate_tokens("abcd"), 1)
        self.assertEqual(estimate_tokens("abcde"), 2)
        self.assertEqual(estimate_tokens("ab cd"), 2)
        self.assertEqual(estimate_tokens("哈"), 1)

    def test_chinese_instruction_and_tool_clash(self):
        skills = [load_skill(path) for path in discover([FIXTURES])]
        names = {skill.name for skill in skills}
        self.assertEqual(names, {"zh-must", "zh-forbid", "tool-readonly", "tool-shell"})
        report = analyze(skills, Options())
        codes = {item.code for item in report.findings}
        self.assertIn("instruction-conflict", codes)
        self.assertIn("tool-clash", codes)
        self.assertIn("trigger-overlap", codes)
        self.assertTrue(any("zh-must" in item.message and "zh-forbid" in item.message for item in report.findings))

    def test_path_conflict_on_commit_intents(self):
        terse = load_skill(EXAMPLES / "terse-writer" / "SKILL.md")
        thorough = load_skill(EXAMPLES / "thorough-writer" / "SKILL.md")
        graph = build_graph([terse, thorough], _content_words, _jaccard)
        kinds = {edge.kind for edge in graph.edges}
        self.assertIn("path-conflict", kinds)
        self.assertIn("instruction-conflict", kinds)

    def test_optimize_plan_uses_the_selected_tokenizer(self):
        def fake_estimate(text, tokenizer="budget"):
            return len(text) if tokenizer == "budget" else len(text) * 10

        skills = [load_skill(path) for path in discover([EXAMPLES])]
        with mock.patch.object(engine_module, "estimate_tokens", fake_estimate):
            plan = optimize(skills, Options(tokenizer="cl100k"))
            report = plan_report(plan)
            rendered = render_plan(plan)
        rows = {skill.name: skill for skill in report.skills}
        for skill in plan.kept:
            startup = (len(skill.name) + len(skill.description)) * 10
            self.assertEqual(rows[skill.name].startup_tokens, startup)
            self.assertEqual(rows[skill.name].body_tokens, len(skill.body) * 10)
            self.assertIn(f"  {startup:6}  {skill.name}  ", rendered)
        for skill in plan.over_body:
            self.assertIn(f"  {len(skill.body) * 10:6}  {skill.name}\n", rendered)
        self.assertEqual(report.tokenizer, "cl100k")
        self.assertEqual(report.startup_tokens, plan.startup_tokens)
        self.assertEqual(report.startup_tokens, sum(row.startup_tokens for row in report.skills))
        self.assertTrue(rendered.startswith("optimize · "))
        self.assertIn("· tokenizer cl100k", rendered.splitlines()[0])

    def test_cl100k_requires_tiktoken(self):
        try:
            import tiktoken  # noqa: F401
        except ImportError:
            with self.assertRaises(ImportError):
                estimate_tokens("hello", "cl100k")
        else:
            self.assertGreater(estimate_tokens("hello world", "cl100k"), 0)


if __name__ == "__main__":
    unittest.main()

"""DeepSeek Harness support: product aliases, pins and skill roots."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from skillock.engine import (
    Options,
    Version,
    analyze,
    canonical_product,
    discover,
    load_skill,
    local_roots,
    pins_from_metadata,
    pins_from_text,
    satisfies,
    user_roots,
)

SKILL = """---
name: {name}
description: {description}
compatibility: {compatibility}
---

body
"""


def write(path, name, description="desc", compatibility="dsh >=0.2"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        SKILL.format(name=name, description=description, compatibility=compatibility),
        encoding="utf-8",
    )
    return path


class ProductAliasTests(unittest.TestCase):
    def test_aliases_canonicalize_to_dsh(self):
        for name in ("dsh", "DSH", "deepseek", "DeepSeek", "deepseek-harness",
                     "deepseek_harness", "DeepSeek Harness", " deepseek harness "):
            self.assertEqual(canonical_product(name), "dsh", name)

    def test_text_pin(self):
        pins = pins_from_text("DeepSeek Harness >=0.2")
        self.assertEqual([pin.product for pin in pins], ["dsh"])
        self.assertTrue(satisfies(Version.parse("0.2.5"), pins[0].range))
        self.assertFalse(satisfies(Version.parse("0.1.9"), pins[0].range))

    def test_text_pin_with_two_mentions(self):
        pins = pins_from_text("dsh >=0.2 and dsh <0.3")
        self.assertEqual([(pin.product, pin.raw) for pin in pins],
                         [("dsh", "dsh >=0.2"), ("dsh", "dsh <0.3")])

    def test_metadata_pin(self):
        for key in ("dsh", "deepseek", "deepseek-harness", "skillock.dsh"):
            pins = pins_from_metadata({key: ">=0.2"})
            self.assertEqual([pin.product for pin in pins], ["dsh"], key)

    def test_installed_version_outside_a_pin_is_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write(Path(tmp) / "alpha" / "SKILL.md", "alpha")
            # The CLI canonicalizes --harness keys, so an alias has to land on dsh.
            harness = {canonical_product("deepseek"): Version.parse("0.1.0")}
            report = analyze([load_skill(path)], Options(harness=harness))
        self.assertIn("pin-drift", {item.code for item in report.findings})

    def test_two_dsh_pins_that_cannot_hold_together_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = write(Path(tmp) / "alpha" / "SKILL.md", "alpha", compatibility="dsh >=0.3")
            second = write(Path(tmp) / "beta" / "SKILL.md", "beta", compatibility="dsh <0.2")
            report = analyze([load_skill(first), load_skill(second)], Options())
        self.assertIn("pin-conflict", {item.code for item in report.findings})


class RootTests(unittest.TestCase):
    def test_project_dsh_skills_root_is_scanned(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / ".dsh" / "skills" / "alpha" / "SKILL.md", "alpha")
            self.assertIn(root / ".dsh" / "skills", local_roots(root))

    def test_user_roots_follow_dsh_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            dsh_home = Path(tmp) / "dsh-home"
            (dsh_home / "skills" / "alpha").mkdir(parents=True)
            env = dict(os.environ, DSH_HOME=str(dsh_home), HOME=tmp, USERPROFILE=tmp)
            with mock.patch.dict(os.environ, env, clear=True):
                roots = user_roots()
            self.assertIn(dsh_home / "skills", roots)

    def test_user_roots_default_to_home_dsh(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".dsh" / "skills").mkdir(parents=True)
            env = dict(os.environ, HOME=tmp, USERPROFILE=tmp)
            env.pop("DSH_HOME", None)
            with mock.patch.dict(os.environ, env, clear=True):
                roots = user_roots()
            self.assertIn(home / ".dsh" / "skills", roots)


class FlatLayoutTests(unittest.TestCase):
    """DeepSeek Harness also loads a skill from <root>/<name>.md."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_flat_file_in_a_skills_root_is_discovered(self):
        path = write(self.root / ".dsh" / "skills" / "alpha.md", "alpha")
        self.assertEqual(discover([self.root / ".dsh" / "skills"]), [path])
        report = analyze([load_skill(path)], Options())
        self.assertNotIn("spec-dir", {item.code for item in report.findings})

    def test_flat_file_name_must_match_the_frontmatter_name(self):
        path = write(self.root / "skills" / "alpha.md", "beta")
        report = analyze([load_skill(path)], Options())
        messages = [item.message for item in report.findings if item.code == "spec-dir"]
        self.assertEqual(len(messages), 1, messages)
        self.assertIn("file name", messages[0])
        self.assertIn("alpha", messages[0])

    def test_directory_layout_still_checks_the_parent_directory(self):
        path = write(self.root / "skills" / "alpha" / "SKILL.md", "beta")
        report = analyze([load_skill(path)], Options())
        messages = [item.message for item in report.findings if item.code == "spec-dir"]
        self.assertEqual(len(messages), 1, messages)
        self.assertIn("parent directory", messages[0])
        self.assertIn("alpha", messages[0])

    def test_nested_and_stray_markdown_is_not_a_skill(self):
        skills = self.root / "skills"
        write(skills / "alpha" / "SKILL.md", "alpha")
        write(skills / "alpha" / "notes.md", "notes")
        write(skills / "README.md", "readme")
        write(skills / "Upper.md", "upper")
        write(self.root / "top.md", "top")
        found = discover([skills, self.root])
        self.assertEqual([path.name for path in found], ["SKILL.md"])
        self.assertEqual(found, [skills / "alpha" / "SKILL.md"])

    def test_hidden_and_symlinked_files_are_skipped(self):
        skills = self.root / "skills"
        real = write(skills / "real.md", "real")
        write(skills / ".hidden.md", "hidden")
        os.symlink(real, skills / "link.md")
        self.assertEqual(discover([skills]), [real])

    def test_an_explicit_file_path_follows_the_same_rule(self):
        path = write(self.root / "skills" / "alpha.md", "alpha")
        stray = write(self.root / "top.md", "top")
        self.assertEqual(discover([path]), [path])
        self.assertEqual(discover([stray]), [])

    def test_cli_reports_a_flat_skill(self):
        project = self.root / "project"
        write(project / ".dsh" / "skills" / "alpha.md", "alpha")
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
        result = subprocess.run(
            [sys.executable, "-m", "skillock", "check", "--json"],
            cwd=project,
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual([skill["name"] for skill in payload["skills"]], ["alpha"])
        self.assertEqual(payload["findings"], [])


if __name__ == "__main__":
    unittest.main()

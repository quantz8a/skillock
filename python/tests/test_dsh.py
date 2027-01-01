"""DeepSeek Harness support: product aliases, pins and skill roots."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from skillock.engine import (
    Options,
    Version,
    analyze,
    canonical_product,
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


if __name__ == "__main__":
    unittest.main()

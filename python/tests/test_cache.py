"""KV-cache layout keeps a stable prompt prefix."""

import tempfile
import unittest
from pathlib import Path

from skillock.cache import cache_prefix, slots_from_skills
from skillock.cli import main
from skillock.engine import _relative, load_skill


def _write(root, name, body):
    directory = root / name
    directory.mkdir(exist_ok=True)
    (directory / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: Use {name} for a distinct job in the set.\n---\n\n{body}\n",
        encoding="utf-8",
    )


class CacheLayoutTest(unittest.TestCase):
    def test_middle_edit_moves_the_dirty_skill_to_the_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("aaa", "bbb", "ccc"):
                _write(root, name, "stable")
            skills = [load_skill(root / name / "SKILL.md") for name in ("aaa", "bbb", "ccc")]
            slots = slots_from_skills(skills, lambda skill: _relative(root, skill.path))
            lock = [
                {"name": slot.name, "path": slot.path, "sha256": slot.sha256} for slot in slots
            ]
            _write(root, "bbb", "edited body")
            edited = [load_skill(root / name / "SKILL.md") for name in ("aaa", "bbb", "ccc")]
            status = cache_prefix(
                slots_from_skills(edited, lambda skill: _relative(root, skill.path)),
                lock,
            )
            self.assertEqual([slot.name for slot in status.ordered], ["aaa", "ccc", "bbb"])
            self.assertIsNotNone(status.finding)
            self.assertEqual(status.finding.code, "cache-order")
            self.assertLess(status.hit_tokens, status.total_tokens)
            self.assertGreater(status.stable_tokens, status.hit_tokens)

    def test_layout_lock_clears_the_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("aaa", "bbb", "ccc"):
                _write(root, name, "stable")
            code = main(["lock", str(root), "--lockfile", str(root / "SKILLOCK.toml")])
            self.assertEqual(code, 0)
            _write(root, "bbb", "edited body")
            code = main(["check", str(root), "--strict", "--lockfile", str(root / "SKILLOCK.toml")])
            self.assertEqual(code, 1)
            code = main(["layout", str(root), "--lock", "--lockfile", str(root / "SKILLOCK.toml")])
            self.assertEqual(code, 0)
            text = (root / "SKILLOCK.toml").read_text(encoding="utf-8")
            self.assertLess(text.index('name = "aaa"'), text.index('name = "ccc"'))
            self.assertLess(text.index('name = "ccc"'), text.index('name = "bbb"'))
            code = main(["check", str(root), "--strict", "--lockfile", str(root / "SKILLOCK.toml")])
            self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()

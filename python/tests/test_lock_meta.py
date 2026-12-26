"""The lockfile records the settings a set was accepted under."""

import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from skillock.cli import main
from skillock.engine import read_lock, read_lock_meta


def _write(root, name, body="body", compatibility=None):
    directory = root / name
    directory.mkdir(parents=True, exist_ok=True)
    lines = ["---", f"name: {name}", f"description: Use {name} for its own distinct job."]
    if compatibility:
        lines.append(f"compatibility: {compatibility}")
    lines += ["---", "", body, ""]
    (directory / "SKILL.md").write_text("\n".join(lines), encoding="utf-8")


def _run(argv):
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = main(argv)
    return code, buf.getvalue()


class LockContextTest(unittest.TestCase):
    def test_lock_v2_records_settings_and_check_reuses_them(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, "aaa")
            lockfile = root / "SKILLOCK.toml"
            code, _ = _run(
                [
                    "lock", str(root), "--lockfile", str(lockfile),
                    "--harness", "opencode=2.0.1", "--budget", "120", "--body-budget", "900",
                ]
            )
            self.assertEqual(code, 0)
            text = lockfile.read_text(encoding="utf-8")
            self.assertIn("version = 2", text)
            self.assertIn('tokenizer = "budget"', text)
            self.assertIn("startup_budget = 120", text)
            self.assertIn("body_budget = 900", text)
            self.assertIn("[harness]", text)
            self.assertIn('opencode = "2.0.1"', text)
            meta = read_lock_meta(lockfile)
            self.assertEqual(str(meta["harness"]["opencode"]), "2.0.1")
            self.assertEqual(meta["startup_budget"], 120)
            self.assertEqual(meta["body_budget"], 900)
            self.assertEqual(len(read_lock(lockfile)), 1)

            _write(root, "bbb", compatibility="opencode <2")
            code, out = _run(["check", str(root), "--lockfile", str(lockfile)])
            self.assertEqual(code, 1)
            self.assertIn("pin-drift", out)
            self.assertIn("opencode 2.0.1", out)

            code, out = _run(
                ["check", str(root), "--lockfile", str(lockfile), "--harness", "opencode=1.9"]
            )
            self.assertNotIn("installed opencode 2.0.1 is outside bbb", out)
            self.assertEqual(code, 0)

            code, out = _run(["check", str(root), "--lockfile", str(lockfile), "--no-lock"])
            self.assertEqual(code, 0)
            self.assertNotIn("pin-drift", out)
            self.assertNotIn("lock-new", out)

    def test_budget_from_lock_is_used_unless_overridden(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, "aaa", body="word " * 300)
            lockfile = root / "SKILLOCK.toml"
            code, _ = _run(["lock", str(root), "--lockfile", str(lockfile), "--body-budget", "100"])
            self.assertEqual(code, 0)

            code, out = _run(["check", str(root), "--lockfile", str(lockfile)])
            self.assertEqual(code, 0)
            self.assertIn("body-budget", out)

            code, out = _run(
                ["check", str(root), "--lockfile", str(lockfile), "--body-budget", "5000"]
            )
            self.assertEqual(code, 0)
            self.assertNotIn("body-budget", out)

    def test_optimize_lock_writes_resolved_harness_and_is_reused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, "aaa", compatibility="opencode >=2,<3")
            _write(root, "bbb")
            lockfile = root / "SKILLOCK.toml"
            code, out = _run(["optimize", str(root), "--lock", "--lockfile", str(lockfile)])
            self.assertEqual(code, 0)
            text = lockfile.read_text(encoding="utf-8")
            self.assertIn("[harness]", text)
            self.assertIn('opencode = "2"', text)
            meta = read_lock_meta(lockfile)
            self.assertEqual(str(meta["harness"]["opencode"]), "2")
            self.assertEqual(len(read_lock(lockfile)), 2)

            code, out = _run(["check", str(root), "--lockfile", str(lockfile)])
            self.assertEqual(code, 0)
            self.assertNotIn("pin-drift", out)

            _write(root, "ccc", compatibility="opencode <2")
            code, out = _run(["optimize", str(root), "--lockfile", str(lockfile)])
            self.assertEqual(code, 0)
            self.assertIn("pin-drift", out)
            self.assertIn("ccc", out)

    def test_layout_lock_preserves_locked_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write(root, "aaa")
            lockfile = root / "SKILLOCK.toml"
            code, _ = _run(
                [
                    "lock", str(root), "--lockfile", str(lockfile),
                    "--harness", "opencode=2.0.1", "--body-budget", "900",
                ]
            )
            self.assertEqual(code, 0)
            code, _ = _run(["layout", str(root), "--lock", "--lockfile", str(lockfile)])
            self.assertEqual(code, 0)
            meta = read_lock_meta(lockfile)
            self.assertEqual(str(meta["harness"]["opencode"]), "2.0.1")
            self.assertEqual(meta["body_budget"], 900)
            self.assertEqual(meta["tokenizer"], "budget")

    def test_read_lock_ignores_keys_outside_skills_sections(self):
        with tempfile.TemporaryDirectory() as tmp:
            lockfile = Path(tmp) / "SKILLOCK.toml"
            lockfile.write_text(
                "version = 2\n\n[harness]\nname = \"1\"\n\n[[skills]]\n"
                'name = "aaa"\npath = "aaa/SKILL.md"\nsha256 = "x"\n',
                encoding="utf-8",
            )
            entries = read_lock(lockfile)
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["name"], "aaa")


if __name__ == "__main__":
    unittest.main()

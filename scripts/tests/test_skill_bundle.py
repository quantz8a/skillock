import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import build_dsh_pack  # noqa: E402
import sync_skill_cli  # noqa: E402


class SkillBundleTests(unittest.TestCase):
    def test_bundled_cli_matches_python_package(self):
        source = ROOT / "python" / "skillock"
        bundled = ROOT / "skills" / "skillock" / "vendor" / "skillock"
        self.assertEqual(sync_skill_cli.main(["--check"]), 0)
        self.assertEqual(
            sorted(p.name for p in source.glob("*.py")),
            sorted(p.name for p in bundled.glob("*.py")),
        )
        for path in sorted(source.glob("*.py")):
            self.assertEqual(path.read_bytes(), (bundled / path.name).read_bytes(), path.name)

    def test_bundled_cli_reports_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "python" / "skillock"
            bundled = root / "skills" / "skillock" / "vendor" / "skillock"
            source.mkdir(parents=True)
            bundled.mkdir(parents=True)
            (source / "cli.py").write_bytes(b"new")
            (bundled / "cli.py").write_bytes(b"old")
            original_source, original_bundled = sync_skill_cli.SOURCE, sync_skill_cli.BUNDLED
            try:
                sync_skill_cli.SOURCE = source
                sync_skill_cli.BUNDLED = bundled
                self.assertEqual(sync_skill_cli.main(["--check"]), 1)
                self.assertEqual(sync_skill_cli.main([]), 0)
                self.assertEqual(sync_skill_cli.main(["--check"]), 0)
            finally:
                sync_skill_cli.SOURCE, sync_skill_cli.BUNDLED = original_source, original_bundled

    def test_runner_works_after_skill_only_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill = root / "skillock"
            shutil.copytree(ROOT / "skills" / "skillock", skill)
            target = root / "skills"
            (target / "alpha").mkdir(parents=True)
            (target / "alpha" / "SKILL.md").write_text(
                "---\nname: alpha\ndescription: Use when checking the bundled runner.\n---\nDo the thing.\n",
                encoding="utf-8",
            )
            env = dict(os.environ)
            env.pop("PYTHONPATH", None)
            result = subprocess.run(
                [sys.executable, str(skill / "scripts" / "run.py"), "check", str(target)],
                capture_output=True,
                text=True,
                env=env,
            )
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            self.assertIn("1 skills", result.stdout)
            self.assertIn("0 errors", result.stdout)
            self.assertFalse((skill / "vendor" / "skillock" / "__pycache__").exists())

    def test_pack_zip_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "pack.zip"
            self.assertEqual(build_dsh_pack.main(["--out", str(out)]), 0)
            with zipfile.ZipFile(out) as archive:
                names = set(archive.namelist())
                manifest = json.loads(archive.read("manifest.json"))
            self.assertIn("manifest.json", names)
            self.assertIn("skills/skillock/SKILL.md", names)
            self.assertIn("skills/skillock/scripts/run.py", names)
            self.assertIn("skills/skillock/vendor/skillock/cli.py", names)
            self.assertFalse(any("__pycache__" in name for name in names))
            self.assertEqual(manifest["id"], "skillock")
            self.assertEqual(manifest["skills"], ["skillock"])
            self.assertEqual(manifest["license"], "MIT")
            self.assertEqual(manifest["author"]["name"], "quantz8a")
            self.assertRegex(manifest["version"], r"^\d+\.\d+\.\d+$")


if __name__ == "__main__":
    unittest.main()

"""Auto-fix deterministic frontmatter problems DeepSeek Harness rejects."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from skillock.engine import Options, analyze, fix_document, load_skill


def _codes(raw):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "alpha.md"
        path.write_text(raw, encoding="utf-8")
        report = analyze([load_skill(path)], Options())
    return {item.code for item in report.findings}


class FixDocumentTests(unittest.TestCase):
    def test_fixes_bom_blank_line_and_quoted_value(self):
        raw = "\ufeff\n---\nname: alpha\ndescription: Use X: do Y\ntags: [a]\n---\n\nbody\n"
        fixed, changes = fix_document(raw)
        self.assertEqual(len(changes), 3, changes)
        self.assertTrue(fixed.startswith("---\nname: alpha\n"), fixed)
        self.assertIn("description: 'Use X: do Y'", fixed)
        self.assertNotIn("dsh-ignored", _codes(fixed))
        self.assertNotIn("spec-description", _codes(fixed))

    def test_quotes_fixable_plain_values(self):
        cases = [
            ("@foo", "@foo"),
            ("#foo", "#foo"),
            ("foo:", "foo:"),
            ("- foo", "- foo"),
            ("? foo", "? foo"),
            (":", ":"),
            ("a: b: c", "a: b: c"),
            ("it's: fine", "it's: fine"),
        ]
        for value, expected in cases:
            with self.subTest(value=value):
                raw = f"---\nname: alpha\ndescription: {value}\n---\n\nbody\n"
                fixed, changes = fix_document(raw)
                self.assertEqual(len(changes), 1, changes)
                doc_raw = fixed.splitlines()[2]
                self.assertTrue(doc_raw.startswith("description: '"), doc_raw)
                with tempfile.TemporaryDirectory() as tmp:
                    path = Path(tmp) / "alpha.md"
                    path.write_text(fixed, encoding="utf-8")
                    skill = load_skill(path)
                self.assertEqual(skill.description, expected)
                self.assertNotIn("dsh-ignored", _codes(fixed))

    def test_renames_legacy_invocation_fields(self):
        cases = [
            ("modelInvocable: true", "disable-model-invocation: false"),
            ("modelInvocable: false", "disable-model-invocation: true"),
            ("modelInvocable: \"true\"", "disable-model-invocation: false"),
            ("disableModelInvocation: true", "disable-model-invocation: true"),
            ("userInvocable: false", "user-invocable: false"),
        ]
        for field, expected in cases:
            with self.subTest(field=field):
                raw = f"---\nname: alpha\ndescription: d\n{field}\n---\n\nbody\n"
                fixed, changes = fix_document(raw)
                self.assertEqual(len(changes), 1, changes)
                self.assertIn(expected, fixed)
                self.assertNotIn(field.split(":")[0], fixed)
                self.assertNotIn("dsh-ignored", _codes(fixed))

    def test_legacy_field_is_kept_when_the_current_field_exists(self):
        raw = "---\nname: alpha\ndescription: d\nmodelInvocable: true\ndisable-model-invocation: true\n---\n\nbody\n"
        fixed, changes = fix_document(raw)
        self.assertEqual(changes, [])
        self.assertEqual(fixed, raw)

    def test_crlf_line_endings_are_preserved(self):
        raw = "---\r\nname: alpha\r\ndescription: Use X: do Y\r\n---\r\n\r\nbody\r\n"
        fixed, changes = fix_document(raw)
        self.assertEqual(len(changes), 1, changes)
        self.assertNotIn("\n", fixed.replace("\r\n", ""))
        self.assertIn("description: 'Use X: do Y'\r\n", fixed)

    def test_unfixable_yaml_is_left_alone(self):
        cases = [
            "---\nname: alpha\ndescription: \"abc\n---\n\nbody\n",
            "---\nname: alpha\ndescription: d\ntags: [a, b\n---\n\nbody\n",
            "---\nname: alpha\ndescription: |x\n  line\n---\n\nbody\n",
            "---\nname: alpha\ndescription: d\n\tsomething: x\n---\n\nbody\n",
            "---\nname: alpha\ndescription: d\n  extra: value\n---\n\nbody\n",
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                self.assertEqual(fix_document(raw), (raw, []))

    def test_valid_files_are_untouched(self):
        cases = [
            "---\nname: alpha\ndescription: \"Use X: do Y\"\n---\n\nbody\n",
            "---\r\nname: alpha\r\ndescription: d\r\n---\r\n\r\nbody\r\n",
            "no frontmatter at all\n",
            "\ufeffno frontmatter at all\n",
            "---\nname: alpha\ndescription: d\n",
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                self.assertEqual(fix_document(raw), (raw, []))


class FixCliTests(unittest.TestCase):
    def _write(self, root, name="alpha"):
        directory = Path(root) / name
        directory.mkdir(parents=True)
        path = directory / "SKILL.md"
        path.write_bytes(
            ("\ufeff\n---\nname: alpha\ndescription: Measured: it helps\n"
             "modelInvocable: true\n---\n\nbody\n").encode("utf-8")
        )
        return path

    def _run(self, *args, cwd=None):
        env = {"PYTHONPATH": str(Path(__file__).resolve().parents[1])}
        return subprocess.run(
            [sys.executable, "-m", "skillock", *args],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
        )

    def test_dry_run_reports_and_leaves_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(tmp)
            before = path.read_bytes()
            result = self._run("fix", str(Path(tmp) / "alpha"))
            self.assertEqual(result.returncode, 1, result)
            self.assertEqual(path.read_bytes(), before)
            self.assertIn("rerun with --write to apply", result.stdout)
            self.assertIn("renamed legacy field", result.stdout)

    def test_write_applies_fixes_and_check_becomes_clean(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(tmp)
            result = self._run("fix", "--write", str(Path(tmp) / "alpha"))
            self.assertEqual(result.returncode, 0, result)
            fixed = path.read_bytes().decode("utf-8")
            self.assertFalse(fixed.startswith("\ufeff"))
            self.assertIn("description: 'Measured: it helps'", fixed)
            self.assertIn("disable-model-invocation: false", fixed)
            check = self._run("check", "--json", str(Path(tmp) / "alpha"))
            payload = json.loads(check.stdout)
            self.assertEqual(payload["findings"], [])

    def test_json_lists_planned_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._write(tmp)
            result = self._run("fix", "--json", str(Path(tmp) / "alpha"))
            self.assertEqual(result.returncode, 1, result)
            payload = json.loads(result.stdout)
            self.assertFalse(payload["written"])
            self.assertEqual(payload["skills"], 1)
            self.assertEqual(len(payload["files"]), 1)
            self.assertGreaterEqual(len(payload["files"][0]["changes"]), 3)

    def test_a_clean_tree_reports_nothing_to_fix(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "alpha"
            directory.mkdir()
            (directory / "SKILL.md").write_text(
                "---\nname: alpha\ndescription: d\n---\n\nbody\n", encoding="utf-8"
            )
            result = self._run("fix", str(directory))
            self.assertEqual(result.returncode, 0, result)
            self.assertIn("nothing to fix", result.stdout)


if __name__ == "__main__":
    unittest.main()

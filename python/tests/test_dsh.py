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
    agents_user_root,
    analyze,
    canonical_product,
    discover,
    dsh_exec_host_findings,
    dsh_user_root,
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


class ProjectRootTests(unittest.TestCase):
    def test_roots_reach_the_git_root_from_a_subdirectory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".git").mkdir()
            write(root / ".dsh" / "skills" / "alpha.md", "alpha")
            roots = local_roots(root / "sub")
        self.assertIn(root / ".dsh" / "skills", roots)

    def test_a_root_is_listed_once_when_cwd_is_the_git_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".git").mkdir()
            write(root / ".dsh" / "skills" / "alpha.md", "alpha")
            roots = local_roots(root)
        self.assertEqual(roots.count(root / ".dsh" / "skills"), 1)


class AgentsHomeTests(unittest.TestCase):
    def test_user_roots_follow_dsh_agents_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            agents_home = Path(tmp) / "agents-home"
            (agents_home / "skills" / "alpha").mkdir(parents=True)
            env = dict(os.environ, DSH_AGENTS_HOME=str(agents_home), HOME=tmp, USERPROFILE=tmp)
            env.pop("DSH_HOME", None)
            with mock.patch.dict(os.environ, env, clear=True):
                roots = user_roots()
        self.assertIn(agents_home / "skills", roots)

    def test_agents_home_equal_to_the_default_is_listed_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".agents" / "skills").mkdir(parents=True)
            env = dict(os.environ, DSH_AGENTS_HOME=str(home / ".agents"), HOME=tmp, USERPROFILE=tmp)
            env.pop("DSH_HOME", None)
            with mock.patch.dict(os.environ, env, clear=True):
                roots = user_roots()
        self.assertEqual(len(roots), 1)


class HomeOverrideTests(unittest.TestCase):
    """DeepSeek Harness treats a blank override as unset and expands a leading `~`."""

    def test_a_blank_override_falls_back_to_the_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".dsh" / "skills").mkdir(parents=True)
            (home / ".agents" / "skills").mkdir(parents=True)
            for blank in ("", "   "):
                env = dict(os.environ, HOME=tmp, USERPROFILE=tmp, DSH_HOME=blank, DSH_AGENTS_HOME=blank)
                with mock.patch.dict(os.environ, env, clear=True):
                    roots = user_roots()
                self.assertIn(home / ".dsh" / "skills", roots, blank)
                self.assertIn(home / ".agents" / "skills", roots, blank)
                self.assertTrue(all(path.is_absolute() for path in roots), blank)

    def test_a_tilde_override_expands_against_the_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, HOME=tmp, USERPROFILE=tmp, DSH_HOME="~/custom", DSH_AGENTS_HOME="~\\agents")
            with mock.patch.dict(os.environ, env, clear=True):
                dsh = dsh_user_root()
                agents = agents_user_root()
        self.assertEqual(dsh, Path(tmp) / "custom" / "skills")
        self.assertEqual(agents, Path(tmp) / "agents" / "skills")

    def test_a_relative_override_resolves_against_the_working_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, HOME=tmp, USERPROFILE=tmp, DSH_HOME="relhome")
            env.pop("DSH_AGENTS_HOME", None)
            with mock.patch.dict(os.environ, env, clear=True), mock.patch(
                "os.getcwd", return_value=tmp
            ):
                dsh = dsh_user_root()
        self.assertEqual(dsh, Path(tmp) / "relhome" / "skills")


class SystemDirTests(unittest.TestCase):
    def test_the_user_dsh_root_skips_its_system_child(self):
        with tempfile.TemporaryDirectory() as tmp:
            skills = Path(tmp) / "dsh-home" / "skills"
            write(skills / "alpha.md", "alpha")
            write(skills / ".system" / "sys" / "SKILL.md", "sys")
            env = dict(os.environ, DSH_HOME=str(skills.parent), HOME=tmp, USERPROFILE=tmp)
            with mock.patch.dict(os.environ, env, clear=True):
                found = discover([skills])
        self.assertEqual([path.name for path in found], ["alpha.md"])

    def test_a_project_root_keeps_its_system_child(self):
        with tempfile.TemporaryDirectory() as tmp:
            skills = Path(tmp) / "proj" / ".dsh" / "skills"
            write(skills / ".system" / "sys" / "SKILL.md", "sys")
            env = dict(os.environ, HOME=tmp, USERPROFILE=tmp)
            env.pop("DSH_HOME", None)
            with mock.patch.dict(os.environ, env, clear=True):
                found = discover([skills])
        self.assertEqual([path.name for path in found], ["SKILL.md"])


class InvocationFieldTests(unittest.TestCase):
    def _codes(self, frontmatter):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "alpha.md"
            path.write_text(frontmatter, encoding="utf-8")
            report = analyze([load_skill(path)], Options())
        return {item.code for item in report.findings}

    def test_a_legacy_field_makes_dsh_ignore_the_skill(self):
        for field in ("modelInvocable: true", "disableModelInvocation: false", "userInvocable: true"):
            codes = self._codes("---\nname: alpha\ndescription: d\n" + field + "\n---\n\nbody\n")
            self.assertIn("dsh-ignored", codes, field)

    def test_a_non_boolean_value_makes_dsh_ignore_the_skill(self):
        codes = self._codes("---\nname: alpha\ndescription: d\nuser-invocable: maybe\n---\n\nbody\n")
        self.assertIn("dsh-ignored", codes)

    def test_boolean_values_are_accepted(self):
        for value in ("true", "false", "1", "0", "yes", "no", "on", "off", '"true"'):
            codes = self._codes("---\nname: alpha\ndescription: d\ndisable-model-invocation: " + value + "\n---\n\nbody\n")
            self.assertNotIn("dsh-ignored", codes, value)


class YamlFrontmatterTests(unittest.TestCase):
    def _findings(self, frontmatter):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "alpha.md"
            path.write_text(frontmatter, encoding="utf-8")
            report = analyze([load_skill(path)], Options())
        return report.findings

    def _codes(self, frontmatter):
        return {item.code for item in self._findings(frontmatter)}

    def _dsh_messages(self, frontmatter):
        return [item.message for item in self._findings(frontmatter) if item.code == "dsh-ignored"]

    def test_yaml_errors_make_dsh_ignore_the_skill(self):
        fields = [
            ("Measured", "description: Measured: it does not help"),
            ("colon space", "description: Use X: do Y"),
            ("colon tab", "description: Use X:\tdo Y"),
            ("trailing colon", "description: foo:"),
            ("unclosed double quote", 'description: "abc'),
            ("unclosed single quote", "description: 'abc"),
            ("mismatched quotes", "description: \"abc'"),
            ("escaped quote never closes", 'description: "abc\\"'),
            ("text after closing quote", 'description: "abc" def'),
            ("text after closing bracket", "description: d\ntags: [a] x"),
            ("unclosed flow sequence", "description: d\ntags: [a, b"),
            ("unclosed flow mapping", "description: d\nmetadata: {author: me"),
            ("nested flow never closes", "description: d\ntags: [a, [b]"),
            ("at sign", "description: @foo"),
            ("backtick", "description: `foo"),
            ("percent", "description: %foo"),
            ("comma", "description: ,foo"),
            ("star", "description: *foo"),
            ("closing bracket", "description: ]foo"),
            ("closing brace", "description: }foo"),
            ("dash space", "description: - foo"),
            ("question space", "description: ? foo"),
            ("dash alone", "description: -"),
            ("question alone", "description: ?"),
            ("colon alone", "description: :"),
            ("hash only", "description: #foo"),
            ("tab indent", "description: d\n\tsomething: x"),
            ("tab indent in block", "description: |\n\tline"),
            ("block header extra", "description: |x\n  line"),
            ("block header dash extra", "description: |-x\n  line"),
            ("continuation colon space", "description: d\n  extra: value"),
            ("continuation trailing colon", "description: Use X:\n  cont"),
            ("colons chained", "description: a: b: c"),
        ]
        for label, field in fields:
            with self.subTest(label):
                doc = "---\nname: alpha\n" + field + "\n---\n\nbody\n"
                self.assertIn("dsh-ignored", self._codes(doc), field)

    def test_yaml_that_parses_is_accepted(self):
        fields = [
            ("quoted colon double", 'description: "Use X: do Y"'),
            ("quoted colon single", "description: 'Use X: do Y'"),
            ("url", "description: see https://example.com/a"),
            ("colon without space", "description: a:b"),
            ("space colon no space", "description: Use X :Y"),
            ("colon without space prefix", "description: :foo"),
            ("dash without space", "description: -foo"),
            ("question without space", "description: ?foo"),
            ("double dash flag", "description: --flag"),
            ("slash path", "description: /usr/bin"),
            ("hash mid word", "description: a#b"),
            ("hash after word", "description: hello # world"),
            ("tab mid value", "description: a\tb"),
            ("folded block", "description: >-\n  line one\n  line two"),
            ("literal block", "description: |\n  line one\n  line two"),
            ("indent digit block", "description: |2\n    indented"),
            ("fold digit block", "description: >2\n  text"),
            ("plus digit block", "description: |+2\n  text"),
            ("block header comment", "description: | # note\n  text"),
            ("plain continuation", "description: Use when X\n  and Y"),
            ("continuation dash", "description: Use X\n  - item"),
            ("continuation at", "description: Use X\n  @item"),
            ("continuation colon nospace", "description: Use X\n  a:b"),
            ("flow sequence", "description: d\ntags: [a, b, c]"),
            ("flow mapping", "description: d\nmetadata: {author: me, version: '1.0'}"),
            ("flow map scalar", "description: d\nmetadata: {a: 1}"),
            ("nested flow", "description: d\ntags: [a, [b, c]]"),
            ("multiline flow", "description: d\ntags: [a,\n  b]"),
            ("anchor", "description: &a d"),
            ("tag", "description: !str d"),
            ("single escaped quote", "description: 'it''s fine'"),
            ("escaped double quote", 'description: "say \\"hi\\""'),
            ("quoted hash", 'description: "a # b"'),
            ("quoted trailing colon", 'description: "foo:"'),
            ("quoted then comment", 'description: "abc" # comment'),
            ("quoted comment with question", 'description: "abc" # ok?'),
            ("quoted flag", 'description: "starts with dash: - x ok"'),
            ("multiline double quote", 'description: "line one\n  line two"'),
            ("multiline single quote", "description: 'line one\n  line two'"),
            ("empty map value", "description: d\nmetadata:"),
            ("nested metadata", "description: d\nmetadata:\n  author: me\n  version: '1.0'"),
            ("question mid", "description: what? yes"),
            ("dash mid", "description: a-b"),
        ]
        for label, field in fields:
            with self.subTest(label):
                doc = "---\nname: alpha\n" + field + "\n---\n\nbody\n"
                self.assertNotIn("dsh-ignored", self._codes(doc), field)

    def test_a_header_offset_makes_dsh_ignore_the_skill(self):
        for label, prefix in (("byte-order mark", "\ufeff"), ("blank line", "\n")):
            with self.subTest(label):
                doc = prefix + "---\nname: alpha\ndescription: d\n---\n\nbody\n"
                self.assertIn("dsh-ignored", self._codes(doc))

    def test_a_crlf_file_and_a_dashed_body_are_fine(self):
        crlf = "---\r\nname: alpha\r\ndescription: d\r\n---\r\n\r\nbody\r\n"
        dashed = "---\nname: alpha\ndescription: d\n---\n\n--- a body rule ---\n"
        for doc in (crlf, dashed):
            self.assertNotIn("dsh-ignored", self._codes(doc), doc)

    def test_each_construct_names_the_yaml_problem(self):
        cases = [
            ("description: d\n\tsomething: x", "indentation uses a tab"),
            ("description: |x\n  line", "block scalar header `|x` has extra characters"),
            ("description: #foo", "starts a YAML comment"),
            ("description: @foo", "cannot start with `@`"),
            ("description: Use X: do Y", "nested mapping"),
            ('description: "abc', "never closes"),
            ('description: "abc" def', "after the closing quote"),
            ("description: d\ntags: [a] x", "after the closing bracket"),
            ("description: d\ntags: [a, b", "flow collection never closes"),
        ]
        for field, expected in cases:
            with self.subTest(value=expected):
                doc = "---\nname: alpha\n" + field + "\n---\n\nbody\n"
                self.assertTrue(
                    any(expected in message for message in self._dsh_messages(doc)),
                    self._dsh_messages(doc),
                )
        for label, prefix, expected in (
            ("byte-order mark", "\ufeff", "byte-order mark"),
            ("blank line", "\n", "blank line before"),
        ):
            with self.subTest(offset=label):
                doc = prefix + "---\nname: alpha\ndescription: d\n---\n\nbody\n"
                self.assertTrue(
                    any(expected in message for message in self._dsh_messages(doc)),
                    self._dsh_messages(doc),
                )


class ExecHostLimitTests(unittest.TestCase):
    def _skill(self, tmp, size):
        skills = Path(tmp) / "proj" / ".dsh" / "skills"
        skills.mkdir(parents=True, exist_ok=True)
        path = skills / "huge.md"
        path.write_text("---\nname: huge\ndescription: d\n---\n\n" + "x" * size + "\n", encoding="utf-8")
        return skills, load_skill(path)

    def test_a_large_dsh_root_warns(self):
        with tempfile.TemporaryDirectory() as tmp:
            skills, skill = self._skill(tmp, 40000)
            findings = dsh_exec_host_findings([skills], [skill])
        self.assertEqual([item.code for item in findings], ["dsh-exec-host-limit"])
        self.assertIn("the whole root is dropped", findings[0].message)

    def test_a_small_dsh_root_is_quiet(self):
        with tempfile.TemporaryDirectory() as tmp:
            skills, skill = self._skill(tmp, 100)
            findings = dsh_exec_host_findings([skills], [skill])
        self.assertEqual(findings, [])

    def test_a_plain_root_warns_only_when_pinned_to_dsh(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "skills"
            root.mkdir(parents=True)
            path = root / "huge.md"
            path.write_text("---\nname: huge\ndescription: d\n---\n\n" + "x" * 40000 + "\n", encoding="utf-8")
            skill = load_skill(path)
            quiet = dsh_exec_host_findings([root], [skill])
            loud = dsh_exec_host_findings([root], [skill], {"dsh": Version.parse("0.2")})
        self.assertEqual(quiet, [])
        self.assertEqual([item.code for item in loud], ["dsh-exec-host-limit"])

    def test_the_user_agents_root_warns(self):
        with tempfile.TemporaryDirectory() as tmp:
            skills = Path(tmp) / "agents-home" / "skills"
            skills.mkdir(parents=True)
            path = skills / "huge.md"
            path.write_text("---\nname: huge\ndescription: d\n---\n\n" + "x" * 40000 + "\n", encoding="utf-8")
            env = dict(os.environ, DSH_AGENTS_HOME=str(skills.parent), HOME=tmp, USERPROFILE=tmp)
            env.pop("DSH_HOME", None)
            with mock.patch.dict(os.environ, env, clear=True):
                findings = dsh_exec_host_findings([skills], [load_skill(path)])
        self.assertEqual([item.code for item in findings], ["dsh-exec-host-limit"])

    def test_the_cli_reports_the_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            skills = project / ".dsh" / "skills"
            skills.mkdir(parents=True)
            (skills / "huge.md").write_text(
                "---\nname: huge\ndescription: d\n---\n\n" + "x" * 40000 + "\n", encoding="utf-8"
            )
            env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
            result = subprocess.run(
                [sys.executable, "-m", "skillock", "check", "--json"],
                cwd=project,
                env=env,
                capture_output=True,
                text=True,
            )
        payload = json.loads(result.stdout)
        self.assertIn("dsh-exec-host-limit", {item["code"] for item in payload["findings"]})


if __name__ == "__main__":
    unittest.main()

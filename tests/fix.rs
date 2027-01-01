use std::fs;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};

use skillock::{analyze, fix_document, load_skill, Options};

fn temp_root(tag: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!("skillock-fix-{}-{tag}", std::process::id()));
    let _ = fs::remove_dir_all(&dir);
    fs::create_dir_all(&dir).expect("temp dir");
    dir
}

fn codes(path: &Path) -> Vec<String> {
    let report = analyze(&[load_skill(path)], &Options::default());
    report
        .findings
        .into_iter()
        .map(|finding| finding.code.to_string())
        .collect()
}

fn write_skill(root: &Path, name: &str, raw: &str) -> PathBuf {
    let path = root.join(format!("{name}.md"));
    fs::write(&path, raw).expect("write skill");
    path
}

#[test]
fn fixes_bom_blank_line_and_quoted_value() {
    let root = temp_root("bom");
    let raw = "\u{feff}\n---\nname: alpha\ndescription: Use X: do Y\ntags: [a]\n---\n\nbody\n";
    let (fixed, changes) = fix_document(raw);
    assert_eq!(changes.len(), 3, "{changes:?}");
    assert!(fixed.starts_with("---\nname: alpha\n"), "{fixed}");
    assert!(fixed.contains("description: 'Use X: do Y'"), "{fixed}");
    let path = write_skill(&root, "alpha", &fixed);
    let found = codes(&path);
    assert!(!found.iter().any(|code| code == "dsh-ignored"), "{found:?}");
    assert!(
        !found.iter().any(|code| code == "spec-description"),
        "{found:?}"
    );
    let _ = fs::remove_dir_all(&root);
}

#[test]
fn quotes_fixable_plain_values() {
    let root = temp_root("quotes");
    let cases = [
        ("@foo", "@foo"),
        ("#foo", "#foo"),
        ("foo:", "foo:"),
        ("- foo", "- foo"),
        ("? foo", "? foo"),
        (":", ":"),
        ("a: b: c", "a: b: c"),
        ("it's: fine", "it's: fine"),
    ];
    for (value, expected) in cases {
        let raw = format!("---\nname: alpha\ndescription: {value}\n---\n\nbody\n");
        let (fixed, changes) = fix_document(&raw);
        assert_eq!(changes.len(), 1, "{value}: {changes:?}");
        let doc_line = fixed.lines().nth(2).expect("description line");
        assert!(
            doc_line.starts_with("description: '"),
            "{value}: {doc_line}"
        );
        let path = write_skill(&root, "alpha", &fixed);
        let skill = load_skill(&path);
        assert_eq!(skill.description, expected, "{value}");
        let found = codes(&path);
        assert!(
            !found.iter().any(|code| code == "dsh-ignored"),
            "{value}: {found:?}"
        );
    }
    let _ = fs::remove_dir_all(&root);
}

#[test]
fn renames_legacy_invocation_fields() {
    let root = temp_root("legacy");
    let cases = [
        ("modelInvocable: true", "disable-model-invocation: false"),
        ("modelInvocable: false", "disable-model-invocation: true"),
        (
            "modelInvocable: \"true\"",
            "disable-model-invocation: false",
        ),
        (
            "disableModelInvocation: true",
            "disable-model-invocation: true",
        ),
        ("userInvocable: false", "user-invocable: false"),
    ];
    for (field, expected) in cases {
        let raw = format!("---\nname: alpha\ndescription: d\n{field}\n---\n\nbody\n");
        let (fixed, changes) = fix_document(&raw);
        assert_eq!(changes.len(), 1, "{field}: {changes:?}");
        assert!(fixed.contains(expected), "{field}: {fixed}");
        let old = field.split(':').next().expect("key");
        assert!(!fixed.contains(old), "{field}: {fixed}");
        let path = write_skill(&root, "alpha", &fixed);
        let found = codes(&path);
        assert!(
            !found.iter().any(|code| code == "dsh-ignored"),
            "{field}: {found:?}"
        );
    }
    let _ = fs::remove_dir_all(&root);
}

#[test]
fn legacy_field_is_kept_when_current_field_exists() {
    let raw = "---\nname: alpha\ndescription: d\nmodelInvocable: true\ndisable-model-invocation: true\n---\n\nbody\n";
    let (fixed, changes) = fix_document(raw);
    assert!(changes.is_empty(), "{changes:?}");
    assert_eq!(fixed, raw);
}

#[test]
fn crlf_line_endings_are_preserved() {
    let raw = "---\r\nname: alpha\r\ndescription: Use X: do Y\r\n---\r\n\r\nbody\r\n";
    let (fixed, changes) = fix_document(raw);
    assert_eq!(changes.len(), 1, "{changes:?}");
    assert!(!fixed.replace("\r\n", "").contains('\n'), "{fixed:?}");
    assert!(
        fixed.contains("description: 'Use X: do Y'\r\n"),
        "{fixed:?}"
    );
}

#[test]
fn unfixable_yaml_is_left_alone() {
    let cases = [
        "---\nname: alpha\ndescription: \"abc\n---\n\nbody\n",
        "---\nname: alpha\ndescription: d\ntags: [a, b\n---\n\nbody\n",
        "---\nname: alpha\ndescription: |x\n  line\n---\n\nbody\n",
        "---\nname: alpha\ndescription: d\n\tsomething: x\n---\n\nbody\n",
        "---\nname: alpha\ndescription: d\n  extra: value\n---\n\nbody\n",
    ];
    for raw in cases {
        let (fixed, changes) = fix_document(raw);
        assert_eq!(fixed, raw, "{raw:?}");
        assert!(changes.is_empty(), "{raw:?}: {changes:?}");
    }
}

#[test]
fn valid_files_are_untouched() {
    let cases = [
        "---\nname: alpha\ndescription: \"Use X: do Y\"\n---\n\nbody\n",
        "---\r\nname: alpha\r\ndescription: d\r\n---\r\n\r\nbody\r\n",
        "no frontmatter at all\n",
        "\u{feff}no frontmatter at all\n",
        "---\nname: alpha\ndescription: d\n",
    ];
    for raw in cases {
        let (fixed, changes) = fix_document(raw);
        assert_eq!(fixed, raw, "{raw:?}");
        assert!(changes.is_empty(), "{raw:?}: {changes:?}");
    }
}

fn run_cli(cwd: &Path, args: &[&str]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_skillock"))
        .args(args)
        .current_dir(cwd)
        .output()
        .expect("run skillock")
}

fn bad_skill(root: &Path) -> PathBuf {
    let dir = root.join("alpha");
    fs::create_dir_all(&dir).expect("skill dir");
    let path = dir.join("SKILL.md");
    fs::write(
        &path,
        "\u{feff}\n---\nname: alpha\ndescription: Measured: it helps\nmodelInvocable: true\n---\n\nbody\n",
    )
    .expect("write skill");
    path
}

#[test]
fn cli_dry_run_reports_and_leaves_the_file() {
    let root = temp_root("cli-dry");
    let path = bad_skill(&root);
    let before = fs::read(&path).expect("read");
    let alpha = root.join("alpha");
    let output = run_cli(&root, &["fix", alpha.to_str().unwrap()]);
    assert_eq!(output.status.code(), Some(1), "{output:?}");
    assert_eq!(fs::read(&path).expect("read"), before);
    let stdout = String::from_utf8_lossy(&output.stdout);
    assert!(stdout.contains("rerun with --write to apply"), "{stdout}");
    assert!(stdout.contains("renamed legacy field"), "{stdout}");
    let _ = fs::remove_dir_all(&root);
}

#[test]
fn cli_write_applies_fixes_and_check_becomes_clean() {
    let root = temp_root("cli-write");
    let path = bad_skill(&root);
    let alpha = root.join("alpha");
    let output = run_cli(&root, &["fix", "--write", alpha.to_str().unwrap()]);
    assert_eq!(output.status.code(), Some(0), "{output:?}");
    let fixed = fs::read_to_string(&path).expect("fixed");
    assert!(!fixed.starts_with('\u{feff}'), "{fixed:?}");
    assert!(
        fixed.contains("description: 'Measured: it helps'"),
        "{fixed}"
    );
    assert!(fixed.contains("disable-model-invocation: false"), "{fixed}");
    let check = run_cli(&root, &["check", "--strict", alpha.to_str().unwrap()]);
    assert_eq!(check.status.code(), Some(0), "{check:?}");
    let check_stdout = String::from_utf8_lossy(&check.stdout);
    assert!(!check_stdout.contains("dsh-ignored"), "{check_stdout}");
    let _ = fs::remove_dir_all(&root);
}

#[test]
fn cli_json_reports_plan_and_written_flag() {
    let root = temp_root("cli-json");
    let _path = bad_skill(&root);
    let alpha = root.join("alpha");
    let output = run_cli(&root, &["fix", "--json", alpha.to_str().unwrap()]);
    assert_eq!(output.status.code(), Some(1), "{output:?}");
    let stdout = String::from_utf8_lossy(&output.stdout);
    assert!(stdout.contains(r#""written": false"#), "{stdout}");
    assert!(stdout.contains(r#""skills": 1"#), "{stdout}");
    assert!(stdout.contains(r#""files": ["#), "{stdout}");
    assert!(stdout.contains(r#""path":"#), "{stdout}");
    assert!(stdout.contains(r#""changes": ["#), "{stdout}");
    assert!(stdout.contains("renamed legacy field"), "{stdout}");
    let write = run_cli(
        &root,
        &["fix", "--write", "--json", alpha.to_str().unwrap()],
    );
    assert_eq!(write.status.code(), Some(0), "{write:?}");
    let write_stdout = String::from_utf8_lossy(&write.stdout);
    assert!(
        write_stdout.contains(r#""written": true"#),
        "{write_stdout}"
    );
    let _ = fs::remove_dir_all(&root);
}

#[test]
fn cli_clean_tree_reports_nothing_to_fix() {
    let root = temp_root("cli-clean");
    let dir = root.join("alpha");
    fs::create_dir_all(&dir).expect("dir");
    fs::write(
        dir.join("SKILL.md"),
        "---\nname: alpha\ndescription: d\n---\n\nbody\n",
    )
    .expect("write");
    let output = run_cli(&root, &["fix", dir.to_str().unwrap()]);
    assert_eq!(output.status.code(), Some(0), "{output:?}");
    let stdout = String::from_utf8_lossy(&output.stdout);
    assert!(stdout.contains("nothing to fix"), "{stdout}");
    let _ = fs::remove_dir_all(&root);
}

#[test]
fn cli_flat_dsh_skill_is_fixed_in_place() {
    let root = temp_root("cli-flat");
    let skills = root.join(".dsh/skills");
    fs::create_dir_all(&skills).expect("skills dir");
    let path = skills.join("alpha.md");
    fs::write(
        &path,
        "\u{feff}\n---\nname: alpha\ndescription: Measured: it helps\nuserInvocable: false\n---\n\nbody\n",
    )
    .expect("write");
    let output = run_cli(&root, &["fix", "--write", skills.to_str().unwrap()]);
    assert_eq!(output.status.code(), Some(0), "{output:?}");
    let fixed = fs::read_to_string(&path).expect("fixed");
    assert!(
        fixed.contains("description: 'Measured: it helps'"),
        "{fixed}"
    );
    assert!(fixed.contains("user-invocable: false"), "{fixed}");
    let check = run_cli(&root, &["check", "--strict", skills.to_str().unwrap()]);
    assert_eq!(check.status.code(), Some(0), "{check:?}");
    let _ = fs::remove_dir_all(&root);
}

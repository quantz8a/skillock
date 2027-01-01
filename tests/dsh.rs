use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

use skillock::{
    agents_user_root, analyze, canonical_product, discover, dsh_exec_host_findings, dsh_user_root,
    load_skill, local_roots, user_roots, Options, Version,
};

/// Tests that change DSH environment variables take this lock, so a concurrent
/// discovery cannot read a half-set environment.
static ENV_LOCK: Mutex<()> = Mutex::new(());

fn temp_root(tag: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!("skillock-dsh-{}-{tag}", std::process::id()));
    let _ = fs::remove_dir_all(&dir);
    fs::create_dir_all(&dir).expect("temp dir");
    dir
}

#[test]
fn deepseek_harness_aliases_canonicalize_to_dsh() {
    for name in [
        "dsh",
        "DSH",
        "deepseek",
        "DeepSeek",
        "deepseek-harness",
        "deepseek_harness",
        "DeepSeek Harness",
    ] {
        assert_eq!(canonical_product(name), "dsh", "{name}");
    }
}

#[test]
fn project_dsh_skills_root_is_scanned() {
    let root = temp_root("project");
    let dir = root.join(".dsh/skills/alpha");
    fs::create_dir_all(&dir).expect("skill dir");
    fs::write(dir.join("SKILL.md"), "---\nname: alpha\ndescription: d\n---\n\nbody\n").expect("write");
    let roots = local_roots(&root);
    assert!(roots.contains(&root.join(".dsh/skills")), "{roots:?}");
    let _ = fs::remove_dir_all(&root);
}

#[test]
fn user_roots_follow_dsh_home() {
    let _guard = ENV_LOCK.lock().unwrap_or_else(|err| err.into_inner());
    let root = temp_root("user");
    let dsh_home = root.join("dsh-home");
    fs::create_dir_all(dsh_home.join("skills/alpha")).expect("skill dir");
    let previous = std::env::var_os("DSH_HOME");
    std::env::set_var("DSH_HOME", &dsh_home);
    let roots = user_roots();
    match previous {
        Some(value) => std::env::set_var("DSH_HOME", value),
        None => std::env::remove_var("DSH_HOME"),
    }
    assert!(roots.contains(&dsh_home.join("skills")), "{roots:?}");
    let _ = fs::remove_dir_all(&root);
}

#[test]
fn installed_dsh_version_outside_a_pin_is_drift() {
    let root = temp_root("drift");
    let dir = root.join("alpha");
    fs::create_dir_all(&dir).expect("skill dir");
    let path = dir.join("SKILL.md");
    fs::write(
        &path,
        "---\nname: alpha\ndescription: d\ncompatibility: dsh >=0.2\n---\n\nbody\n",
    )
    .expect("write");
    let skills = vec![load_skill(&path)];
    let mut options = Options::default();
    // The CLI canonicalizes --harness keys, so an alias has to land on dsh.
    options.harness.insert(
        canonical_product("deepseek"),
        Version::parse("0.1.0").expect("version"),
    );
    let report = analyze(&skills, &options);
    assert!(
        report.findings.iter().any(|finding| finding.code == "pin-drift"),
        "{}",
        skillock::render(&report)
    );
    let _ = fs::remove_dir_all(&root);
}
#[test]
fn flat_skill_file_in_a_skills_root_is_discovered() {
    let root = temp_root("flat");
    let skills = root.join(".dsh/skills");
    fs::create_dir_all(&skills).expect("skills dir");
    let path = skills.join("alpha.md");
    fs::write(&path, "---\nname: alpha\ndescription: d\n---\n\nbody\n").expect("write");
    let found = discover(&[skills.clone()]);
    assert_eq!(found, vec![path.clone()]);
    let report = analyze(&[load_skill(&path)], &Options::default());
    assert!(
        !report.findings.iter().any(|finding| finding.code == "spec-dir"),
        "{}",
        skillock::render(&report)
    );
    let _ = fs::remove_dir_all(&root);
}

#[test]
fn flat_skill_name_must_match_the_file_name() {
    let root = temp_root("flat-name");
    let skills = root.join("skills");
    fs::create_dir_all(&skills).expect("skills dir");
    let path = skills.join("alpha.md");
    fs::write(&path, "---\nname: beta\ndescription: d\n---\n\nbody\n").expect("write");
    let report = analyze(&[load_skill(&path)], &Options::default());
    let finding = report
        .findings
        .iter()
        .find(|finding| finding.code == "spec-dir")
        .expect("spec-dir finding");
    assert!(finding.message.contains("file name"), "{}", finding.message);
    assert!(finding.message.contains("alpha"), "{}", finding.message);
    let _ = fs::remove_dir_all(&root);
}

#[test]
fn nested_and_stray_markdown_is_not_a_skill() {
    let root = temp_root("flat-skip");
    let skills = root.join("skills");
    fs::create_dir_all(skills.join("alpha")).expect("skill dir");
    let body = "---\nname: {}\ndescription: d\n---\n\nbody\n";
    fs::write(skills.join("alpha/SKILL.md"), body.replace("{}", "alpha")).expect("write");
    fs::write(skills.join("alpha/notes.md"), body.replace("{}", "notes")).expect("write");
    fs::write(skills.join("README.md"), body.replace("{}", "readme")).expect("write");
    fs::write(skills.join("Upper.md"), body.replace("{}", "upper")).expect("write");
    fs::write(root.join("top.md"), body.replace("{}", "top")).expect("write");
    let found = discover(&[skills.clone(), root.clone()]);
    assert_eq!(found, vec![skills.join("alpha/SKILL.md")]);
    let _ = fs::remove_dir_all(&root);
}

#[test]
fn directory_layout_still_checks_the_parent_directory() {
    let root = temp_root("flat-dir");
    let dir = root.join("skills/alpha");
    fs::create_dir_all(&dir).expect("skill dir");
    let path = dir.join("SKILL.md");
    fs::write(&path, "---\nname: beta\ndescription: d\n---\n\nbody\n").expect("write");
    let report = analyze(&[load_skill(&path)], &Options::default());
    let finding = report
        .findings
        .iter()
        .find(|finding| finding.code == "spec-dir")
        .expect("spec-dir finding");
    assert!(
        finding.message.contains("parent directory"),
        "{}",
        finding.message
    );
    let _ = fs::remove_dir_all(&root);
}
#[test]
fn local_roots_reach_the_git_root_from_a_subdirectory() {
    let root = temp_root("git-root");
    fs::create_dir_all(root.join(".git")).expect("git dir");
    let skills = root.join(".dsh/skills");
    fs::create_dir_all(&skills).expect("skills dir");
    fs::write(
        skills.join("alpha.md"),
        "---\nname: alpha\ndescription: d\n---\n\nbody\n",
    )
    .expect("write");
    let roots = local_roots(&root.join("sub"));
    assert!(roots.contains(&skills), "{roots:?}");
    let again = local_roots(&root);
    assert_eq!(
        again.iter().filter(|path| **path == skills).count(),
        1,
        "{again:?}"
    );
    let _ = fs::remove_dir_all(&root);
}

#[test]
fn user_roots_follow_dsh_agents_home() {
    let _guard = ENV_LOCK.lock().unwrap_or_else(|err| err.into_inner());
    let root = temp_root("agents-home");
    let agents_home = root.join("agents-home");
    fs::create_dir_all(agents_home.join("skills/alpha")).expect("skills dir");
    let previous = std::env::var_os("DSH_AGENTS_HOME");
    std::env::set_var("DSH_AGENTS_HOME", &agents_home);
    let roots = user_roots();
    match previous {
        Some(value) => std::env::set_var("DSH_AGENTS_HOME", value),
        None => std::env::remove_var("DSH_AGENTS_HOME"),
    }
    assert!(roots.contains(&agents_home.join("skills")), "{roots:?}");
    let _ = fs::remove_dir_all(&root);
}

#[test]
fn the_user_dsh_root_skips_its_system_child() {
    let _guard = ENV_LOCK.lock().unwrap_or_else(|err| err.into_inner());
    let root = temp_root("system");
    let dsh_home = root.join("dsh-home");
    let skills = dsh_home.join("skills");
    fs::create_dir_all(skills.join(".system/sys")).expect("system dir");
    fs::write(
        skills.join("alpha.md"),
        "---\nname: alpha\ndescription: d\n---\n\nbody\n",
    )
    .expect("write");
    fs::write(
        skills.join(".system/sys/SKILL.md"),
        "---\nname: sys\ndescription: d\n---\n\nbody\n",
    )
    .expect("write");
    let project = root.join("proj/.dsh/skills");
    fs::create_dir_all(project.join(".system/sys")).expect("project system dir");
    fs::write(
        project.join(".system/sys/SKILL.md"),
        "---\nname: sys\ndescription: d\n---\n\nbody\n",
    )
    .expect("write");
    let previous = std::env::var_os("DSH_HOME");
    std::env::set_var("DSH_HOME", &dsh_home);
    let user_found = discover(&[skills.clone()]);
    let project_found = discover(&[project.clone()]);
    match previous {
        Some(value) => std::env::set_var("DSH_HOME", value),
        None => std::env::remove_var("DSH_HOME"),
    }
    assert_eq!(user_found, vec![skills.join("alpha.md")]);
    assert_eq!(project_found, vec![project.join(".system/sys/SKILL.md")]);
    let _ = fs::remove_dir_all(&root);
}

#[test]
fn an_invocation_field_dsh_rejects_makes_dsh_ignore_the_skill() {
    let root = temp_root("invocation");
    let legacy = root.join("alpha.md");
    fs::write(
        &legacy,
        "---\nname: alpha\ndescription: d\nmodelInvocable: true\n---\n\nbody\n",
    )
    .expect("write");
    let report = analyze(&[load_skill(&legacy)], &Options::default());
    assert!(
        report.findings.iter().any(|f| f.code == "dsh-ignored"),
        "{}",
        skillock::render(&report)
    );
    let bad = root.join("beta.md");
    fs::write(
        &bad,
        "---\nname: beta\ndescription: d\nuser-invocable: maybe\n---\n\nbody\n",
    )
    .expect("write");
    let bad_report = analyze(&[load_skill(&bad)], &Options::default());
    assert!(bad_report.findings.iter().any(|f| f.code == "dsh-ignored"));
    let good = root.join("gamma.md");
    fs::write(
        &good,
        "---\nname: gamma\ndescription: d\ndisable-model-invocation: true\n---\n\nbody\n",
    )
    .expect("write");
    let good_report = analyze(&[load_skill(&good)], &Options::default());
    assert!(!good_report.findings.iter().any(|f| f.code == "dsh-ignored"));
    let _ = fs::remove_dir_all(&root);
}

#[test]
fn a_large_dsh_root_warns_about_the_exec_host_limit() {
    let root = temp_root("limit");
    let skills = root.join("proj/.dsh/skills");
    fs::create_dir_all(&skills).expect("skills dir");
    let body = "x".repeat(40_000);
    let path = skills.join("huge.md");
    fs::write(
        &path,
        format!("---\nname: huge\ndescription: d\n---\n\n{body}\n"),
    )
    .expect("write");
    let loaded = vec![load_skill(&path)];
    let findings = dsh_exec_host_findings(&[skills.clone()], &loaded, &BTreeMap::new());
    assert_eq!(findings.len(), 1, "{findings:?}");
    assert_eq!(findings[0].code, "dsh-exec-host-limit");
    assert!(findings[0].message.contains("the whole root is dropped"));

    let plain = root.join("skills");
    fs::create_dir_all(&plain).expect("plain dir");
    let plain_path = plain.join("huge.md");
    fs::write(
        &plain_path,
        format!("---\nname: huge\ndescription: d\n---\n\n{body}\n"),
    )
    .expect("write");
    let plain_loaded = vec![load_skill(&plain_path)];
    assert!(dsh_exec_host_findings(&[plain.clone()], &plain_loaded, &BTreeMap::new()).is_empty());
    let _ = fs::remove_dir_all(&root);
}
#[test]
fn the_user_agents_root_warns_about_the_exec_host_limit() {
    let _guard = ENV_LOCK.lock().unwrap_or_else(|err| err.into_inner());
    let root = temp_root("agents-limit");
    let agents_home = root.join("agents-home");
    let skills = agents_home.join("skills");
    fs::create_dir_all(&skills).expect("skills dir");
    let body = "x".repeat(40_000);
    let path = skills.join("huge.md");
    fs::write(
        &path,
        format!("---\nname: huge\ndescription: d\n---\n\n{body}\n"),
    )
    .expect("write");
    let previous = std::env::var_os("DSH_AGENTS_HOME");
    std::env::set_var("DSH_AGENTS_HOME", &agents_home);
    let findings = dsh_exec_host_findings(&[skills.clone()], &[load_skill(&path)], &BTreeMap::new());
    match previous {
        Some(value) => std::env::set_var("DSH_AGENTS_HOME", value),
        None => std::env::remove_var("DSH_AGENTS_HOME"),
    }
    assert_eq!(findings.len(), 1, "{findings:?}");
    assert_eq!(findings[0].code, "dsh-exec-host-limit");
    let _ = fs::remove_dir_all(&root);
}

#[test]
fn a_blank_home_override_falls_back_to_the_default() {
    let _guard = ENV_LOCK.lock().unwrap_or_else(|err| err.into_inner());
    let root = temp_root("blank-home");
    fs::create_dir_all(root.join(".dsh/skills")).expect("dsh skills");
    fs::create_dir_all(root.join(".agents/skills")).expect("agents skills");
    let previous = [
        ("HOME", std::env::var_os("HOME")),
        ("DSH_HOME", std::env::var_os("DSH_HOME")),
        ("DSH_AGENTS_HOME", std::env::var_os("DSH_AGENTS_HOME")),
    ];
    std::env::set_var("HOME", &root);
    for blank in ["", "   "] {
        std::env::set_var("DSH_HOME", blank);
        std::env::set_var("DSH_AGENTS_HOME", blank);
        let roots = user_roots();
        assert!(roots.contains(&root.join(".dsh/skills")), "{blank}: {roots:?}");
        assert!(roots.contains(&root.join(".agents/skills")), "{blank}: {roots:?}");
        assert!(roots.iter().all(|path| path.is_absolute()), "{blank}: {roots:?}");
    }
    for (name, value) in previous {
        match value {
            Some(value) => std::env::set_var(name, value),
            None => std::env::remove_var(name),
        }
    }
    let _ = fs::remove_dir_all(&root);
}

#[test]
fn a_tilde_home_override_expands_against_the_home() {
    let _guard = ENV_LOCK.lock().unwrap_or_else(|err| err.into_inner());
    let root = temp_root("tilde-home");
    let previous = [
        ("HOME", std::env::var_os("HOME")),
        ("DSH_HOME", std::env::var_os("DSH_HOME")),
        ("DSH_AGENTS_HOME", std::env::var_os("DSH_AGENTS_HOME")),
    ];
    std::env::set_var("HOME", &root);
    std::env::set_var("DSH_HOME", "~/custom");
    std::env::set_var("DSH_AGENTS_HOME", "~\\agents");
    let dsh = dsh_user_root();
    let agents = agents_user_root();
    for (name, value) in previous {
        match value {
            Some(value) => std::env::set_var(name, value),
            None => std::env::remove_var(name),
        }
    }
    assert_eq!(dsh, Some(root.join("custom/skills")));
    assert_eq!(agents, Some(root.join("agents/skills")));
    let _ = fs::remove_dir_all(&root);
}

#[test]
fn a_relative_home_override_resolves_against_the_working_directory() {
    let _guard = ENV_LOCK.lock().unwrap_or_else(|err| err.into_inner());
    let previous = std::env::var_os("DSH_HOME");
    std::env::set_var("DSH_HOME", "relhome");
    let dsh = dsh_user_root();
    match previous {
        Some(value) => std::env::set_var("DSH_HOME", value),
        None => std::env::remove_var("DSH_HOME"),
    }
    let cwd = std::env::current_dir().expect("cwd");
    assert_eq!(dsh, Some(cwd.join("relhome/skills")));
}

fn dsh_messages(root: &Path, raw: &str) -> Vec<String> {
    let path = root.join("alpha.md");
    fs::write(&path, raw).expect("write");
    let report = analyze(&[load_skill(&path)], &Options::default());
    report
        .findings
        .iter()
        .filter(|finding| finding.code == "dsh-ignored")
        .map(|finding| finding.message.clone())
        .collect()
}

#[test]
fn yaml_errors_make_dsh_ignore_the_skill() {
    let root = temp_root("yaml-reject");
    let rejected = [
        "description: Measured: it does not help",
        "description: Use X: do Y",
        "description: Use X:\tdo Y",
        "description: foo:",
        r#"description: "abc"#,
        "description: 'abc",
        r#"description: "abc'"#,
        r#"description: "abc\""#,
        r#"description: "abc" def"#,
        "description: d\ntags: [a] x",
        "description: d\ntags: [a, b",
        "description: d\nmetadata: {author: me",
        "description: d\ntags: [a, [b]",
        "description: @foo",
        "description: `foo",
        "description: %foo",
        "description: ,foo",
        "description: *foo",
        "description: ]foo",
        "description: }foo",
        "description: - foo",
        "description: ? foo",
        "description: -",
        "description: ?",
        "description: :",
        "description: #foo",
        "description: d\n\tsomething: x",
        "description: |\n\tline",
        "description: |x\n  line",
        "description: |-x\n  line",
        "description: d\n  extra: value",
        "description: Use X:\n  cont",
        "description: a: b: c",
    ];
    for case in rejected {
        let raw = format!("---\nname: alpha\n{case}\n---\n\nbody\n");
        let messages = dsh_messages(&root, &raw);
        assert!(!messages.is_empty(), "{case:?} should be ignored");
    }
    let _ = fs::remove_dir_all(&root);
}

#[test]
fn yaml_that_parses_is_accepted() {
    let root = temp_root("yaml-accept");
    let accepted = [
        r#"description: "Use X: do Y""#,
        "description: 'Use X: do Y'",
        "description: see https://example.com/a",
        "description: a:b",
        "description: Use X :Y",
        "description: :foo",
        "description: -foo",
        "description: ?foo",
        "description: --flag",
        "description: /usr/bin",
        "description: a#b",
        "description: hello # world",
        "description: a\tb",
        "description: >-\n  line one\n  line two",
        "description: |\n  line one\n  line two",
        "description: |2\n    indented",
        "description: >2\n  text",
        "description: |+2\n  text",
        "description: | # note\n  text",
        "description: Use when X\n  and Y",
        "description: Use X\n  - item",
        "description: Use X\n  @item",
        "description: Use X\n  a:b",
        "description: d\ntags: [a, b, c]",
        "description: d\nmetadata: {author: me, version: '1.0'}",
        "description: d\nmetadata: {a: 1}",
        "description: d\ntags: [a, [b, c]]",
        "description: d\ntags: [a,\n  b]",
        "description: &a d",
        "description: !str d",
        "description: 'it''s fine'",
        r#"description: "say \"hi\"""#,
        r#"description: "a # b""#,
        r#"description: "foo:""#,
        r#"description: "abc" # comment"#,
        r#"description: "abc" # ok?"#,
        r#"description: "starts with dash: - x ok""#,
        "description: \"line one\n  line two\"",
        "description: 'line one\n  line two'",
        "description: d\nmetadata:",
        "description: d\nmetadata:\n  author: me\n  version: '1.0'",
        "description: what? yes",
        "description: a-b",
    ];
    for case in accepted {
        let raw = format!("---\nname: alpha\n{case}\n---\n\nbody\n");
        let messages = dsh_messages(&root, &raw);
        assert!(messages.is_empty(), "{case:?} should be accepted: {messages:?}");
    }
    let _ = fs::remove_dir_all(&root);
}

#[test]
fn a_header_offset_makes_dsh_ignore_the_skill() {
    let root = temp_root("yaml-framing");
    let cases = [
        ("\u{feff}---\nname: alpha\ndescription: d\n---\n\nbody\n", "byte-order mark"),
        ("\n---\nname: alpha\ndescription: d\n---\n\nbody\n", "blank line before"),
    ];
    for (raw, expected) in cases {
        let messages = dsh_messages(&root, raw);
        assert!(
            messages.iter().any(|message| message.contains(expected)),
            "{raw:?}: {messages:?}"
        );
    }
    let _ = fs::remove_dir_all(&root);
}

#[test]
fn a_crlf_file_and_a_dashed_body_are_fine() {
    let root = temp_root("yaml-framing-ok");
    let crlf = "---\r\nname: alpha\r\ndescription: d\r\n---\r\n\r\nbody\r\n";
    let dashed = "---\nname: alpha\ndescription: d\n---\n\n--- a body rule ---\n";
    for raw in [crlf, dashed] {
        let messages = dsh_messages(&root, raw);
        assert!(messages.is_empty(), "{raw:?}: {messages:?}");
    }
    let _ = fs::remove_dir_all(&root);
}

#[test]
fn each_yaml_construct_names_the_problem() {
    let root = temp_root("yaml-message");
    let cases = [
        ("description: d\n\tsomething: x", "indentation uses a tab"),
        ("description: |x\n  line", "block scalar header `|x` has extra characters"),
        ("description: #foo", "starts a YAML comment"),
        ("description: @foo", "cannot start with `@`"),
        ("description: Use X: do Y", "nested mapping"),
        (r#"description: "abc"#, "never closes"),
        (r#"description: "abc" def"#, "after the closing quote"),
        ("description: d\ntags: [a] x", "after the closing bracket"),
        ("description: d\ntags: [a, b", "flow collection never closes"),
    ];
    for (case, expected) in cases {
        let raw = format!("---\nname: alpha\n{case}\n---\n\nbody\n");
        let messages = dsh_messages(&root, &raw);
        assert!(
            messages.iter().any(|message| message.contains(expected)),
            "{case:?}: {messages:?}"
        );
    }
    let _ = fs::remove_dir_all(&root);
}

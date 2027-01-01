use std::fs;
use std::path::PathBuf;

use skillock::{
    analyze, canonical_product, discover, load_skill, local_roots, user_roots, Options, Version,
};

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

use std::fs;
use std::path::PathBuf;

use skillock::{analyze, canonical_product, load_skill, local_roots, user_roots, Options, Version};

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

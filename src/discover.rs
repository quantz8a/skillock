use std::collections::BTreeSet;
use std::fs;
use std::path::{Path, PathBuf};

const SKIP_DIRS: &[&str] = &[".git", "target", "node_modules"];

pub fn discover(roots: &[PathBuf]) -> Vec<PathBuf> {
    let mut found = Vec::new();
    let mut seen = BTreeSet::new();
    for root in roots {
        if root.is_file() {
            if is_skill_file(root) {
                push_file(root, &mut found, &mut seen);
            }
            continue;
        }
        walk(root, 0, &mut found, &mut seen);
        flat_skills(root, &mut found, &mut seen);
    }
    found.sort();
    found
}

fn is_skill_file(path: &Path) -> bool {
    path.file_name().and_then(|n| n.to_str()) == Some("SKILL.md") || is_flat_skill(path)
}

/// DeepSeek Harness also loads a skill from `<root>/<name>.md`.
///
/// Only a file directly inside a directory named `skills` counts, and only
/// when its stem is a valid skill name, so a stray README.md next to the
/// skills is not mistaken for one.
fn is_flat_skill(path: &Path) -> bool {
    if path.extension().and_then(|ext| ext.to_str()) != Some("md") {
        return false;
    }
    if path.file_name().and_then(|n| n.to_str()) == Some("SKILL.md") {
        return false;
    }
    if path.parent().and_then(|p| p.file_name()).and_then(|n| n.to_str()) != Some("skills") {
        return false;
    }
    match path.file_stem().and_then(|stem| stem.to_str()) {
        Some(stem) => crate::valid_name(stem),
        None => false,
    }
}

/// Collect `<root>/<name>.md` from a scanned root named `skills`.
fn flat_skills(root: &Path, found: &mut Vec<PathBuf>, seen: &mut BTreeSet<PathBuf>) {
    if root.file_name().and_then(|n| n.to_str()) != Some("skills") {
        return;
    }
    let entries = match fs::read_dir(root) {
        Ok(entries) => entries,
        Err(_) => return,
    };
    for entry in entries.flatten() {
        let path = entry.path();
        if path
            .file_name()
            .and_then(|n| n.to_str())
            .map(|name| name.starts_with('.'))
            .unwrap_or(true)
        {
            continue;
        }
        let file_type = match entry.file_type() {
            Ok(file_type) => file_type,
            Err(_) => continue,
        };
        if file_type.is_symlink() || !file_type.is_file() {
            continue;
        }
        if is_flat_skill(&path) {
            push_file(&path, found, seen);
        }
    }
}

fn walk(dir: &Path, depth: usize, found: &mut Vec<PathBuf>, seen: &mut BTreeSet<PathBuf>) {
    if depth > 8 {
        return;
    }
    let entries = match fs::read_dir(dir) {
        Ok(entries) => entries,
        Err(_) => return,
    };
    for entry in entries.flatten() {
        let path = entry.path();
        let name = entry.file_name();
        let name = name.to_string_lossy();
        if SKIP_DIRS.contains(&name.as_ref()) {
            continue;
        }
        let file_type = match entry.file_type() {
            Ok(file_type) => file_type,
            Err(_) => continue,
        };
        if file_type.is_symlink() {
            continue;
        }
        if file_type.is_dir() {
            walk(&path, depth + 1, found, seen);
        } else if name == "SKILL.md" {
            push_file(&path, found, seen);
        }
    }
}

fn push_file(path: &Path, found: &mut Vec<PathBuf>, seen: &mut BTreeSet<PathBuf>) {
    let key = fs::canonicalize(path).unwrap_or_else(|_| path.to_path_buf());
    if seen.insert(key) {
        found.push(path.to_path_buf());
    }
}

pub fn local_roots(cwd: &Path) -> Vec<PathBuf> {
    [
        ".agents/skills",
        ".claude/skills",
        ".codex/skills",
        ".dsh/skills",
        "skills",
        "examples",
    ]
    .into_iter()
    .map(|rel| cwd.join(rel))
    .filter(|path| path.is_dir())
    .collect()
}

pub fn user_roots() -> Vec<PathBuf> {
    let mut roots = Vec::new();
    if let Some(home) = home_dir() {
        for rel in [".agents/skills", ".claude/skills", ".codex/skills"] {
            let path = home.join(rel);
            if path.is_dir() {
                roots.push(path);
            }
        }
    }
    // DeepSeek Harness keeps user skills in $DSH_HOME/skills (default ~/.dsh/skills).
    let dsh_home = std::env::var_os("DSH_HOME")
        .map(PathBuf::from)
        .or_else(|| home_dir().map(|home| home.join(".dsh")));
    if let Some(dsh_home) = dsh_home {
        let path = dsh_home.join("skills");
        if path.is_dir() {
            roots.push(path);
        }
    }
    roots
}

pub fn home_dir() -> Option<PathBuf> {
    std::env::var_os("HOME")
        .or_else(|| std::env::var_os("USERPROFILE"))
        .map(PathBuf::from)
}

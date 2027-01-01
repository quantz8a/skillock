use std::collections::BTreeSet;
use std::fs;
use std::path::{Path, PathBuf};

const SKIP_DIRS: &[&str] = &[".git", "target", "node_modules"];

const PROJECT_ROOTS: &[&str] = &[
    ".agents/skills",
    ".claude/skills",
    ".codex/skills",
    ".dsh/skills",
    "skills",
    "examples",
];

pub fn discover(roots: &[PathBuf]) -> Vec<PathBuf> {
    let mut found = Vec::new();
    let mut seen = BTreeSet::new();
    let user_dsh = dsh_user_root();
    for root in roots {
        if root.is_file() {
            if is_skill_file(root) {
                push_file(root, &mut found, &mut seen);
            }
            continue;
        }
        // The user DSH root keeps its built-in .system child out of the catalog.
        let skip_system = matches!(user_dsh.as_ref(), Some(user) if same_path(root, user));
        walk(root, 0, &mut found, &mut seen, skip_system);
        flat_skills(root, &mut found, &mut seen);
    }
    found.sort();
    found
}

pub(crate) fn same_path(left: &Path, right: &Path) -> bool {
    let a = fs::canonicalize(left).unwrap_or_else(|_| left.to_path_buf());
    let b = fs::canonicalize(right).unwrap_or_else(|_| right.to_path_buf());
    a == b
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

fn walk(
    dir: &Path,
    depth: usize,
    found: &mut Vec<PathBuf>,
    seen: &mut BTreeSet<PathBuf>,
    skip_system: bool,
) {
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
        if depth == 0 && skip_system && name == ".system" {
            continue;
        }
        if file_type.is_dir() {
            walk(&path, depth + 1, found, seen, false);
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

/// Nearest ancestor containing `.git`, or None when there is none.
///
/// DeepSeek Harness resolves the project root this way, so a run from a
/// subdirectory still has to see the project's skill roots.
pub fn project_root(cwd: &Path) -> Option<PathBuf> {
    let mut current = if cwd.is_absolute() {
        cwd.to_path_buf()
    } else {
        std::env::current_dir().ok()?.join(cwd)
    };
    loop {
        if current.join(".git").exists() {
            return Some(current);
        }
        let parent = current.parent()?.to_path_buf();
        if parent == current {
            return None;
        }
        current = parent;
    }
}

/// Project skill roots under `cwd` and under the nearest `.git` ancestor.
pub fn local_roots(cwd: &Path) -> Vec<PathBuf> {
    let mut roots: Vec<PathBuf> = Vec::new();
    let mut bases = vec![cwd.to_path_buf()];
    if let Some(root) = project_root(cwd) {
        if !same_path(&root, cwd) {
            bases.push(root);
        }
    }
    for base in bases {
        for rel in PROJECT_ROOTS {
            let path = base.join(rel);
            if !path.is_dir() {
                continue;
            }
            if roots.iter().any(|existing| same_path(existing, &path)) {
                continue;
            }
            roots.push(path);
        }
    }
    roots
}

/// A home override from the environment, or None when it is unset or blank.
///
/// DeepSeek Harness treats an empty or whitespace-only override as unset and
/// expands a leading `~` against the OS home, so a blank value never turns
/// into a relative root under the current directory.
fn home_env(name: &str) -> Option<PathBuf> {
    let raw = std::env::var_os(name)?;
    let text = raw.to_string_lossy();
    if text.trim().is_empty() {
        return None;
    }
    let path = if text == "~" {
        home_dir()?
    } else if let Some(rest) = text.strip_prefix("~/").or_else(|| text.strip_prefix("~\\")) {
        home_dir()?.join(rest)
    } else {
        PathBuf::from(raw)
    };
    Some(if path.is_absolute() {
        path
    } else {
        std::env::current_dir()
            .map(|cwd| cwd.join(&path))
            .unwrap_or(path)
    })
}

/// `$DSH_HOME/skills` (default `~/.dsh/skills`), or None without a home.
pub fn dsh_user_root() -> Option<PathBuf> {
    let dsh_home = home_env("DSH_HOME").or_else(|| home_dir().map(|home| home.join(".dsh")));
    dsh_home.map(|home| home.join("skills"))
}

/// `$DSH_AGENTS_HOME/skills` (default `~/.agents/skills`), or None without a home.
pub fn agents_user_root() -> Option<PathBuf> {
    let agents_home =
        home_env("DSH_AGENTS_HOME").or_else(|| home_dir().map(|home| home.join(".agents")));
    agents_home.map(|home| home.join("skills"))
}

pub fn user_roots() -> Vec<PathBuf> {
    let mut roots: Vec<PathBuf> = Vec::new();
    let mut add = |path: PathBuf| {
        if path.is_dir() && !roots.iter().any(|existing| same_path(existing, &path)) {
            roots.push(path);
        }
    };
    if let Some(home) = home_dir() {
        for rel in [".agents/skills", ".claude/skills", ".codex/skills"] {
            add(home.join(rel));
        }
    }
    // DeepSeek Harness keeps user skills in $DSH_HOME/skills and $DSH_AGENTS_HOME/skills.
    if let Some(path) = dsh_user_root() {
        add(path);
    }
    if let Some(path) = agents_user_root() {
        add(path);
    }
    roots
}

/// The OS home directory, or None when it is unset or blank.
pub fn home_dir() -> Option<PathBuf> {
    ["HOME", "USERPROFILE"]
        .into_iter()
        .filter_map(|name| std::env::var_os(name))
        .find(|value| !value.to_string_lossy().trim().is_empty())
        .map(PathBuf::from)
}

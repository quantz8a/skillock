//! Lockfile checks for [Agent Skills](https://agentskills.io/specification).
//!
//! `name` and `description` are loaded for every installed skill. The body is
//! loaded when a skill activates. skillock estimates both, then reports
//! duplicate names, description overlap, contradictory instructions, and
//! harness version pins that cannot be true at the same time.

#![forbid(unsafe_code)]

use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::{Path, PathBuf};

mod discover;
mod frontmatter;
mod graph;
mod pins;
mod sha256;

pub use discover::{
    agents_user_root, discover, dsh_user_root, home_dir, local_roots, project_root, user_roots,
};
pub use frontmatter::fix_document;
pub use pins::{canonical_product, Version};

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum Level {
    Error,
    Warning,
}

impl Level {
    pub fn as_str(self) -> &'static str {
        match self {
            Level::Error => "error",
            Level::Warning => "warning",
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Finding {
    pub level: Level,
    pub code: &'static str,
    pub message: String,
}

#[derive(Clone, Debug)]
pub struct LoadedSkill {
    pub path: PathBuf,
    pub name: String,
    pub description: String,
    pub compatibility: Option<String>,
    pub metadata: BTreeMap<String, String>,
    pub allowed_tools: Vec<String>,
    pub body: String,
    pub sha256: String,
    pub parse_errors: Vec<String>,
    pub parse_warnings: Vec<String>,
    /// Why DeepSeek Harness would ignore this file altogether.
    pub dsh_ignored: Vec<String>,
}

#[derive(Clone, Debug)]
pub struct SkillSummary {
    pub name: String,
    pub path: PathBuf,
    pub sha256: String,
    pub startup_tokens: usize,
    pub body_tokens: usize,
}

#[derive(Clone, Debug)]
pub struct Report {
    pub skills: Vec<SkillSummary>,
    pub findings: Vec<Finding>,
    pub startup_tokens: usize,
    pub body_tokens: usize,
    pub graph: graph::Graph,
    pub cache_hit: usize,
    pub cache_total: usize,
    pub startup_budget: usize,
    pub body_budget: usize,
    pub harness: BTreeMap<String, Version>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct LockMeta {
    pub version: usize,
    pub tokenizer: String,
    pub startup_budget: usize,
    pub body_budget: usize,
    pub harness: BTreeMap<String, Version>,
}

#[derive(Clone, Debug)]
pub struct Options {
    pub startup_budget: usize,
    pub body_budget: usize,
    pub harness: BTreeMap<String, Version>,
}

impl Default for Options {
    fn default() -> Self {
        Self {
            startup_budget: 4_000,
            body_budget: 5_000,
            harness: BTreeMap::new(),
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct LockEntry {
    pub name: String,
    pub path: String,
    pub sha256: String,
}

/// ASCII runs cost one token per four characters. Each non-ASCII character
/// costs one token. This is a budget, not a model tokenizer.
pub fn estimate_tokens(text: &str) -> usize {
    let mut tokens = 0usize;
    let mut ascii = 0usize;
    for ch in text.chars() {
        if ch.is_ascii() {
            if ch.is_whitespace() {
                tokens += ascii.div_ceil(4);
                ascii = 0;
            } else {
                ascii += 1;
            }
        } else {
            tokens += ascii.div_ceil(4);
            ascii = 0;
            tokens += 1;
        }
    }
    tokens + ascii.div_ceil(4)
}

pub fn load_skill(path: &Path) -> LoadedSkill {
    let bytes = match fs::read(path) {
        Ok(bytes) => bytes,
        Err(err) => {
            return LoadedSkill {
                path: path.to_path_buf(),
                name: String::new(),
                description: String::new(),
                compatibility: None,
                metadata: BTreeMap::new(),
                allowed_tools: Vec::new(),
                body: String::new(),
                sha256: String::new(),
                parse_errors: vec![format!("unreadable: {err}")],
                parse_warnings: Vec::new(),
                dsh_ignored: Vec::new(),
            };
        }
    };
    let sha = sha256::hex(&sha256::sha256(&bytes));
    let text = match String::from_utf8(bytes) {
        Ok(text) => text,
        Err(_) => {
            return LoadedSkill {
                path: path.to_path_buf(),
                name: String::new(),
                description: String::new(),
                compatibility: None,
                metadata: BTreeMap::new(),
                allowed_tools: Vec::new(),
                body: String::new(),
                sha256: sha,
                parse_errors: vec!["file is not UTF-8".into()],
                parse_warnings: Vec::new(),
                dsh_ignored: Vec::new(),
            };
        }
    };
    match frontmatter::parse_document(&text) {
        Ok(doc) => LoadedSkill {
            path: path.to_path_buf(),
            name: doc.name.unwrap_or_default(),
            description: doc.description.unwrap_or_default(),
            compatibility: doc.compatibility,
            metadata: doc.metadata,
            allowed_tools: doc.allowed_tools,
            body: doc.body,
            sha256: sha,
            parse_errors: doc.errors,
            parse_warnings: doc.warnings,
            dsh_ignored: doc.dsh_ignored,
        },
        Err(err) => LoadedSkill {
            path: path.to_path_buf(),
            name: String::new(),
            description: String::new(),
            compatibility: None,
            metadata: BTreeMap::new(),
            allowed_tools: Vec::new(),
            body: String::new(),
            sha256: sha,
            parse_errors: vec![err],
            parse_warnings: Vec::new(),
            dsh_ignored: Vec::new(),
        },
    }
}

pub fn analyze(skills: &[LoadedSkill], opts: &Options) -> Report {
    let mut findings = Vec::new();
    let mut summaries = Vec::new();
    let mut startup_tokens = 0usize;
    let mut body_tokens = 0usize;

    for skill in skills {
        let startup = estimate_tokens(&skill.name) + estimate_tokens(&skill.description);
        let body = estimate_tokens(&skill.body);
        startup_tokens += startup;
        body_tokens += body;
        summaries.push(SkillSummary {
            name: skill.name.clone(),
            path: skill.path.clone(),
            sha256: skill.sha256.clone(),
            startup_tokens: startup,
            body_tokens: body,
        });
        for err in &skill.parse_errors {
            findings.push(Finding {
                level: Level::Error,
                code: "spec-frontmatter",
                message: format!("{}: {err}", display_path(&skill.path)),
            });
        }
        for warning in &skill.parse_warnings {
            findings.push(Finding {
                level: Level::Warning,
                code: "spec-metadata",
                message: format!("{}: {warning}", display_path(&skill.path)),
            });
        }
        validate_spec(skill, &mut findings);
        if body > opts.body_budget {
            findings.push(Finding {
                level: Level::Warning,
                code: "body-budget",
                message: format!(
                    "{} body is {body} tokens, over the {} token activation budget",
                    skill_label(skill),
                    opts.body_budget
                ),
            });
        }
    }

    if startup_tokens > opts.startup_budget {
        findings.push(Finding {
            level: Level::Warning,
            code: "startup-budget",
            message: format!(
                "startup metadata is {startup_tokens} tokens, over the {} token budget. Agents load every name and description before a skill is chosen",
                opts.startup_budget
            ),
        });
    }

    duplicate_names(skills, &mut findings);
    let pin_pairs = pin_findings(skills, opts, &mut findings);
    let conflict_graph = graph::build_graph(skills, &pin_pairs);
    for edge in &conflict_graph.edges {
        findings.push(Finding {
            level: if edge.hard {
                Level::Error
            } else {
                Level::Warning
            },
            code: edge.kind,
            message: edge.reason.clone(),
        });
    }

    findings.sort_by(|a, b| {
        a.level
            .cmp(&b.level)
            .then(a.code.cmp(b.code))
            .then(a.message.cmp(&b.message))
    });
    summaries.sort_by(|a, b| b.body_tokens.cmp(&a.body_tokens).then(a.path.cmp(&b.path)));

    Report {
        skills: summaries,
        findings,
        startup_tokens,
        body_tokens,
        graph: conflict_graph,
        cache_hit: 0,
        cache_total: 0,
        startup_budget: opts.startup_budget,
        body_budget: opts.body_budget,
        harness: opts.harness.clone(),
    }
}

pub fn render(report: &Report) -> String {
    let errors = report
        .findings
        .iter()
        .filter(|f| f.level == Level::Error)
        .count();
    let warnings = report.findings.len() - errors;
    let mut out = format!(
        "{} skills · startup {} tokens · bodies {} tokens · {errors} errors · {warnings} warnings · {} conflicts · hard {} · soft {}",
        report.skills.len(),
        report.startup_tokens,
        report.body_tokens,
        report.graph.edges.len(),
        report.graph.hard_count(),
        report.graph.soft_count()
    );
    if report.cache_total > 0 {
        out.push_str(&format!(
            " · cache hit {}/{} startup tokens",
            report.cache_hit, report.cache_total
        ));
    }
    out.push('\n');
    if !report.skills.is_empty() {
        out.push_str("\nlargest bodies\n");
        for skill in report.skills.iter().take(5) {
            out.push_str(&format!(
                "  {:>6}  {}\n",
                skill.body_tokens,
                display_path(&skill.path)
            ));
        }
    }
    if !report.findings.is_empty() {
        out.push('\n');
        for finding in &report.findings {
            out.push_str(&format!(
                "{}  {}  {}\n",
                finding.level.as_str(),
                finding.code,
                finding.message
            ));
        }
    }
    out
}

pub fn to_json(report: &Report) -> String {
    let mut out = String::new();
    out.push_str("{\n");
    out.push_str(&format!(
        "  \"startup_tokens\": {},\n  \"body_tokens\": {},\n  \"skills\": [\n",
        report.startup_tokens, report.body_tokens
    ));
    for (i, skill) in report.skills.iter().enumerate() {
        if i > 0 {
            out.push_str(",\n");
        }
        out.push_str(&format!(
            "    {{\"name\": \"{}\", \"path\": \"{}\", \"sha256\": \"{}\", \"startup_tokens\": {}, \"body_tokens\": {}}}",
            escape_json(&skill.name),
            escape_json(&display_path(&skill.path)),
            skill.sha256,
            skill.startup_tokens,
            skill.body_tokens
        ));
    }
    out.push_str("\n  ],\n  \"findings\": [\n");
    for (i, finding) in report.findings.iter().enumerate() {
        if i > 0 {
            out.push_str(",\n");
        }
        out.push_str(&format!(
            "    {{\"level\": \"{}\", \"code\": \"{}\", \"message\": \"{}\"}}",
            finding.level.as_str(),
            finding.code,
            escape_json(&finding.message)
        ));
    }
    out.push_str("\n  ],\n  \"graph\": {\n");
    out.push_str(&format!(
        "    \"hard\": {},\n    \"soft\": {},\n    \"edges\": [\n",
        report.graph.hard_count(),
        report.graph.soft_count()
    ));
    for (i, edge) in report.graph.edges.iter().enumerate() {
        if i > 0 {
            out.push_str(",\n");
        }
        out.push_str(&format!(
            "      {{\"id\": \"{}\", \"kind\": \"{}\", \"hard\": {}, \"left\": {}, \"right\": {}, \"reason\": \"{}\"}}",
            escape_json(&edge.id),
            edge.kind,
            if edge.hard { "true" } else { "false" },
            edge.left,
            edge.right,
            escape_json(&edge.reason)
        ));
    }
    out.push_str("\n    ],\n    \"nodes\": [\n");
    for (i, node) in report.graph.nodes.iter().enumerate() {
        if i > 0 {
            out.push_str(",\n");
        }
        out.push_str(&format!(
            "      {{\"index\": {}, \"name\": \"{}\", \"path\": \"{}\"}}",
            node.index,
            escape_json(&node.name),
            escape_json(&node.path)
        ));
    }
    out.push_str("\n    ]\n  }\n}\n");
    out
}

pub fn to_fix_json(skills: usize, written: bool, files: &[(String, Vec<String>)]) -> String {
    let mut out = String::new();
    out.push_str("{\n");
    out.push_str(&format!("  \"skills\": {skills},\n"));
    out.push_str(&format!(
        "  \"written\": {},\n",
        if written { "true" } else { "false" }
    ));
    if files.is_empty() {
        out.push_str("  \"files\": []\n");
    } else {
        out.push_str("  \"files\": [\n");
        for (index, (path, changes)) in files.iter().enumerate() {
            if index > 0 {
                out.push_str(",\n");
            }
            out.push_str("    {\n");
            out.push_str(&format!("      \"path\": \"{}\",\n", escape_json(path)));
            if changes.is_empty() {
                out.push_str("      \"changes\": []\n");
            } else {
                out.push_str("      \"changes\": [\n");
                for (change_index, change) in changes.iter().enumerate() {
                    if change_index > 0 {
                        out.push_str(",\n");
                    }
                    out.push_str(&format!("        \"{}\"", escape_json(change)));
                }
                out.push_str("\n      ]\n");
            }
            out.push_str("    }");
        }
        out.push_str("\n  ]\n");
    }
    out.push_str("}\n");
    out
}

pub fn write_lock(path: &Path, cwd: &Path, report: &Report) -> std::io::Result<()> {
    let mut skills = report.skills.clone();
    skills.sort_by(|a, b| relative_path(cwd, &a.path).cmp(&relative_path(cwd, &b.path)));
    let mut text = String::from("# Generated by skillock. Do not edit by hand.\nversion = 2\n");
    text.push_str(&format!(
        "startup_tokens = {}\nbody_tokens = {}\nskill_count = {}\ntokenizer = \"budget\"\nstartup_budget = {}\nbody_budget = {}\n",
        report.startup_tokens,
        report.body_tokens,
        skills.len(),
        report.startup_budget,
        report.body_budget
    ));
    if !report.harness.is_empty() {
        text.push_str("\n[harness]\n");
        for (product, version) in &report.harness {
            text.push_str(&format!(
                "{} = \"{}\"\n",
                product,
                escape_toml(&version.to_string())
            ));
        }
    }
    for skill in skills {
        text.push_str("\n[[skills]]\n");
        text.push_str(&format!("name = \"{}\"\n", escape_toml(&skill.name)));
        text.push_str(&format!(
            "path = \"{}\"\n",
            escape_toml(&relative_path(cwd, &skill.path))
        ));
        text.push_str(&format!("sha256 = \"{}\"\n", skill.sha256));
        text.push_str(&format!("startup_tokens = {}\n", skill.startup_tokens));
        text.push_str(&format!("body_tokens = {}\n", skill.body_tokens));
    }
    if let Some(parent) = path.parent() {
        if !parent.as_os_str().is_empty() {
            fs::create_dir_all(parent)?;
        }
    }
    fs::write(path, text)
}

pub fn read_lock(path: &Path) -> std::io::Result<Vec<LockEntry>> {
    let text = fs::read_to_string(path)?;
    let mut entries = Vec::new();
    let mut name = None;
    let mut rel = None;
    let mut sha = None;
    let flush = |entries: &mut Vec<LockEntry>,
                 name: &mut Option<String>,
                 rel: &mut Option<String>,
                 sha: &mut Option<String>| {
        if let (Some(name), Some(path), Some(sha256)) = (name.take(), rel.take(), sha.take()) {
            entries.push(LockEntry { name, path, sha256 });
        }
    };
    let mut in_skills = false;
    for line in text.lines() {
        let line = line.trim();
        if line == "[[skills]]" {
            flush(&mut entries, &mut name, &mut rel, &mut sha);
            in_skills = true;
            continue;
        }
        if line.starts_with('[') && line.ends_with(']') {
            flush(&mut entries, &mut name, &mut rel, &mut sha);
            in_skills = false;
            continue;
        }
        if !in_skills {
            continue;
        }
        if let Some(value) = line.strip_prefix("name = ") {
            name = Some(unquote_toml(value));
        } else if let Some(value) = line.strip_prefix("path = ") {
            rel = Some(unquote_toml(value));
        } else if let Some(value) = line.strip_prefix("sha256 = ") {
            sha = Some(unquote_toml(value));
        }
    }
    flush(&mut entries, &mut name, &mut rel, &mut sha);
    Ok(entries)
}

pub fn read_lock_meta(path: &Path) -> std::io::Result<LockMeta> {
    let text = fs::read_to_string(path)?;
    let mut meta = LockMeta {
        version: 1,
        tokenizer: "budget".to_string(),
        startup_budget: 4_000,
        body_budget: 5_000,
        harness: BTreeMap::new(),
    };
    let mut section = String::new();
    for raw in text.lines() {
        let line = raw.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        if line.starts_with("[[") && line.ends_with("]]") {
            section = line[2..line.len() - 2].trim().to_string();
            continue;
        }
        if line.starts_with('[') && line.ends_with(']') {
            section = line[1..line.len() - 1].trim().to_string();
            continue;
        }
        let Some((key, value)) = line.split_once('=') else {
            continue;
        };
        let key = key.trim();
        let value = value.trim();
        if section.is_empty() {
            match key {
                "version" => {
                    if let Ok(parsed) = value.parse() {
                        meta.version = parsed;
                    }
                }
                "tokenizer" => {
                    let parsed = unquote_toml(value);
                    if parsed == "budget" || parsed == "cl100k" {
                        meta.tokenizer = parsed;
                    }
                }
                "startup_budget" => {
                    if let Ok(parsed) = value.parse() {
                        meta.startup_budget = parsed;
                    }
                }
                "body_budget" => {
                    if let Ok(parsed) = value.parse() {
                        meta.body_budget = parsed;
                    }
                }
                _ => {}
            }
        } else if section == "harness" {
            if let Some(version) = Version::parse(&unquote_toml(value)) {
                meta.harness.insert(canonical_product(key), version);
            }
        }
    }
    Ok(meta)
}

#[derive(Clone, Debug)]
pub struct CachePrefix {
    pub hit_tokens: usize,
    pub total_tokens: usize,
    pub finding: Option<Finding>,
}

/// Prompt-prefix cache: unchanged skills stay in lock order, dirty ones belong at the end.
pub fn cache_prefix(cwd: &Path, report: &Report, lock: &[LockEntry]) -> CachePrefix {
    let total_tokens = report.startup_tokens;
    if lock.is_empty() {
        return CachePrefix {
            hit_tokens: 0,
            total_tokens,
            finding: None,
        };
    }
    let by_path: BTreeMap<String, &SkillSummary> = report
        .skills
        .iter()
        .map(|skill| (relative_path(cwd, &skill.path), skill))
        .collect();
    let mut hit_tokens = 0usize;
    let mut break_at = None;
    for (index, entry) in lock.iter().enumerate() {
        match by_path.get(&entry.path) {
            Some(skill) if skill.sha256 == entry.sha256 => hit_tokens += skill.startup_tokens,
            _ => {
                break_at = Some(index);
                break;
            }
        }
    }
    let finding = break_at.and_then(|break_at| {
        let stranded = lock[break_at + 1..].iter().find_map(|entry| {
            by_path.get(&entry.path).and_then(|skill| {
                if skill.sha256 == entry.sha256 {
                    Some(skill.name.clone())
                } else {
                    None
                }
            })
        })?;
        let break_name = if lock[break_at].name.is_empty() {
            lock[break_at].path.clone()
        } else {
            lock[break_at].name.clone()
        };
        Some(Finding {
            level: Level::Warning,
            code: "cache-order",
            message: format!(
                "prefix holds {hit_tokens} of {total_tokens} startup tokens; {break_name} breaks the cache before unchanged {stranded}. run `skillock layout`"
            ),
        })
    });
    CachePrefix {
        hit_tokens,
        total_tokens,
        finding,
    }
}

pub fn diff_lock(cwd: &Path, report: &Report, lock: &[LockEntry]) -> Vec<Finding> {
    let mut findings = Vec::new();
    let current: BTreeMap<String, &SkillSummary> = report
        .skills
        .iter()
        .map(|skill| (relative_path(cwd, &skill.path), skill))
        .collect();
    let locked: BTreeMap<&str, &LockEntry> = lock.iter().map(|e| (e.path.as_str(), e)).collect();
    for (path, skill) in &current {
        match locked.get(path.as_str()) {
            None => findings.push(Finding {
                level: Level::Warning,
                code: "lock-new",
                message: format!("{path} is not in the lockfile ({})", skill.name),
            }),
            Some(entry) if entry.sha256 != skill.sha256 => findings.push(Finding {
                level: Level::Warning,
                code: "lock-drift",
                message: format!("{path} changed since the lockfile"),
            }),
            Some(_) => {}
        }
    }
    for entry in lock {
        if !current.contains_key(&entry.path) {
            findings.push(Finding {
                level: Level::Warning,
                code: "lock-removed",
                message: format!("{} was locked and is no longer present", entry.path),
            });
        }
    }
    findings.sort_by(|a, b| a.code.cmp(b.code).then(a.message.cmp(&b.message)));
    findings
}

fn validate_spec(skill: &LoadedSkill, findings: &mut Vec<Finding>) {
    if skill.name.is_empty() {
        findings.push(Finding {
            level: Level::Error,
            code: "spec-name",
            message: format!("{}: name is required", display_path(&skill.path)),
        });
    } else if !valid_name(&skill.name) {
        findings.push(Finding {
            level: Level::Error,
            code: "spec-name",
            message: format!(
                "{}: name `{}` must be 1-64 lowercase letters, numbers, or single hyphens",
                display_path(&skill.path),
                skill.name
            ),
        });
    }
    if let Some((expected, kind)) = expected_name(&skill.path) {
        if !skill.name.is_empty() && expected != skill.name {
            findings.push(Finding {
                level: Level::Error,
                code: "spec-dir",
                message: format!(
                    "{}: name `{}` does not match {kind} `{expected}`",
                    display_path(&skill.path),
                    skill.name
                ),
            });
        }
    }
    let desc_len = skill.description.chars().count();
    if desc_len == 0 || desc_len > 1024 {
        findings.push(Finding {
            level: Level::Error,
            code: "spec-description",
            message: format!(
                "{}: description must be 1-1024 characters (got {desc_len})",
                skill_label(skill)
            ),
        });
    }
    if let Some(compat) = &skill.compatibility {
        let len = compat.chars().count();
        if len == 0 || len > 500 {
            findings.push(Finding {
                level: Level::Error,
                code: "spec-compatibility",
                message: format!(
                    "{}: compatibility must be 1-500 characters when present",
                    skill_label(skill)
                ),
            });
        }
    }
    for reason in &skill.dsh_ignored {
        findings.push(Finding {
            level: Level::Warning,
            code: "dsh-ignored",
            message: format!(
                "{}: DeepSeek Harness ignores this skill: {reason}",
                display_path(&skill.path)
            ),
        });
    }
}

/// Where the skill name has to come from: the directory for SKILL.md, the
/// file stem for the flat `<name>.md` layout.
fn expected_name(path: &Path) -> Option<(String, &'static str)> {
    if path.file_name().and_then(|n| n.to_str()) == Some("SKILL.md") {
        let parent = path.parent()?.file_name()?.to_str()?;
        Some((parent.to_string(), "parent directory"))
    } else {
        Some((path.file_stem()?.to_str()?.to_string(), "file name"))
    }
}

pub(crate) fn valid_name(name: &str) -> bool {
    if name.is_empty()
        || name.len() > 64
        || name.starts_with('-')
        || name.ends_with('-')
        || name.contains("--")
    {
        return false;
    }
    name.chars()
        .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-')
}

fn duplicate_names(skills: &[LoadedSkill], findings: &mut Vec<Finding>) {
    let mut by_name: BTreeMap<&str, Vec<&LoadedSkill>> = BTreeMap::new();
    for skill in skills {
        if skill.name.is_empty() {
            continue;
        }
        by_name.entry(skill.name.as_str()).or_default().push(skill);
    }
    for (name, group) in by_name {
        if group.len() < 2 {
            continue;
        }
        let paths: Vec<_> = group.iter().map(|s| display_path(&s.path)).collect();
        findings.push(Finding {
            level: Level::Error,
            code: "duplicate-name",
            message: format!("name `{name}` is used by {}", paths.join(", ")),
        });
    }
}

fn pin_findings(
    skills: &[LoadedSkill],
    opts: &Options,
    findings: &mut Vec<Finding>,
) -> Vec<(usize, usize, String)> {
    struct OwnedPin {
        skill: String,
        skill_index: usize,
        product: String,
        range: pins::Range,
        raw: String,
    }
    let mut owned = Vec::new();
    for (skill_index, skill) in skills.iter().enumerate() {
        let mut collected = Vec::new();
        if let Some(compat) = &skill.compatibility {
            collected.extend(pins::pins_from_text(compat));
        }
        collected.extend(pins::pins_from_metadata(&skill.metadata));
        let mut by_product: BTreeMap<String, OwnedPin> = BTreeMap::new();
        for pin in collected {
            if pin.raw.contains("unsatisfiable") {
                findings.push(Finding {
                    level: Level::Error,
                    code: "pin-unsatisfiable",
                    message: format!("{}: {}", skill_label(skill), pin.raw),
                });
                continue;
            }
            let label = skill_label(skill);
            match by_product.get_mut(&pin.product) {
                None => {
                    by_product.insert(
                        pin.product.clone(),
                        OwnedPin {
                            skill: label,
                            skill_index,
                            product: pin.product,
                            range: pin.range,
                            raw: pin.raw,
                        },
                    );
                }
                Some(prev) => match pins::intersect(prev.range.clone(), pin.range) {
                    Some(range) => {
                        prev.range = range;
                        prev.raw = format!("{}, {}", prev.raw, pin.raw);
                    }
                    None => findings.push(Finding {
                        level: Level::Error,
                        code: "pin-unsatisfiable",
                        message: format!(
                            "{label} pins {} and {} cannot both hold",
                            prev.raw, pin.raw
                        ),
                    }),
                },
            }
        }
        owned.extend(by_product.into_values());
    }

    let mut pairs = Vec::new();
    let mut by_product: BTreeMap<String, Vec<&OwnedPin>> = BTreeMap::new();
    for pin in &owned {
        by_product.entry(pin.product.clone()).or_default().push(pin);
    }
    for (product, group) in &by_product {
        for i in 0..group.len() {
            for j in (i + 1)..group.len() {
                if !pins::ranges_overlap(&group[i].range, &group[j].range) {
                    pairs.push((
                        group[i].skill_index,
                        group[j].skill_index,
                        format!(
                            "{product} pins do not overlap: {} wants {}, {} wants {}",
                            group[i].skill, group[i].raw, group[j].skill, group[j].raw
                        ),
                    ));
                }
            }
        }
        if let Some(installed) = opts.harness.get(product) {
            for pin in group {
                if !pins::satisfies(installed, &pin.range) {
                    findings.push(Finding {
                        level: Level::Error,
                        code: "pin-drift",
                        message: format!(
                            "installed {product} {installed} is outside {} pin {}",
                            pin.skill, pin.raw
                        ),
                    });
                }
            }
        }
    }
    pairs
}

pub(crate) fn content_words(text: &str) -> Vec<String> {
    let mut words = Vec::new();
    let mut ascii = String::new();
    let flush_ascii = |ascii: &mut String, words: &mut Vec<String>| {
        if ascii.len() >= 2 && !is_stop(ascii.as_str()) {
            words.push(std::mem::take(ascii));
        } else {
            ascii.clear();
        }
    };
    for ch in text.chars() {
        if ch.is_ascii_alphanumeric() {
            ascii.push(ch.to_ascii_lowercase());
        } else if !ch.is_ascii() && !ch.is_whitespace() && ch.is_alphanumeric() {
            flush_ascii(&mut ascii, &mut words);
            let token = ch.to_string();
            if !is_stop(token.as_str()) {
                words.push(token);
            }
        } else {
            flush_ascii(&mut ascii, &mut words);
        }
    }
    flush_ascii(&mut ascii, &mut words);
    words
}

pub(crate) fn jaccard(a: &[String], b: &[String]) -> (f64, Vec<String>) {
    let left: BTreeSet<&str> = a.iter().map(String::as_str).collect();
    let right: BTreeSet<&str> = b.iter().map(String::as_str).collect();
    let shared: Vec<String> = left
        .intersection(&right)
        .map(|s| (*s).to_string())
        .collect();
    let union = left.union(&right).count();
    if union == 0 {
        return (0.0, shared);
    }
    (shared.len() as f64 / union as f64, shared)
}

fn is_stop(word: &str) -> bool {
    STOPWORDS.iter().any(|stop| *stop == word)
}

const STOPWORDS: &[&str] = &[
    "a", "an", "the", "and", "or", "to", "for", "of", "in", "on", "with", "when", "use", "used",
    "using", "user", "users", "this", "that", "from", "into", "by", "is", "are", "be", "as", "at",
    "it", "if", "do", "does", "skill", "skills", "agent", "agents", "you", "your", "they", "their",
    "not", "than", "then", "so", "can", "its", "per",
];

pub(crate) fn pair_label(left: &LoadedSkill, right: &LoadedSkill) -> (String, String) {
    if !left.name.is_empty() && left.name == right.name {
        (display_path(&left.path), display_path(&right.path))
    } else {
        (skill_label(left), skill_label(right))
    }
}

pub(crate) fn skill_label(skill: &LoadedSkill) -> String {
    if skill.name.is_empty() {
        display_path(&skill.path)
    } else {
        skill.name.clone()
    }
}

pub fn display_path(path: &Path) -> String {
    path.to_string_lossy().replace('\\', "/")
}

pub fn relative_path(cwd: &Path, path: &Path) -> String {
    path.strip_prefix(cwd)
        .unwrap_or(path)
        .to_string_lossy()
        .replace('\\', "/")
}

fn escape_toml(value: &str) -> String {
    value.replace('\\', "\\\\").replace('"', "\\\"")
}

fn unquote_toml(value: &str) -> String {
    let value = value.trim().trim_matches('"');
    value.replace("\\\"", "\"").replace("\\\\", "\\")
}

fn escape_json(value: &str) -> String {
    let mut out = String::new();
    for ch in value.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            c if c.is_control() => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out
}

// The smallest message size a DeepSeek Harness exec-host connection accepts.
// Discovery over such a connection answers with every skill file of a root, so
// a root above this budget is dropped as a whole.
const DSH_EXEC_HOST_MESSAGE_BYTES: usize = 64 * 1024;
const DSH_ENTRY_OVERHEAD_UNITS: usize = 128;

/// Whether DeepSeek Harness reads this root: a DSH or agents root, or a run pinned to dsh.
fn is_dsh_root(root: &Path, harness: &BTreeMap<String, Version>) -> bool {
    if harness.contains_key("dsh") {
        return true;
    }
    for user in [discover::dsh_user_root(), discover::agents_user_root()]
        .into_iter()
        .flatten()
    {
        if discover::same_path(root, &user) {
            return true;
        }
    }
    root.parent()
        .and_then(|parent| parent.file_name())
        .and_then(|name| name.to_str())
        .map(|name| name == ".dsh" || name == ".agents")
        .unwrap_or(false)
}

fn within(root: &Path, path: &Path) -> bool {
    let base = fs::canonicalize(root).unwrap_or_else(|_| root.to_path_buf());
    let target = fs::canonicalize(path).unwrap_or_else(|_| path.to_path_buf());
    target == base || target.starts_with(&base)
}

fn entry_directory(root: &Path, path: &Path) -> PathBuf {
    if path.file_name().and_then(|name| name.to_str()) == Some("SKILL.md") {
        path.parent().unwrap_or(root).to_path_buf()
    } else {
        root.to_path_buf()
    }
}

/// Warn when a DeepSeek Harness root would be dropped on an exec-host connection.
///
/// Discovery over an exec host answers with every skill file of a root in one
/// message. The smallest accepted message is 64 KiB, which leaves
/// (65536 - 4096) / 2 units for paths, contents and a per-entry overhead. Above
/// that the whole root fails, so no skill in it is offered.
pub fn dsh_exec_host_findings(
    roots: &[PathBuf],
    skills: &[LoadedSkill],
    harness: &BTreeMap<String, Version>,
) -> Vec<Finding> {
    let limit = (DSH_EXEC_HOST_MESSAGE_BYTES - 4096) / 2;
    let mut findings = Vec::new();
    for root in roots {
        if !is_dsh_root(root, harness) {
            continue;
        }
        let entries: Vec<&LoadedSkill> = skills
            .iter()
            .filter(|skill| within(root, &skill.path))
            .collect();
        if entries.is_empty() {
            continue;
        }
        let mut approx = 0usize;
        for skill in &entries {
            let size = fs::metadata(&skill.path)
                .map(|meta| meta.len() as usize)
                .unwrap_or(0);
            let locator = skill.path.to_string_lossy().chars().count();
            let directory = entry_directory(root, &skill.path)
                .to_string_lossy()
                .chars()
                .count();
            approx += size + locator * 2 + directory + DSH_ENTRY_OVERHEAD_UNITS;
        }
        if approx <= limit {
            continue;
        }
        let mut total = 0usize;
        let mut largest = (String::new(), 0usize);
        for skill in &entries {
            let content = fs::read_to_string(&skill.path).unwrap_or_default();
            let locator = skill.path.to_string_lossy().to_string();
            let directory = entry_directory(root, &skill.path)
                .to_string_lossy()
                .to_string();
            let resolved = fs::canonicalize(&skill.path)
                .unwrap_or_else(|_| skill.path.clone())
                .to_string_lossy()
                .chars()
                .count();
            let units = locator.chars().count()
                + directory.chars().count()
                + resolved
                + content.chars().count()
                + DSH_ENTRY_OVERHEAD_UNITS;
            total += units;
            if units > largest.1 {
                largest = (locator, units);
            }
        }
        if total > limit {
            findings.push(Finding {
                level: Level::Warning,
                code: "dsh-exec-host-limit",
                message: format!(
                    "{}: {total} units of skill content exceed the {limit}-unit discovery response limit; on a DeepSeek Harness exec-host connection with the minimum 64 KiB message size the whole root is dropped (largest: {})",
                    display_path(root),
                    largest.0
                ),
            });
        }
    }
    findings
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn token_estimate_counts_ascii_runs_and_cjk() {
        assert_eq!(estimate_tokens("abcd"), 1);
        assert_eq!(estimate_tokens("abcde"), 2);
        assert_eq!(estimate_tokens("你"), 1);
    }

    #[test]
    fn startup_budget_warns_when_metadata_is_large() {
        let skill = LoadedSkill {
            path: PathBuf::from("demo/demo/SKILL.md"),
            name: "demo".into(),
            description: "x".repeat(80),
            compatibility: None,
            metadata: BTreeMap::new(),
            allowed_tools: Vec::new(),
            body: String::new(),
            sha256: String::new(),
            parse_errors: Vec::new(),
            parse_warnings: Vec::new(),
            dsh_ignored: Vec::new(),
        };
        let mut opts = Options::default();
        opts.startup_budget = 1;
        let report = analyze(std::slice::from_ref(&skill), &opts);
        assert!(report.findings.iter().any(|f| f.code == "startup-budget"));
    }

    #[test]
    fn json_graph_nodes_match_edge_indices() {
        let cwd = Path::new("/repo");
        let make = |name: &str, compatibility: &str, body: String| LoadedSkill {
            path: cwd.join(name).join(name).join("SKILL.md"),
            name: name.into(),
            description: format!("use {name} for a distinct job"),
            compatibility: Some(compatibility.into()),
            metadata: BTreeMap::new(),
            allowed_tools: Vec::new(),
            body,
            sha256: format!("sha-{name}"),
            parse_errors: Vec::new(),
            parse_warnings: Vec::new(),
            dsh_ignored: Vec::new(),
        };
        let skills = vec![
            make("aaa", "opencode >=2", "short".into()),
            make("bbb", "opencode <2", "a much longer body ".repeat(20)),
        ];
        let report = analyze(&skills, &Options::default());
        assert_eq!(report.skills[0].name, "bbb", "summaries sort by body size");
        let payload = to_json(&report);
        let nodes_at = payload.find("\"nodes\": [").expect("graph nodes in json");
        let nodes = &payload[nodes_at..];
        let aaa = nodes.find("\"index\": 0, \"name\": \"aaa\"").expect("aaa node");
        let bbb = nodes.find("\"index\": 1, \"name\": \"bbb\"").expect("bbb node");
        assert!(aaa < bbb, "nodes keep discovery order: {nodes}");
        let edge = report
            .graph
            .edges
            .iter()
            .find(|e| e.kind == "pin-conflict")
            .expect("pin conflict edge");
        assert_eq!((edge.left, edge.right), (0, 1));
        let edges_part = &payload[..nodes_at];
        assert!(edges_part.contains("\"left\": 0, \"right\": 1"), "{edges_part}");
    }

    #[test]
    fn cache_order_warns_when_a_middle_skill_changes() {
        let cwd = Path::new("/repo");
        let skills: Vec<LoadedSkill> = ["aaa", "bbb", "ccc"]
            .into_iter()
            .map(|name| LoadedSkill {
                path: cwd.join(name).join(name).join("SKILL.md"),
                name: name.into(),
                description: format!("use {name} for a distinct job"),
                compatibility: None,
                metadata: BTreeMap::new(),
                allowed_tools: Vec::new(),
                body: String::new(),
                sha256: format!("sha-{name}"),
                parse_errors: Vec::new(),
                parse_warnings: Vec::new(),
                dsh_ignored: Vec::new(),
            })
            .collect();
        let report = analyze(&skills, &Options::default());
        let mut lock: Vec<LockEntry> = ["aaa", "bbb", "ccc"]
            .into_iter()
            .map(|name| LockEntry {
                name: name.into(),
                path: format!("{name}/{name}/SKILL.md"),
                sha256: format!("sha-{name}"),
            })
            .collect();
        lock[1].sha256 = "sha-bbb-edited".into();
        let cache = cache_prefix(cwd, &report, &lock);
        let finding = cache.finding.expect("middle edit strands ccc");
        assert_eq!(finding.code, "cache-order");
        assert!(finding.message.contains("ccc"), "{}", finding.message);
        assert!(cache.hit_tokens < cache.total_tokens);
    }

    #[test]
    fn lock_v2_roundtrips_meta_and_keeps_entries_clean() {
        let dir = std::env::temp_dir().join(format!("skillock-lock-v2-test-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        let cwd = dir.join("repo");
        let skill = LoadedSkill {
            path: cwd.join("aaa").join("SKILL.md"),
            name: "aaa".into(),
            description: "use aaa for a distinct job".into(),
            compatibility: None,
            metadata: BTreeMap::new(),
            allowed_tools: Vec::new(),
            body: "body".into(),
            sha256: "sha-aaa".into(),
            parse_errors: Vec::new(),
            parse_warnings: Vec::new(),
            dsh_ignored: Vec::new(),
        };
        let mut opts = Options::default();
        opts.harness
            .insert("opencode".into(), Version::parse("2.0.1").unwrap());
        opts.startup_budget = 321;
        opts.body_budget = 654;
        let report = analyze(std::slice::from_ref(&skill), &opts);
        let lockfile = cwd.join("SKILLOCK.toml");
        write_lock(&lockfile, &cwd, &report).unwrap();
        let text = fs::read_to_string(&lockfile).unwrap();
        assert!(text.contains("version = 2"), "{text}");
        assert!(text.contains("startup_budget = 321"), "{text}");
        assert!(text.contains("body_budget = 654"), "{text}");
        assert!(text.contains("[harness]"), "{text}");
        assert!(text.contains("opencode = \"2.0.1\""), "{text}");
        let entries = read_lock(&lockfile).unwrap();
        assert_eq!(entries.len(), 1);
        assert_eq!(entries[0].name, "aaa");
        let meta = read_lock_meta(&lockfile).unwrap();
        assert_eq!(meta.version, 2);
        assert_eq!(meta.tokenizer, "budget");
        assert_eq!(meta.startup_budget, 321);
        assert_eq!(meta.body_budget, 654);
        assert_eq!(
            meta.harness.get("opencode").map(|v| v.to_string()),
            Some("2.0.1".to_string())
        );
        let _ = fs::remove_dir_all(&dir);
    }
}

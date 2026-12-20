//! Conflict graph over installed skills.

use crate::{content_words, display_path, jaccard, pair_label, skill_label, LoadedSkill};
use std::collections::BTreeSet;

#[derive(Clone, Debug)]
pub struct Edge {
    pub kind: &'static str,
    pub hard: bool,
    pub left: usize,
    pub right: usize,
    pub reason: String,
    pub id: String,
}

impl Edge {
    fn new(kind: &'static str, hard: bool, left: usize, right: usize, reason: String) -> Self {
        let (a, b) = if left < right { (left, right) } else { (right, left) };
        Self {
            kind,
            hard,
            left,
            right,
            reason,
            id: format!("{kind}:{a}↔{b}"),
        }
    }
}

#[derive(Clone, Debug)]
pub struct Node {
    pub index: usize,
    pub name: String,
    pub path: String,
}

#[derive(Clone, Debug, Default)]
pub struct Graph {
    pub edges: Vec<Edge>,
    pub nodes: Vec<Node>,
}

impl Graph {
    pub fn hard_count(&self) -> usize {
        self.edges.iter().filter(|e| e.hard).count()
    }

    pub fn soft_count(&self) -> usize {
        self.edges.len() - self.hard_count()
    }
}

pub fn build_graph(skills: &[LoadedSkill], pin_pairs: &[(usize, usize, String)]) -> Graph {
    let mut edges = Vec::new();
    let mut seen: BTreeSet<(String, usize, usize, String)> = BTreeSet::new();

    let mut add = |edge: Edge| {
        let key = (
            edge.kind.to_string(),
            edge.left.min(edge.right),
            edge.left.max(edge.right),
            edge.reason.clone(),
        );
        if seen.insert(key) {
            edges.push(edge);
        }
    };

    for i in 0..skills.len() {
        for j in (i + 1)..skills.len() {
            trigger_overlap(skills, i, j, &mut add);
            instruction_conflict(skills, i, j, &mut add);
            tool_clash(skills, i, j, &mut add);
            path_conflict(skills, i, j, &mut add);
        }
    }
    for (i, j, reason) in pin_pairs {
        add(Edge::new("pin-conflict", true, *i, *j, reason.clone()));
    }

    edges.sort_by(|a, b| {
        (if a.hard { 0 } else { 1 })
            .cmp(&(if b.hard { 0 } else { 1 }))
            .then(a.kind.cmp(b.kind))
            .then(a.id.cmp(&b.id))
            .then(a.reason.cmp(&b.reason))
    });
    let nodes = skills
        .iter()
        .enumerate()
        .map(|(index, skill)| Node {
            index,
            name: skill.name.clone(),
            path: display_path(&skill.path),
        })
        .collect();
    Graph { edges, nodes }
}

fn trigger_overlap(skills: &[LoadedSkill], i: usize, j: usize, add: &mut dyn FnMut(Edge)) {
    let left = &skills[i];
    let right = &skills[j];
    let text_i = format!("{} {}", left.name, left.description);
    let text_j = format!("{} {}", right.name, right.description);
    let words_i = content_words(&text_i);
    let words_j = content_words(&text_j);
    if words_i.len() < 6 || words_j.len() < 6 {
        return;
    }
    let (score, shared) = jaccard(&words_i, &words_j);
    if shared.len() >= 4 && score >= 0.5 {
        let (a, b) = pair_label(left, right);
        add(Edge::new(
            "trigger-overlap",
            false,
            i,
            j,
            format!(
                "{a} and {b} may activate on the same request (shared: {})",
                shared.into_iter().take(8).collect::<Vec<_>>().join(", ")
            ),
        ));
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Polarity {
    Require,
    Forbid,
}

fn polarity(sentence: &str) -> Option<Polarity> {
    let lower = sentence.to_ascii_lowercase();
    let forbid_en = lower.contains("must not")
        || lower.contains("do not")
        || lower.contains("don't")
        || lower.contains("never");
    let require_en = (lower.contains("always") || lower.contains("must")) && !lower.contains("must not");
    let forbid_zh = sentence.contains("禁止")
        || sentence.contains("不要")
        || sentence.contains("绝不")
        || sentence.contains("切勿");
    let require_zh = sentence.contains("必须")
        || sentence.contains("永远")
        || sentence.contains("务必")
        || sentence.contains("应当");
    let forbid = forbid_en || forbid_zh;
    let require = require_en || require_zh;
    match (require, forbid) {
        (true, false) => Some(Polarity::Require),
        (false, true) => Some(Polarity::Forbid),
        _ => None,
    }
}

fn sentences(body: &str) -> Vec<&str> {
    let mut out = Vec::new();
    let mut start = 0;
    for (i, ch) in body.char_indices() {
        if matches!(ch, '.' | '!' | '?' | '\n' | '。' | '！' | '？') {
            let sentence = body[start..i].trim();
            if !sentence.is_empty() {
                out.push(sentence);
            }
            start = i + ch.len_utf8();
        }
    }
    let tail = body[start..].trim();
    if !tail.is_empty() {
        out.push(tail);
    }
    out
}

fn instruction_conflict(skills: &[LoadedSkill], i: usize, j: usize, add: &mut dyn FnMut(Edge)) {
    struct Line {
        skill: usize,
        polarity: Polarity,
        words: Vec<String>,
        text: String,
    }
    let mut lines = Vec::new();
    for index in [i, j] {
        for sentence in sentences(&skills[index].body) {
            let Some(polarity) = polarity(sentence) else {
                continue;
            };
            let words = content_words(sentence);
            if words.len() < 3 {
                continue;
            }
            lines.push(Line {
                skill: index,
                polarity,
                words,
                text: sentence.chars().take(120).collect(),
            });
        }
    }
    for a in 0..lines.len() {
        for b in (a + 1)..lines.len() {
            if lines[a].skill == lines[b].skill || lines[a].polarity == lines[b].polarity {
                continue;
            }
            let pair = [lines[a].skill, lines[b].skill];
            if !(pair.contains(&i) && pair.contains(&j)) {
                continue;
            }
            let (score, shared) = jaccard(&lines[a].words, &lines[b].words);
            if shared.len() >= 3 && score >= 0.6 {
                add(Edge::new(
                    "instruction-conflict",
                    false,
                    i,
                    j,
                    format!(
                        "{} says \"{}\", {} says \"{}\"",
                        skill_label(&skills[lines[a].skill]),
                        lines[a].text,
                        skill_label(&skills[lines[b].skill]),
                        lines[b].text
                    ),
                ));
            }
        }
    }
}

fn tool_families(tools: &[String]) -> BTreeSet<&'static str> {
    let mut found = BTreeSet::new();
    for tool in tools {
        let raw = tool.trim().to_ascii_lowercase();
        let key: String = raw.chars().filter(|c| *c != '-' && *c != '_').collect();
        let checks: &[(&str, &[&str])] = &[
            ("shell", &["bash", "shell", "terminal", "exec"]),
            ("write", &["write", "edit", "applypatch", "strreplace", "create"]),
            ("readonly", &["readonly", "read", "grep", "glob", "search"]),
        ];
        // Map Read -> readonly family via "read" member; Grep via grep.
        for (family, members) in checks {
            for member in *members {
                let m: String = member.chars().filter(|c| *c != '-' && *c != '_').collect();
                if key == m || raw == *member {
                    found.insert(*family);
                }
            }
        }
        // Explicit Read tool
        if raw == "read" || key == "read" {
            found.insert("readonly");
        }
    }
    found
}

fn tool_clash(skills: &[LoadedSkill], i: usize, j: usize, add: &mut dyn FnMut(Edge)) {
    let left = tool_families(&skills[i].allowed_tools);
    let right = tool_families(&skills[j].allowed_tools);
    if left.is_empty() || right.is_empty() {
        return;
    }
    let clashes = [("shell", "readonly"), ("write", "readonly")];
    for (a, b) in clashes {
        if (left.contains(a) && right.contains(b)) || (left.contains(b) && right.contains(a)) {
            let (la, lb) = pair_label(&skills[i], &skills[j]);
            add(Edge::new(
                "tool-clash",
                false,
                i,
                j,
                format!("{la} allows {a} tools while {lb} allows {b} tools"),
            ));
        }
    }
}

fn path_intents(body: &str) -> BTreeSet<&'static str> {
    let lower = body.to_ascii_lowercase();
    let mut found = BTreeSet::new();
    let table: &[(&[&str], &str)] = &[
        (&["force push", "git push --force", "git push -f"], "force-push"),
        (
            &["never force push", "do not force push", "don't force push", "禁止 force push"],
            "no-force-push",
        ),
        (
            &["always commit", "must commit", "git commit", "提交到当前分支"],
            "commit",
        ),
        (
            &["never commit", "do not commit", "don't commit", "不要提交", "禁止提交"],
            "no-commit",
        ),
        (&["delete lock", "remove lock", "rm lock", "删除 lock"], "delete-lock"),
        (
            &["keep lock", "do not delete lock", "don't delete lock", "保留 lock"],
            "keep-lock",
        ),
    ];
    for (phrases, intent) in table {
        for phrase in *phrases {
            let hit = if phrase.is_ascii() {
                lower.contains(phrase)
            } else {
                body.contains(phrase)
            };
            if hit {
                found.insert(*intent);
                break;
            }
        }
    }
    found
}

fn path_conflict(skills: &[LoadedSkill], i: usize, j: usize, add: &mut dyn FnMut(Edge)) {
    let left = path_intents(&skills[i].body);
    let right = path_intents(&skills[j].body);
    let opposites = [
        ("force-push", "no-force-push"),
        ("commit", "no-commit"),
        ("delete-lock", "keep-lock"),
    ];
    for (a, b) in opposites {
        if (left.contains(a) && right.contains(b)) || (left.contains(b) && right.contains(a)) {
            let (la, lb) = pair_label(&skills[i], &skills[j]);
            add(Edge::new(
                "path-conflict",
                false,
                i,
                j,
                format!("{la} and {lb} give opposite path intents ({a} vs {b})"),
            ));
        }
    }
}

//! A YAML subset large enough for Agent Skills frontmatter.
//!
//! Recognized fields: `name`, `description`, `license`, `compatibility`,
//! `metadata`, `allowed-tools`. Unknown keys are skipped. Lists under
//! `metadata` are flattened and reported, because the spec wants strings.

use std::collections::BTreeMap;

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Frontmatter {
    pub name: Option<String>,
    pub description: Option<String>,
    pub license: Option<String>,
    pub compatibility: Option<String>,
    pub allowed_tools: Vec<String>,
    pub metadata: BTreeMap<String, String>,
    pub body: String,
    pub errors: Vec<String>,
    pub warnings: Vec<String>,
    /// Why DeepSeek Harness would ignore this file altogether.
    pub dsh_ignored: Vec<String>,
}

// DeepSeek Harness ignores a whole skill file when its frontmatter uses one of
// these legacy invocation fields, or gives a current one a non-boolean value.
const DSH_LEGACY_INVOCATION_KEYS: &[&str] =
    &["disableModelInvocation", "modelInvocable", "userInvocable"];
const DSH_INVOCATION_KEYS: &[&str] = &["disable-model-invocation", "user-invocable"];

/// The values DeepSeek Harness accepts for its invocation booleans.
fn dsh_boolean(value: &str) -> bool {
    matches!(
        unquote(value).trim().to_ascii_lowercase().as_str(),
        "true" | "false" | "1" | "0" | "yes" | "no" | "on" | "off"
    )
}

pub fn parse_document(raw: &str) -> Result<Frontmatter, String> {
    let framing = dsh_framing(raw);
    let (front, body) = split_frontmatter(raw)?;
    let mut doc = parse_frontmatter(front);
    doc.body = body.trim().to_string();
    if !framing.is_empty() {
        let mut combined = framing;
        combined.extend(doc.dsh_ignored);
        doc.dsh_ignored = combined;
    }
    Ok(doc)
}

/// DeepSeek Harness needs `---` on the very first line of the file.
fn dsh_framing(raw: &str) -> Vec<String> {
    if raw.starts_with('\u{feff}') {
        return vec!["a byte-order mark before `---` makes DeepSeek Harness skip the file".into()];
    }
    if raw.starts_with(['\n', '\r']) {
        return vec!["a blank line before `---` makes DeepSeek Harness skip the file".into()];
    }
    Vec::new()
}

fn split_frontmatter(raw: &str) -> Result<(&str, &str), String> {
    let raw = raw.strip_prefix('\u{feff}').unwrap_or(raw);
    let raw = raw.trim_start_matches(['\n', '\r']);
    if !raw.starts_with("---") {
        return Err("missing opening ---".into());
    }
    let rest = &raw[3..];
    let rest = rest.strip_prefix('\r').unwrap_or(rest);
    let rest = rest
        .strip_prefix('\n')
        .ok_or("missing newline after opening ---")?;
    let mut offset = 0;
    for line in rest.split_inclusive('\n') {
        let trimmed = line.trim_end_matches(['\n', '\r']);
        if trimmed == "---" {
            return Ok((&rest[..offset], &rest[offset + line.len()..]));
        }
        offset += line.len();
    }
    Err("unclosed frontmatter".into())
}

fn parse_frontmatter(front: &str) -> Frontmatter {
    let lines: Vec<&str> = front
        .split('\n')
        .map(|line| line.trim_end_matches('\r'))
        .collect();
    let mut doc = Frontmatter {
        name: None,
        description: None,
        license: None,
        compatibility: None,
        allowed_tools: Vec::new(),
        metadata: BTreeMap::new(),
        body: String::new(),
        errors: Vec::new(),
        warnings: Vec::new(),
        dsh_ignored: Vec::new(),
    };
    let mut seen = BTreeMap::<String, ()>::new();
    let mut i = 0;
    while i < lines.len() {
        let line = lines[i];
        if line.trim().is_empty() {
            i += 1;
            continue;
        }
        if line.starts_with(' ') || line.starts_with('\t') {
            doc.errors
                .push(format!("unexpected indent in frontmatter: {line}"));
            i += 1;
            continue;
        }
        let Some((key, value)) = split_key(line) else {
            doc.errors.push(format!("expected key: value, got {line}"));
            i += 1;
            continue;
        };
        if seen.insert(key.clone(), ()).is_some() {
            doc.errors.push(format!("duplicate field `{key}`"));
        }
        if DSH_LEGACY_INVOCATION_KEYS.contains(&key.as_str()) {
            doc.dsh_ignored.push(format!(
                "frontmatter field `{key}` is unsupported; use `disable-model-invocation` or `user-invocable`"
            ));
        } else if DSH_INVOCATION_KEYS.contains(&key.as_str()) && !dsh_boolean(&value) {
            doc.dsh_ignored
                .push(format!("frontmatter field `{key}` must be a boolean"));
        }
        if is_block_indicator(&value) {
            let fold = value.starts_with('>');
            let (text, next) = read_block(&lines, i + 1, fold);
            assign(&mut doc, &key, &text);
            i = next;
            continue;
        }
        if value.is_empty() {
            if key == "metadata" {
                let (map, next, warnings) = read_metadata(&lines, i + 1);
                doc.warnings.extend(warnings);
                doc.metadata.extend(map);
                i = next;
            } else {
                i = skip_nested(&lines, i + 1, 0);
            }
            continue;
        }
        let (text, next) = read_plain_continuation(&lines, i + 1, &unquote(&value));
        assign(&mut doc, &key, &text);
        i = next;
    }
    doc.dsh_ignored.extend(yaml_notes(&lines));
    doc
}

/// Plain YAML scalars may continue on indented lines. Those lines fold into
/// the first line with spaces, which is how many SKILL.md descriptions are written.
fn read_plain_continuation(lines: &[&str], start: usize, first: &str) -> (String, usize) {
    let mut text = first.to_string();
    let mut i = start;
    while i < lines.len() {
        let line = lines[i];
        if line.is_empty() || !(line.starts_with(' ') || line.starts_with('\t')) {
            break;
        }
        let trimmed = line.trim();
        if !trimmed.is_empty() {
            if !text.is_empty() && !text.ends_with(' ') {
                text.push(' ');
            }
            text.push_str(trimmed);
        }
        i += 1;
    }
    (text, i)
}

fn assign(doc: &mut Frontmatter, key: &str, value: &str) {
    match key {
        "name" => doc.name = Some(value.trim().to_string()),
        "description" => doc.description = Some(value.trim().to_string()),
        "license" => doc.license = Some(value.trim().to_string()),
        "compatibility" => doc.compatibility = Some(value.trim().to_string()),
        "allowed-tools" => {
            doc.allowed_tools = value.split_whitespace().map(|s| s.to_string()).collect();
        }
        "metadata" => {
            doc.warnings
                .push("metadata must be a map of strings, not a scalar".into());
        }
        _ => {}
    }
}

fn is_block_indicator(value: &str) -> bool {
    matches!(value, ">" | ">-" | ">+" | "|" | "|-" | "|+")
}

fn read_block(lines: &[&str], start: usize, fold: bool) -> (String, usize) {
    let mut i = start;
    let mut collected = Vec::new();
    while i < lines.len() {
        let line = lines[i];
        if line.is_empty() {
            collected.push(String::new());
            i += 1;
            continue;
        }
        if !(line.starts_with(' ') || line.starts_with('\t')) {
            break;
        }
        collected.push(line.trim().to_string());
        i += 1;
    }
    while collected.last().is_some_and(|line| line.is_empty()) {
        collected.pop();
    }
    let text = if fold {
        let mut out = String::new();
        for line in collected {
            if line.is_empty() {
                if !out.is_empty() && !out.ends_with('\n') {
                    out.push('\n');
                }
            } else if out.is_empty() || out.ends_with('\n') {
                out.push_str(&line);
            } else {
                out.push(' ');
                out.push_str(&line);
            }
        }
        out
    } else {
        collected.join("\n")
    };
    (text, i)
}

fn read_metadata(lines: &[&str], start: usize) -> (BTreeMap<String, String>, usize, Vec<String>) {
    let mut map = BTreeMap::new();
    let mut warnings = Vec::new();
    let mut i = start;
    while i < lines.len() {
        let line = lines[i];
        if line.trim().is_empty() {
            i += 1;
            continue;
        }
        let indent = indent_of(line);
        if indent == 0 {
            break;
        }
        let trimmed = line.trim();
        if trimmed.starts_with("- ") {
            warnings.push("skipped a list item directly under metadata".into());
            i += 1;
            continue;
        }
        let Some((key, value)) = split_key(trimmed) else {
            warnings.push(format!("skipped metadata line `{trimmed}`"));
            i += 1;
            continue;
        };
        if value.is_empty() {
            let (flat, next) = flatten_nested(lines, i + 1, indent);
            warnings.push(format!(
                "metadata.{key} is not a string; flattened to `{flat}`"
            ));
            map.insert(key, flat);
            i = next;
        } else {
            map.insert(key, unquote(&value));
            i += 1;
        }
    }
    (map, i, warnings)
}

fn flatten_nested(lines: &[&str], start: usize, parent_indent: usize) -> (String, usize) {
    let mut parts = Vec::new();
    let mut i = start;
    while i < lines.len() {
        let line = lines[i];
        if line.trim().is_empty() {
            i += 1;
            continue;
        }
        if indent_of(line) <= parent_indent {
            break;
        }
        let trimmed = line.trim();
        if let Some(item) = trimmed.strip_prefix("- ") {
            parts.push(unquote(item.trim()));
        } else if let Some((_, value)) = split_key(trimmed) {
            if !value.is_empty() {
                parts.push(unquote(&value));
            }
        }
        i += 1;
    }
    (parts.join(","), i)
}

fn skip_nested(lines: &[&str], start: usize, parent_indent: usize) -> usize {
    let mut i = start;
    while i < lines.len() {
        let line = lines[i];
        if line.trim().is_empty() {
            i += 1;
            continue;
        }
        if indent_of(line) <= parent_indent {
            break;
        }
        i += 1;
    }
    i
}

fn indent_of(line: &str) -> usize {
    line.chars().take_while(|c| *c == ' ' || *c == '\t').count()
}

fn split_key(line: &str) -> Option<(String, String)> {
    let (key, value) = line.split_once(':')?;
    let key = key.trim();
    if key.is_empty() || key.contains(' ') {
        return None;
    }
    Some((key.to_string(), value.trim().to_string()))
}

fn unquote(value: &str) -> String {
    let value = value.trim();
    if value.len() >= 2 && value.starts_with('"') && value.ends_with('"') {
        let inner = &value[1..value.len() - 1];
        let mut out = String::new();
        let mut chars = inner.chars();
        while let Some(c) = chars.next() {
            if c == '\\' {
                match chars.next() {
                    Some('n') => out.push('\n'),
                    Some('t') => out.push('\t'),
                    Some(other) => out.push(other),
                    None => out.push('\\'),
                }
            } else {
                out.push(c);
            }
        }
        return out;
    }
    if value.len() >= 2 && value.starts_with('\'') && value.ends_with('\'') {
        return value[1..value.len() - 1].replace("''", "'");
    }
    value.to_string()
}

// DeepSeek Harness parses frontmatter with a real YAML parser and drops the
// whole skill on any syntax error. Skillock reads a YAML subset, so these
// checks name the constructs that make the two disagree.
const YAML_PLAIN_INDICATORS: &[char] = &['@', '%', '`', ',', ']', '}', '*'];
const YAML_PLAIN_PAIRS: &[char] = &['-', '?', ':'];

/// Frontmatter constructs DeepSeek Harness's YAML parser rejects.
fn yaml_notes(lines: &[&str]) -> Vec<String> {
    let mut notes = Vec::new();
    for line in lines {
        let indent: String = line
            .chars()
            .take_while(|c| *c == ' ' || *c == '\t')
            .collect();
        if indent.contains('\t') {
            notes.push("frontmatter indentation uses a tab, which YAML does not allow".into());
            break;
        }
    }
    let mut i = 0;
    while i < lines.len() {
        let line = lines[i];
        if line.trim().is_empty() || line.starts_with([' ', '\t']) {
            i += 1;
            continue;
        }
        let Some((_key, value)) = split_key(line) else {
            i += 1;
            continue;
        };
        let (chunk, next) = yaml_chunk(lines, i + 1, &value);
        i = next;
        if value.starts_with('|') || value.starts_with('>') {
            if let Some(bad) = yaml_block_header(&value) {
                notes.push(bad);
            }
            continue;
        }
        if !value.is_empty() {
            notes.extend(yaml_scalar_notes(&chunk));
        }
    }
    notes
}

/// The value with its indented continuation lines, and the next line.
fn yaml_chunk(lines: &[&str], start: usize, value: &str) -> (Vec<String>, usize) {
    let mut chunk = vec![value.to_string()];
    let mut i = start;
    while i < lines.len() {
        let line = lines[i];
        if line.trim().is_empty() {
            chunk.push(String::new());
            i += 1;
            continue;
        }
        if !line.starts_with([' ', '\t']) {
            break;
        }
        chunk.push(line.trim().to_string());
        i += 1;
    }
    while chunk.last().is_some_and(|line| line.is_empty()) {
        chunk.pop();
    }
    (chunk, i)
}

fn yaml_block_header(value: &str) -> Option<String> {
    let mut rest = &value[1..];
    if rest.starts_with(['+', '-']) {
        rest = &rest[1..];
    }
    while rest.starts_with(|c: char| c.is_ascii_digit()) {
        rest = &rest[1..];
    }
    let rest = rest.trim();
    if !rest.is_empty() && !rest.starts_with('#') {
        return Some(format!("block scalar header `{value}` has extra characters"));
    }
    None
}

fn yaml_scalar_notes(chunk: &[String]) -> Vec<String> {
    let first = chunk.first().map(String::as_str).unwrap_or("");
    let mut chars = first.chars();
    let head = chars.next();
    let second = chars.next();
    match head {
        Some('#') => {
            return vec!["an unquoted `#` starts a YAML comment, so the field is empty".into()]
        }
        Some('"') | Some('\'') => return yaml_quoted_notes(chunk),
        Some('[') | Some('{') => return yaml_flow_notes(chunk),
        Some(c) if YAML_PLAIN_INDICATORS.contains(&c) => {
            return vec![format!("an unquoted value cannot start with `{c}` in YAML")]
        }
        Some(c)
            if YAML_PLAIN_PAIRS.contains(&c)
                && (second.is_none() || matches!(second, Some(' ') | Some('\t'))) =>
        {
            return vec![format!("an unquoted value cannot start with `{c}` in YAML")]
        }
        _ => {}
    }
    for piece in chunk {
        let text = strip_yaml_comment(piece);
        let text = text.trim_end();
        if text.is_empty() {
            continue;
        }
        if text.ends_with(':') || text.contains(": ") || text.contains(":\t") {
            return vec!["an unquoted `:` followed by a space starts a nested mapping in YAML".into()];
        }
    }
    Vec::new()
}

fn strip_yaml_comment(text: &str) -> String {
    if text.starts_with('#') {
        return String::new();
    }
    let chars: Vec<char> = text.chars().collect();
    for i in 1..chars.len() {
        if chars[i] == '#' && matches!(chars[i - 1], ' ' | '\t') {
            return chars[..i].iter().collect();
        }
    }
    text.to_string()
}

fn yaml_closing_quote(chars: &[char], quote: char) -> Option<usize> {
    let mut i = 1;
    while i < chars.len() {
        let ch = chars[i];
        if quote == '"' && ch == '\\' {
            i += 2;
            continue;
        }
        if ch == quote {
            if quote == '\'' && i + 1 < chars.len() && chars[i + 1] == '\'' {
                i += 2;
                continue;
            }
            return Some(i);
        }
        i += 1;
    }
    None
}

fn yaml_quoted_notes(chunk: &[String]) -> Vec<String> {
    let joined = chunk.join("\n");
    let chars: Vec<char> = joined.chars().collect();
    let quote = chars[0];
    let Some(end) = yaml_closing_quote(&chars, quote) else {
        return vec!["the quoted value never closes".into()];
    };
    let tail: String = chars[end + 1..].iter().collect();
    for line in tail.split('\n') {
        let stripped = strip_yaml_comment(line.trim());
        if !stripped.trim().is_empty() {
            return vec!["text after the closing quote".into()];
        }
    }
    Vec::new()
}

fn yaml_flow_notes(chunk: &[String]) -> Vec<String> {
    let joined = chunk.join("\n");
    let chars: Vec<char> = joined.chars().collect();
    let mut depth = 0i32;
    let mut quote: Option<char> = None;
    let mut i = 0;
    while i < chars.len() {
        let ch = chars[i];
        if let Some(q) = quote {
            if q == '"' && ch == '\\' {
                i += 2;
                continue;
            }
            if ch == q {
                if q == '\'' && i + 1 < chars.len() && chars[i + 1] == '\'' {
                    i += 2;
                    continue;
                }
                quote = None;
            }
            i += 1;
            continue;
        }
        if ch == '"' || ch == '\'' {
            quote = Some(ch);
            i += 1;
            continue;
        }
        if ch == '[' || ch == '{' {
            depth += 1;
        } else if ch == ']' || ch == '}' {
            depth -= 1;
            if depth == 0 {
                let tail: String = chars[i + 1..].iter().collect();
                for line in tail.split('\n') {
                    let stripped = strip_yaml_comment(line.trim());
                    if !stripped.trim().is_empty() {
                        return vec!["text after the closing bracket".into()];
                    }
                }
                return Vec::new();
            }
        }
        i += 1;
    }
    vec!["the flow collection never closes".into()]
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn folded_description_and_metadata() {
        let raw = "---\nname: canvas\ndescription: >-\n  Line one\n  line two.\nmetadata:\n  author: me\n  version: \"1.0\"\n---\n\nBody here.\n";
        let doc = parse_document(raw).unwrap();
        assert_eq!(doc.name.as_deref(), Some("canvas"));
        assert_eq!(doc.description.as_deref(), Some("Line one line two."));
        assert_eq!(doc.metadata.get("author").map(String::as_str), Some("me"));
        assert_eq!(doc.metadata.get("version").map(String::as_str), Some("1.0"));
        assert_eq!(doc.body, "Body here.");
    }

    #[test]
    fn plain_description_continues_on_indented_lines() {
        let raw = "---\nname: backtest\ndescription: Use when an agent needs a backtest\n  protocol with fees and a benchmark.\nquantSkills:\n  project_type: skill\n---\n\nBody.\n";
        let doc = parse_document(raw).unwrap();
        assert!(doc.errors.is_empty(), "{:?}", doc.errors);
        assert_eq!(
            doc.description.as_deref(),
            Some("Use when an agent needs a backtest protocol with fees and a benchmark.")
        );
        assert_eq!(doc.body, "Body.");
    }
}

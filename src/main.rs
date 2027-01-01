#![forbid(unsafe_code)]

use std::collections::BTreeMap;
use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::ExitCode;

use skillock::{
    analyze, cache_prefix, canonical_product, diff_lock, discover, display_path,
    dsh_exec_host_findings, fix_document, load_skill, local_roots, read_lock, read_lock_meta,
    render, to_fix_json, to_json, user_roots, write_lock, Level, Options, Version,
};

struct Cli {
    strict: bool,
    json: bool,
    write: bool,
    fix_write: bool,
    read_existing: bool,
    user: bool,
    lockfile: PathBuf,
    options: Options,
    paths: Vec<PathBuf>,
    explicit_harness: bool,
    explicit_startup_budget: bool,
    explicit_body_budget: bool,
}

fn main() -> ExitCode {
    let args: Vec<String> = env::args().skip(1).collect();
    if args
        .iter()
        .any(|arg| arg == "-h" || arg == "--help" || arg == "help")
    {
        print_help();
        return ExitCode::SUCCESS;
    }
    let (command, rest) = match args.first().map(String::as_str) {
        Some("check") => ("check", &args[1..]),
        Some("lock") => ("lock", &args[1..]),
        Some("fix") => ("fix", &args[1..]),
        _ => ("check", args.as_slice()),
    };
    let cwd = env::current_dir().unwrap_or_else(|_| PathBuf::from("."));
    match parse_args(&cwd, rest) {
        Ok(mut cli) => {
            if command == "fix" {
                return run_fix(&cwd, &cli);
            }
            if command == "lock" {
                cli.write = true;
            }
            if cli.read_existing && cli.lockfile.is_file() {
                match read_lock_meta(&cli.lockfile) {
                    Ok(meta) => {
                        if !cli.explicit_startup_budget {
                            cli.options.startup_budget = meta.startup_budget;
                        }
                        if !cli.explicit_body_budget {
                            cli.options.body_budget = meta.body_budget;
                        }
                        let mut merged = meta.harness;
                        for (product, version) in cli.options.harness {
                            merged.insert(product, version);
                        }
                        cli.options.harness = merged;
                    }
                    Err(err) => {
                        eprintln!("skillock: could not read {}: {err}", cli.lockfile.display());
                        return ExitCode::from(2);
                    }
                }
            }
            run(&cwd, &cli)
        }
        Err(err) => {
            eprintln!("skillock: {err}");
            eprintln!("run `skillock --help` for usage");
            ExitCode::from(2)
        }
    }
}

fn parse_args(cwd: &Path, args: &[String]) -> Result<Cli, String> {
    let mut cli = Cli {
        strict: false,
        json: false,
        write: false,
        fix_write: false,
        read_existing: true,
        user: false,
        lockfile: cwd.join("SKILLOCK.toml"),
        options: Options::default(),
        paths: Vec::new(),
        explicit_harness: false,
        explicit_startup_budget: false,
        explicit_body_budget: false,
    };
    let mut i = 0;
    while i < args.len() {
        let arg = &args[i];
        match arg.as_str() {
            "--strict" => cli.strict = true,
            "--json" => cli.json = true,
            "--lock" => cli.write = true,
            "--write" => cli.fix_write = true,
            "--no-lock" => cli.read_existing = false,
            "--user" => cli.user = true,
            "--budget" | "--body-budget" | "--harness" | "--lockfile" => {
                let value = args
                    .get(i + 1)
                    .ok_or_else(|| format!("{arg} needs a value"))?;
                match arg.as_str() {
                    "--budget" => {
                        cli.options.startup_budget = parse_usize(value, "--budget")?;
                        cli.explicit_startup_budget = true;
                    }
                    "--body-budget" => {
                        cli.options.body_budget = parse_usize(value, "--body-budget")?;
                        cli.explicit_body_budget = true;
                    }
                    "--harness" => {
                        cli.options.harness = parse_harness(value)?;
                        cli.explicit_harness = true;
                    }
                    "--lockfile" => cli.lockfile = cwd.join(value),
                    _ => {}
                }
                i += 1;
            }
            other if other.starts_with('-') => return Err(format!("unknown flag {other}")),
            other => cli.paths.push(PathBuf::from(other)),
        }
        i += 1;
    }
    Ok(cli)
}

fn run_fix(cwd: &Path, cli: &Cli) -> ExitCode {
    let roots = if cli.paths.is_empty() {
        let mut roots = local_roots(cwd);
        if cli.user || roots.is_empty() {
            roots.extend(user_roots());
        }
        if roots.is_empty() {
            roots.push(cwd.to_path_buf());
        }
        roots
    } else {
        cli.paths.clone()
    };
    let discovered = discover(&roots);
    let total_skills = discovered.len();
    let mut files: Vec<(PathBuf, String, Vec<String>)> = Vec::new();
    for path in &discovered {
        let bytes = match fs::read(path) {
            Ok(bytes) => bytes,
            Err(err) => {
                eprintln!("skillock: could not read {}: {err}", display_path(path));
                continue;
            }
        };
        let raw = match String::from_utf8(bytes) {
            Ok(raw) => raw,
            Err(err) => {
                eprintln!("skillock: could not read {}: {err}", display_path(path));
                continue;
            }
        };
        let (fixed, changes) = fix_document(&raw);
        if !changes.is_empty() {
            files.push((path.clone(), fixed, changes));
        }
    }
    let total_fixes: usize = files.iter().map(|(_, _, changes)| changes.len()).sum();
    if cli.json {
        let payload: Vec<(String, Vec<String>)> = files
            .iter()
            .map(|(path, _, changes)| (display_path(path), changes.clone()))
            .collect();
        print!("{}", to_fix_json(total_skills, cli.fix_write, &payload));
    } else {
        let mut out = String::new();
        out.push_str(&format!(
            "fix · {total_skills} skills · {total_fixes} fixes · {} files\n",
            files.len()
        ));
        if files.is_empty() {
            out.push_str("\nnothing to fix\n");
        } else {
            out.push('\n');
            for (path, _, changes) in &files {
                out.push_str(&format!("{}\n", display_path(path)));
                for change in changes {
                    out.push_str(&format!("  {change}\n"));
                }
            }
            if !cli.fix_write {
                out.push_str("\nrerun with --write to apply\n");
            }
        }
        print!("{out}");
    }
    if cli.fix_write {
        for (path, fixed, _) in &files {
            if let Err(err) = fs::write(path, fixed.as_bytes()) {
                eprintln!("skillock: could not write {}: {err}", path.display());
                return ExitCode::from(2);
            }
            if !cli.json {
                eprintln!("wrote {}", path.display());
            }
        }
        if !files.is_empty() && cli.lockfile.is_file() && !cli.json {
            eprintln!("run skillock lock to refresh {}", cli.lockfile.display());
        }
    }
    if !files.is_empty() && !cli.fix_write {
        ExitCode::from(1)
    } else {
        ExitCode::SUCCESS
    }
}

fn parse_usize(value: &str, flag: &str) -> Result<usize, String> {
    value
        .parse::<usize>()
        .map_err(|_| format!("{flag} expects a non-negative integer, got {value}"))
}

fn parse_harness(value: &str) -> Result<BTreeMap<String, Version>, String> {
    let mut map = BTreeMap::new();
    if value.is_empty() {
        return Ok(map);
    }
    for piece in value.split(',') {
        let (name, version) = piece
            .split_once('=')
            .ok_or_else(|| format!("--harness entry `{piece}` should look like opencode=2.0.1"))?;
        let version = Version::parse(version)
            .ok_or_else(|| format!("cannot parse harness version `{version}`"))?;
        map.insert(canonical_product(name), version);
    }
    Ok(map)
}

fn run(cwd: &Path, cli: &Cli) -> ExitCode {
    let roots = if cli.paths.is_empty() {
        let mut roots = local_roots(cwd);
        if cli.user || roots.is_empty() {
            roots.extend(user_roots());
        }
        if roots.is_empty() {
            roots.push(cwd.to_path_buf());
        }
        roots
    } else {
        cli.paths.clone()
    };
    let files = discover(&roots);
    let skills: Vec<_> = files.iter().map(|path| load_skill(path)).collect();
    let mut report = analyze(&skills, &cli.options);
    report
        .findings
        .extend(dsh_exec_host_findings(&roots, &skills, &cli.options.harness));
    report.findings.sort_by(|a, b| {
        a.level
            .cmp(&b.level)
            .then(a.code.cmp(b.code))
            .then(a.message.cmp(&b.message))
    });
    if cli.read_existing && cli.lockfile.is_file() {
        match read_lock(&cli.lockfile) {
            Ok(lock) => {
                report.findings.extend(diff_lock(cwd, &report, &lock));
                let cache = cache_prefix(cwd, &report, &lock);
                if let Some(finding) = cache.finding {
                    report.findings.push(finding);
                }
                report.cache_hit = cache.hit_tokens;
                report.cache_total = cache.total_tokens;
                report.findings.sort_by(|a, b| {
                    a.level
                        .cmp(&b.level)
                        .then(a.code.cmp(b.code))
                        .then(a.message.cmp(&b.message))
                });
            }
            Err(err) => {
                eprintln!("skillock: could not read {}: {err}", cli.lockfile.display());
                return ExitCode::from(2);
            }
        }
    }
    if cli.json {
        print!("{}", to_json(&report));
    } else if skills.is_empty() {
        println!("0 skills · no SKILL.md under the scanned paths");
    } else {
        print!("{}", render(&report));
    }
    if cli.write {
        if let Err(err) = write_lock(&cli.lockfile, cwd, &report) {
            eprintln!(
                "skillock: could not write {}: {err}",
                cli.lockfile.display()
            );
            return ExitCode::from(2);
        }
        if !cli.json {
            eprintln!("wrote {}", cli.lockfile.display());
        }
    }
    let errors = report.findings.iter().any(|f| f.level == Level::Error);
    let warnings = report.findings.iter().any(|f| f.level == Level::Warning);
    if errors || (cli.strict && warnings) {
        ExitCode::from(1)
    } else {
        ExitCode::SUCCESS
    }
}

fn print_help() {
    println!(
        "\
skillock — lockfile for agent skills

Usage:
  skillock check [options] [paths...]
  skillock lock  [options] [paths...]
  skillock fix   [options] [paths...]

`skillock layout` (Python build) moves changed skills to the end of the
prompt so the KV cache can reuse the unchanged prefix.

`skillock fix` rewrites frontmatter problems DeepSeek Harness rejects:
a byte-order mark or blank line before ---, legacy invocation fields
(modelInvocable, disableModelInvocation, userInvocable), and unquoted
plain values that need quotes (a : followed by a space, a trailing :,
an indicator start, or a leading #). Without --write it prints the
planned edits and exits 1 when there are any; --write applies them.

SKILLOCK.toml records harness versions, tokenizer, and budgets alongside
skill entries. Explicit flags override locked values. --no-lock ignores
locked settings and drift/cache checks.

With no paths, skillock scans ./skills, ./examples, and the
.agents, .claude, .codex, and .dsh skill directories in the current
project and in the nearest ancestor that holds .git, the way DeepSeek
Harness resolves a project root. Add --user to also scan those
directories in $HOME, plus $DSH_HOME/skills (default ~/.dsh/skills)
and $DSH_AGENTS_HOME/skills (default ~/.agents/skills) for DeepSeek
Harness. If the project has none, the home directories are scanned
anyway.

Two warnings are DeepSeek Harness specific: dsh-ignored (DSH will not
load the file) and dsh-exec-host-limit (a DSH root is too large to
survive an exec-host connection).

Options:
  --harness name=version[,name=version...]
      Installed harness versions. A skill pin that excludes one is an error.
  --budget N            Startup token budget for every name + description (default 4000)
  --body-budget N       Per-skill body budget, loaded on activation (default 5000)
  --lock                Write SKILLOCK.toml after check
  --write               Apply the edits planned by `fix`
  --lockfile PATH       Lockfile path (default ./SKILLOCK.toml)
  --no-lock             Ignore the existing lockfile (settings, drift, cache)
  --user                Also scan skill directories in $HOME
  --strict              Exit 1 on warnings as well as errors
  --json                Print the report as JSON
  -h, --help            Show this help

Token estimates use 4 ASCII characters per token and 1 token per
non-ASCII character. They are a budget, not a model tokenizer.
Conflict-graph warnings cover trigger-overlap, instruction-conflict,
tool-clash, and path-conflict. optimize, --tokenizer cl100k, and
`skillock hook` ship in the Python build. fix ships in both builds.
"
    );
}

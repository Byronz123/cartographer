//! cartographer-core: optional fast scan engine for the Cartographer agent skill.
//!
//! It walks the workspace and extracts per-file skeletons and imports in parallel,
//! then prints one JSON document (schema 1) on stdout. scripts/map_workspace.py
//! validates it, builds the import graph and renders the Markdown map, falling
//! back to its own pure-Python engine whenever this binary is missing or fails.

mod extract;
mod langs;
mod python;
mod sig;
mod text;
mod walk;

use rayon::prelude::*;
use serde_json::{json, Map, Value};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::ExitCode;

const SCHEMA_VERSION: u64 = 1;
const VERSION: &str = env!("CARGO_PKG_VERSION");
const MAX_FILE_BYTES: u64 = 512 * 1024;
const MANIFESTS: &[&str] = &[
    "package.json",
    "pyproject.toml",
    "Cargo.toml",
    "go.mod",
    "requirements.txt",
];

const USAGE: &str = "usage:\n  cartographer-core scan --path <dir> [--depth N]\n  cartographer-core constants\n  cartographer-core --version";

fn read_text(path: &Path) -> Option<String> {
    let meta = std::fs::metadata(path).ok()?;
    if meta.len() > MAX_FILE_BYTES {
        return None;
    }
    let bytes = std::fs::read(path).ok()?;
    let decoded = text::decode_ignore(&bytes);
    // Drop a UTF-8 BOM exactly like read_text() in map_workspace.py.
    let decoded = decoded.strip_prefix('\u{feff}').unwrap_or(&decoded);
    Some(text::universal_newlines(decoded))
}

/// Sources that could exhaust the recursive-descent parser's stack (generated or
/// adversarial code). They are handed to CPython, which reports them safely.
fn too_complex_for_rust_parser(content: &str) -> bool {
    const MAX_LINE: usize = 10_000;
    const MAX_NESTING: i64 = 150;
    let mut depth: i64 = 0;
    let mut line_len = 0usize;
    for b in content.bytes() {
        match b {
            b'\n' => line_len = 0,
            b'(' | b'[' | b'{' => {
                depth += 1;
                if depth > MAX_NESTING {
                    return true;
                }
            }
            b')' | b']' | b'}' => depth -= 1,
            _ => {}
        }
        if b != b'\n' {
            line_len += 1;
            if line_len > MAX_LINE {
                return true;
            }
        }
    }
    false
}

fn empty_info(needs_python: bool) -> Value {
    json!({"symbols": [], "imports": [], "main": false, "needs_python": needs_python})
}

/// Analyze one file. `None` = not a file type this engine reports (Python treats it the same).
fn analyze(root: &Path, rel: &str, name: &str) -> Option<Value> {
    if MANIFESTS.contains(&name) {
        return None; // manifests are always parsed by the Python side
    }
    let ext = text::py_lower(text::py_suffix(name));
    let lang = extract::lang_for(&ext);
    if ext != ".py" && ext != ".md" && lang.is_none() {
        return None;
    }
    let content = match read_text(&root.join(rel)) {
        Some(t) => t,
        None => return Some(empty_info(false)), // too large or unreadable: same as Python
    };
    if ext == ".py" {
        if too_complex_for_rust_parser(&content) {
            return Some(empty_info(true));
        }
        let parsed = std::panic::catch_unwind(|| python::extract(&content, rel));
        return Some(match parsed {
            Ok(Some(p)) => {
                json!({"symbols": p.symbols, "imports": p.imports, "main": p.main, "needs_python": false})
            }
            // Parser rejected the file or panicked: let CPython's ast decide.
            _ => empty_info(true),
        });
    }
    if ext == ".md" {
        return Some(
            json!({"symbols": extract::extract_markdown(&content), "imports": [], "main": false, "needs_python": false}),
        );
    }
    let lang = lang?;
    let symbols = extract::extract_regex(&content, lang);
    let (imports, main) = match lang {
        extract::Lang::Js => (extract::js_imports(&content), false),
        extract::Lang::Go => (extract::go_imports(&content), extract::go_main(&content)),
        extract::Lang::Rs => (Vec::new(), extract::rs_main(&content)),
        extract::Lang::Other(l2) => (
            langs::imports_for(l2, &content),
            langs::main_for(l2, &content),
        ),
    };
    Some(json!({"symbols": symbols, "imports": imports, "main": main, "needs_python": false}))
}

fn scan(root: &Path, depth: usize) -> Value {
    let gi = walk::GitIgnore::load(root);
    let (entries, stats) = walk::walk(root, depth, &gi);
    let mut jobs: Vec<(String, String)> = Vec::new();
    for e in &entries {
        for f in &e.files {
            let rel = if e.level > 0 {
                format!("{}/{}", e.rel_dir, f)
            } else {
                f.clone()
            };
            jobs.push((rel, f.clone()));
        }
    }
    let results: Vec<(String, Option<Value>)> = jobs
        .into_par_iter()
        .map(|(rel, name)| {
            let info = analyze(root, &rel, &name);
            (rel, info)
        })
        .collect();
    let mut files = Map::new();
    for (rel, info) in results {
        if let Some(v) = info {
            files.insert(rel, v);
        }
    }
    let entries_json: Vec<Value> = entries
        .iter()
        .map(|e| json!([e.rel_dir, e.level, e.files]))
        .collect();
    json!({
        "schema_version": SCHEMA_VERSION,
        "engine": "rust",
        "engine_version": VERSION,
        "stats": {
            "dirs": stats.dirs,
            "files": stats.files,
            "skipped_dirs": stats.skipped_dirs,
            "langs": stats.langs,
        },
        "entries": entries_json,
        "files": files,
    })
}

fn emit(v: &Value) -> ExitCode {
    let stdout = std::io::stdout();
    let mut lock = stdout.lock();
    if serde_json::to_writer(&mut lock, v).is_err()
        || lock.write_all(b"\n").is_err()
        || lock.flush().is_err()
    {
        return ExitCode::from(1);
    }
    ExitCode::SUCCESS
}

fn main() -> ExitCode {
    // Panics inside per-file parsing are caught; keep stderr clean for the caller.
    std::panic::set_hook(Box::new(|_| {}));
    // Extra stack headroom for deeply nested (but still accepted) sources.
    let _ = rayon::ThreadPoolBuilder::new()
        .stack_size(64 * 1024 * 1024)
        .build_global();
    let args: Vec<String> = std::env::args().skip(1).collect();
    match args.first().map(String::as_str) {
        Some("--version") | Some("-V") => {
            println!("cartographer-core {VERSION} (schema {SCHEMA_VERSION})");
            ExitCode::SUCCESS
        }
        Some("constants") => emit(&json!({
            "schema_version": SCHEMA_VERSION,
            "default_ignores": walk::DEFAULT_IGNORES,
            "ignored_files": walk::IGNORED_FILES,
            "binary_ext": walk::BINARY_EXT,
            "manifests": MANIFESTS,
            "max_file_bytes": MAX_FILE_BYTES,
            "max_symbols_per_file": extract::MAX_SYMBOLS_PER_FILE,
        })),
        Some("scan") => {
            let mut path = PathBuf::from(".");
            let mut depth: usize = 4;
            let mut i = 1;
            while i < args.len() {
                match (args[i].as_str(), args.get(i + 1)) {
                    ("--path", Some(p)) => path = PathBuf::from(p),
                    ("--depth", Some(d)) => match d.parse::<usize>() {
                        Ok(n) => depth = n,
                        Err(_) => {
                            eprintln!("error: --depth must be a non-negative integer\n{USAGE}");
                            return ExitCode::from(2);
                        }
                    },
                    _ => {
                        eprintln!("error: unexpected argument '{}'\n{USAGE}", args[i]);
                        return ExitCode::from(2);
                    }
                }
                i += 2;
            }
            if !path.is_dir() {
                eprintln!("error: '{}' is not a directory", path.display());
                return ExitCode::from(2);
            }
            emit(&scan(&path, depth))
        }
        _ => {
            eprintln!("{USAGE}");
            ExitCode::from(2)
        }
    }
}

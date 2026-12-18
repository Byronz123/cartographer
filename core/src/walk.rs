//! Directory walker and minimal `.gitignore` matcher.
//! Mirrors `walk()` and `GitIgnore` in scripts/map_workspace.py exactly.

use crate::text::{decode_ignore, py_lower, py_strip, py_suffix, splitlines, universal_newlines};
use std::collections::BTreeMap;
use std::fs;
use std::path::Path;

pub const DEFAULT_IGNORES: &[&str] = &[
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "dist",
    "build",
    ".next",
    ".idea",
    ".vscode",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".tox",
    ".cache",
    "coverage",
    ".turbo",
    "target",
    ".svelte-kit",
    ".nuxt",
    ".gradle",
    ".terraform",
    "vendor",
    "bower_components",
    ".parcel-cache",
];
pub const IGNORED_FILES: &[&str] = &[
    ".cartographer_state.md",
    ".cartographer_notes.md",
    ".DS_Store",
    "Thumbs.db",
];
pub const BINARY_EXT: &[&str] = &[
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".webp", ".pdf", ".zip", ".tar", ".gz", ".7z",
    ".rar", ".exe", ".dll", ".so", ".dylib", ".bin", ".pyc", ".pyo", ".class", ".jar", ".woff",
    ".woff2", ".ttf", ".otf", ".mp3", ".mp4", ".mov", ".avi", ".wav", ".lock", ".db", ".sqlite",
    ".lockb", ".wasm", ".map",
];

#[derive(Default)]
pub struct Stats {
    pub dirs: usize,
    pub files: usize,
    pub skipped_dirs: usize,
    pub langs: BTreeMap<String, usize>,
}

pub struct Entry {
    pub rel_dir: String,
    pub level: usize,
    pub files: Vec<String>,
}

// ------------------------------------------------------------------------- //
// fnmatch.fnmatchcase
// ------------------------------------------------------------------------- //
#[derive(Debug)]
enum Tok {
    Lit(char),
    Any,
    Star,
    Class {
        negate: bool,
        items: Vec<(char, char)>,
    },
}

fn compile_glob(pat: &str) -> Vec<Tok> {
    let chars: Vec<char> = pat.chars().collect();
    let n = chars.len();
    let mut toks = Vec::new();
    let mut i = 0;
    while i < n {
        let c = chars[i];
        i += 1;
        match c {
            '*' => {
                if !matches!(toks.last(), Some(Tok::Star)) {
                    toks.push(Tok::Star);
                }
            }
            '?' => toks.push(Tok::Any),
            '[' => {
                let mut j = i;
                if j < n && chars[j] == '!' {
                    j += 1;
                }
                if j < n && chars[j] == ']' {
                    j += 1;
                }
                while j < n && chars[j] != ']' {
                    j += 1;
                }
                if j >= n {
                    toks.push(Tok::Lit('['));
                } else {
                    let mut body: &[char] = &chars[i..j];
                    let mut negate = false;
                    if let Some('!') = body.first() {
                        negate = true;
                        body = &body[1..];
                    }
                    let mut items = Vec::new();
                    let mut k = 0;
                    while k < body.len() {
                        if k + 2 < body.len() && body[k + 1] == '-' {
                            if body[k] <= body[k + 2] {
                                items.push((body[k], body[k + 2]));
                            }
                            k += 3;
                        } else {
                            items.push((body[k], body[k]));
                            k += 1;
                        }
                    }
                    toks.push(Tok::Class { negate, items });
                    i = j + 1;
                }
            }
            other => toks.push(Tok::Lit(other)),
        }
    }
    toks
}

fn tok_matches(t: &Tok, c: char) -> bool {
    match t {
        Tok::Lit(l) => *l == c,
        Tok::Any => true,
        Tok::Class { negate, items } => {
            let hit = items.iter().any(|(a, b)| *a <= c && c <= *b);
            hit != *negate
        }
        Tok::Star => true,
    }
}

/// Case-sensitive glob match with `*` crossing `/`, like Python `fnmatch.fnmatchcase`.
pub fn fnmatchcase(text: &str, pat: &str) -> bool {
    let toks = compile_glob(pat);
    let s: Vec<char> = text.chars().collect();
    let (mut ti, mut si) = (0usize, 0usize);
    let mut star: Option<(usize, usize)> = None;
    while si < s.len() {
        if ti < toks.len() {
            if let Tok::Star = toks[ti] {
                star = Some((ti, si));
                ti += 1;
                continue;
            }
            if tok_matches(&toks[ti], s[si]) {
                ti += 1;
                si += 1;
                continue;
            }
        }
        match star {
            Some((st, ss)) => {
                ti = st + 1;
                si = ss + 1;
                star = Some((st, ss + 1));
            }
            None => return false,
        }
    }
    while ti < toks.len() {
        if let Tok::Star = toks[ti] {
            ti += 1;
        } else {
            return false;
        }
    }
    true
}

// ------------------------------------------------------------------------- //
// .gitignore
// ------------------------------------------------------------------------- //
pub struct Rule {
    pat: String,
    negate: bool,
    dir_only: bool,
    anchored: bool,
}

pub struct GitIgnore {
    rules: Vec<Rule>,
}

impl GitIgnore {
    pub fn load(root: &Path) -> GitIgnore {
        let mut rules = Vec::new();
        let path = root.join(".gitignore");
        if !path.is_file() {
            return GitIgnore { rules };
        }
        let bytes = match fs::read(&path) {
            Ok(b) => b,
            Err(_) => return GitIgnore { rules },
        };
        let text = universal_newlines(&decode_ignore(&bytes));
        for raw in splitlines(&text) {
            let mut line = py_strip(raw);
            if line.is_empty() || line.starts_with('#') {
                continue;
            }
            let negate = line.starts_with('!');
            if negate {
                line = &line[1..];
            }
            let dir_only = line.ends_with('/');
            let line = line.trim_end_matches('/');
            let mut anchored = line.starts_with('/') || line.contains('/');
            let mut line = line.trim_start_matches('/');
            if let Some(rest) = line.strip_prefix("**/") {
                line = rest;
                anchored = line.contains('/');
            }
            if !line.is_empty() {
                rules.push(Rule {
                    pat: line.to_string(),
                    negate,
                    dir_only,
                    anchored,
                });
            }
        }
        GitIgnore { rules }
    }

    pub fn ignored(&self, rel: &str, is_dir: bool) -> bool {
        let name = rel.rsplit('/').next().unwrap_or(rel);
        let mut result = false;
        for r in &self.rules {
            if r.dir_only && !is_dir {
                continue;
            }
            let hit = if r.anchored {
                fnmatchcase(rel, &r.pat)
            } else {
                fnmatchcase(name, &r.pat)
            };
            if hit {
                result = !r.negate;
            }
        }
        result
    }
}

// ------------------------------------------------------------------------- //
// Walk (os.walk top-down, followlinks=False)
// ------------------------------------------------------------------------- //
fn name_cmp(a: &String, b: &String) -> std::cmp::Ordering {
    py_lower(a).cmp(&py_lower(b)).then_with(|| a.cmp(b))
}

pub fn walk(root: &Path, depth: usize, gi: &GitIgnore) -> (Vec<Entry>, Stats) {
    let mut stats = Stats::default();
    let mut entries = Vec::new();
    walk_dir(root, ".", 0, depth, gi, &mut stats, &mut entries);
    (entries, stats)
}

fn walk_dir(
    root: &Path,
    rel: &str,
    level: usize,
    depth: usize,
    gi: &GitIgnore,
    stats: &mut Stats,
    entries: &mut Vec<Entry>,
) {
    let dir = if rel == "." {
        root.to_path_buf()
    } else {
        root.join(rel)
    };
    let rd = match fs::read_dir(&dir) {
        Ok(r) => r,
        Err(_) => return,
    };
    let mut dirs: Vec<(String, bool)> = Vec::new();
    let mut files: Vec<String> = Vec::new();
    for e in rd.flatten() {
        let name = e.file_name().to_string_lossy().into_owned();
        let ft = match e.file_type() {
            Ok(t) => t,
            Err(_) => continue,
        };
        if ft.is_symlink() {
            let target_is_dir = fs::metadata(e.path()).map(|m| m.is_dir()).unwrap_or(false);
            if target_is_dir {
                dirs.push((name, true));
            } else {
                files.push(name);
            }
        } else if ft.is_dir() {
            dirs.push((name, false));
        } else {
            files.push(name);
        }
    }
    dirs.sort_by(|a, b| name_cmp(&a.0, &b.0));
    files.sort_by(name_cmp);

    let join = |name: &str| {
        if level > 0 {
            format!("{rel}/{name}")
        } else {
            name.to_string()
        }
    };

    let mut kept_dirs: Vec<(String, bool)> = Vec::new();
    for (d, is_link) in dirs {
        if DEFAULT_IGNORES.contains(&d.as_str()) || gi.ignored(&join(&d), true) {
            stats.skipped_dirs += 1;
            continue;
        }
        kept_dirs.push((d, is_link));
    }
    if level >= depth {
        stats.skipped_dirs += kept_dirs.len();
        kept_dirs.clear();
    }
    let mut kept_files = Vec::new();
    for f in files {
        let ext = py_lower(py_suffix(&f));
        if IGNORED_FILES.contains(&f.as_str())
            || BINARY_EXT.contains(&ext.as_str())
            || gi.ignored(&join(&f), false)
        {
            continue;
        }
        let key = if ext.is_empty() { f.clone() } else { ext };
        *stats.langs.entry(key).or_insert(0) += 1;
        kept_files.push(f);
    }
    stats.dirs += 1;
    stats.files += kept_files.len();
    entries.push(Entry {
        rel_dir: rel.to_string(),
        level,
        files: kept_files,
    });
    for (d, is_link) in kept_dirs {
        if is_link {
            continue; // os.walk(followlinks=False) lists but never descends symlinked dirs
        }
        let child = join(&d);
        walk_dir(root, &child, level + 1, depth, gi, stats, entries);
    }
}

#[cfg(test)]
mod tests {
    use super::fnmatchcase;

    #[test]
    fn fnmatch_semantics() {
        assert!(fnmatchcase("debug.log", "*.log"));
        assert!(fnmatchcase("a/b/c.log", "*.log"));
        assert!(!fnmatchcase("Debug.LOG", "*.log"));
        assert!(fnmatchcase("file1", "file[0-9]"));
        assert!(!fnmatchcase("filex", "file[0-9]"));
        assert!(fnmatchcase("filex", "file[!0-9]"));
        assert!(fnmatchcase("a]", "a]"));
        assert!(fnmatchcase("[x", "[x"));
        assert!(fnmatchcase("abc", "a?c"));
        assert!(fnmatchcase("docs/build", "docs/*"));
        assert!(fnmatchcase("", "*"));
        assert!(!fnmatchcase("", "?"));
    }
}

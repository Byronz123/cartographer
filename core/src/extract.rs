//! Regex-based extractors for JS/TS, Go, Rust and Markdown.
//! Every pattern is a 1:1 port of the Python engine (scripts/map_workspace.py).

use crate::text::{py_lstrip, py_strip, split_lines};
use regex::Regex;
use std::sync::LazyLock;

pub const MAX_SYMBOLS_PER_FILE: usize = 25;

static JS_PATTERNS: LazyLock<Vec<(&'static str, Regex)>> = LazyLock::new(|| {
    let raw: [(&str, &str); 7] = [
        (
            "export default",
            r"^\s*export\s+default\s+(?:async\s+)?(?:function|class)\s*\*?\s*([A-Za-z_$][\w$]*)?",
        ),
        (
            "function",
            r"^\s*(?:export\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)\s*(\([^)]*\))?",
        ),
        (
            "class",
            r"^\s*(?:export\s+)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)",
        ),
        (
            "interface",
            r"^\s*(?:export\s+)?interface\s+([A-Za-z_$][\w$]*)",
        ),
        (
            "type",
            r"^\s*(?:export\s+)?type\s+([A-Za-z_$][\w$]*)\s*(?:<[^=]*>)?\s*=",
        ),
        (
            "enum",
            r"^\s*(?:export\s+)?(?:const\s+)?enum\s+([A-Za-z_$][\w$]*)",
        ),
        (
            "export const",
            r"^\s*export\s+(?:const|let|var)\s+([A-Za-z_$][\w$]*)",
        ),
    ];
    raw.iter()
        .map(|(k, p)| (*k, Regex::new(p).expect("js pattern")))
        .collect()
});

static JS_IMPORT: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(concat!(
        r#"(?m)(?:^|[^\w$.])(?:import|export)\s[^'"`;]*?\sfrom\s*['"]([^'"\n]+)['"]"#,
        r#"|(?:^|[^\w$.])import\s*['"]([^'"\n]+)['"]"#,
        r#"|(?:^|[^\w$.])(?:require|import)\s*\(\s*['"]([^'"\n]+)['"]\s*\)"#,
    ))
    .expect("js import")
});

static GO_FUNC: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"^func\s+(\([^)]*\)\s*)?([A-Za-z_]\w*)\s*(?:\[[^\]]*\])?\s*(\([^)]*\))").unwrap()
});
static GO_STRUCT: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^type\s+([A-Za-z_]\w*)(?:\[[^\]]*\])?\s+struct\b").unwrap());
static GO_IFACE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^type\s+([A-Za-z_]\w*)(?:\[[^\]]*\])?\s+interface\b").unwrap());
static GO_IMPORT_SINGLE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r#"(?m)^\s*import\s+(?:[\w.]+\s+)?"([^"]+)""#).unwrap());
static GO_IMPORT_BLOCK: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"(?ms)^\s*import\s*\((.*?)\)").unwrap());
static GO_IMPORT_LINE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r#"(?m)^\s*(?:[\w.]+\s+)?"([^"]+)""#).unwrap());
static GO_PKG_MAIN: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"(?m)^package\s+main\b").unwrap());
static GO_FUNC_MAIN: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"(?m)^func\s+main\s*\(").unwrap());

static RS_PATTERNS: LazyLock<Vec<(&'static str, Regex)>> = LazyLock::new(|| {
    let raw: [(&str, &str); 5] = [
        (
            "fn",
            r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:unsafe\s+)?fn\s+([A-Za-z_]\w*)\s*(?:<[^>]*>)?\s*(\([^)]*\))?",
        ),
        (
            "struct",
            r"^\s*(?:pub(?:\([^)]*\))?\s+)?struct\s+([A-Za-z_]\w*)",
        ),
        (
            "enum",
            r"^\s*(?:pub(?:\([^)]*\))?\s+)?enum\s+([A-Za-z_]\w*)",
        ),
        (
            "trait",
            r"^\s*(?:pub(?:\([^)]*\))?\s+)?trait\s+([A-Za-z_]\w*)",
        ),
        ("impl", r"^\s*impl(?:<[^>]*>)?\s+([A-Za-z_][\w:<>, ']*)"),
    ];
    raw.iter()
        .map(|(k, p)| (*k, Regex::new(p).expect("rs pattern")))
        .collect()
});
static RS_MAIN: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"(?m)^\s*fn\s+main\s*\(").unwrap());

static MD_HEADING: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^(#{1,2})\s+(.+?)\s*#*\s*$").unwrap());

#[derive(Clone, Copy, PartialEq)]
pub enum Lang {
    Js,
    Go,
    Rs,
    Other(crate::langs::Lang2),
}

pub fn lang_for(ext: &str) -> Option<Lang> {
    match ext {
        ".ts" | ".tsx" | ".js" | ".jsx" | ".mjs" | ".cjs" => Some(Lang::Js),
        ".go" => Some(Lang::Go),
        ".rs" => Some(Lang::Rs),
        other => crate::langs::lang2_for(other).map(Lang::Other),
    }
}

fn group<'a>(c: &regex::Captures<'a>, i: usize) -> &'a str {
    c.get(i).map(|m| m.as_str()).unwrap_or("")
}

pub fn extract_regex(text: &str, lang: Lang) -> Vec<String> {
    let lines = split_lines(text);
    let mut found: Vec<(usize, String)> = Vec::new();
    for (idx, line) in lines.iter().copied().enumerate() {
        match lang {
            Lang::Js => {
                for (kind, re) in JS_PATTERNS.iter() {
                    if let Some(c) = re.captures(line) {
                        let name = group(&c, 1);
                        let name = if name.is_empty() { "(anonymous)" } else { name };
                        let sig = if *kind == "function" {
                            group(&c, 2)
                        } else {
                            ""
                        };
                        let exported = if py_lstrip(line).starts_with("export")
                            && *kind != "export default"
                            && *kind != "export const"
                        {
                            "export "
                        } else {
                            ""
                        };
                        found.push((idx, format!("{exported}{kind} {name}{sig}")));
                        break;
                    }
                }
            }
            Lang::Go => {
                if let Some(c) = GO_FUNC.captures(line) {
                    let recv = py_strip(group(&c, 1));
                    let recv = if recv.is_empty() {
                        String::new()
                    } else {
                        format!("{recv} ")
                    };
                    found.push((idx, format!("func {recv}{}{}", group(&c, 2), group(&c, 3))));
                } else if let Some(c) = GO_STRUCT.captures(line) {
                    found.push((idx, format!("struct {}", group(&c, 1))));
                } else if let Some(c) = GO_IFACE.captures(line) {
                    found.push((idx, format!("interface {}", group(&c, 1))));
                }
            }
            Lang::Rs => {
                for (kind, re) in RS_PATTERNS.iter() {
                    if let Some(c) = re.captures(line) {
                        let sig = if *kind == "fn" { group(&c, 2) } else { "" };
                        found.push((idx, format!("{kind} {}{sig}", py_strip(group(&c, 1)))));
                        break;
                    }
                }
            }
            Lang::Other(l2) => {
                if let Some(t) = crate::langs::declare(l2, line) {
                    found.push((idx, t));
                }
            }
        }
    }
    let flavor = match lang {
        Lang::Js => crate::langs::Flavor::Plain,
        Lang::Go | Lang::Rs => crate::langs::Flavor::CharLit,
        Lang::Other(l2) => crate::langs::flavor_of2(l2),
    };
    crate::langs::with_ranges(&lines, &found, flavor)
}

pub fn js_imports(text: &str) -> Vec<String> {
    let mut specs: Vec<String> = Vec::new();
    for c in JS_IMPORT.captures_iter(text) {
        let spec = [1, 2, 3]
            .iter()
            .map(|&i| group(&c, i))
            .find(|s| !s.is_empty())
            .unwrap_or("");
        if !spec.is_empty() && !specs.iter().any(|s| s == spec) {
            specs.push(spec.to_string());
        }
    }
    specs
}

pub fn go_imports(text: &str) -> Vec<String> {
    let mut specs: Vec<String> = GO_IMPORT_SINGLE
        .captures_iter(text)
        .map(|c| group(&c, 1).to_string())
        .collect();
    for block in GO_IMPORT_BLOCK.captures_iter(text) {
        for c in GO_IMPORT_LINE.captures_iter(group(&block, 1)) {
            specs.push(group(&c, 1).to_string());
        }
    }
    let mut seen = Vec::new();
    for s in specs {
        if !seen.contains(&s) {
            seen.push(s);
        }
    }
    seen
}

pub fn go_main(text: &str) -> bool {
    GO_PKG_MAIN.is_match(text) && GO_FUNC_MAIN.is_match(text)
}

pub fn rs_main(text: &str) -> bool {
    RS_MAIN.is_match(text)
}

pub fn extract_markdown(text: &str) -> Vec<String> {
    let mut out = Vec::new();
    let mut in_code = false;
    for (idx, line) in split_lines(text).into_iter().enumerate() {
        if py_strip(line).starts_with("```") {
            in_code = !in_code;
            continue;
        }
        if in_code {
            continue;
        }
        if let Some(c) = MD_HEADING.captures(line) {
            let hashes = group(&c, 1);
            let indent = if hashes.len() == 2 { "  " } else { "" };
            out.push(format!("{indent}{hashes} {} [L{}]", group(&c, 2), idx + 1));
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn js_symbols_and_imports() {
        let src = "export function getUser(id: string) {}\nexport class Client {}\nexport default function App() {}\n\
                   import { a } from './x'\nimport './side'\nconst y = require(\"./y\")\n";
        let syms = extract_regex(src, Lang::Js);
        assert_eq!(syms[0], "export function getUser(id: string) [L1]");
        assert_eq!(syms[1], "export class Client [L2]");
        assert_eq!(syms[2], "export default App [L3]");
        assert_eq!(js_imports(src), vec!["./x", "./side", "./y"]);
    }

    #[test]
    fn go_and_rust() {
        let go = "package main\nimport (\n\t\"fmt\"\n\ts \"example.com/app/store\"\n)\ntype Server struct {}\nfunc (s *Server) Start(port int) {}\nfunc main() {}\n";
        assert_eq!(
            extract_regex(go, Lang::Go),
            vec![
                "struct Server [L6]",
                "func (s *Server) Start(port int) [L7]",
                "func main() [L8]"
            ]
        );
        assert_eq!(go_imports(go), vec!["fmt", "example.com/app/store"]);
        assert!(go_main(go));
        let rs = "pub struct Cfg {}\npub fn load(path: &str) {}\nimpl Cfg {}\n";
        assert_eq!(
            extract_regex(rs, Lang::Rs),
            vec![
                "struct Cfg [L1]",
                "fn load(path: &str) [L2]",
                "impl Cfg [L3]"
            ]
        );
    }

    #[test]
    fn markdown() {
        let md = "# Guide\n## Install ##\n```\n# not heading\n```\n### deep\n";
        assert_eq!(
            extract_markdown(md),
            vec!["# Guide [L1]", "  ## Install [L2]"]
        );
    }
}

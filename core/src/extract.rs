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

static JS_ARROW: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(concat!(
        r"^\s*(export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=]+)?=\s*(?:async\s+)?",
        r"(\([^)]*\)|[A-Za-z_$][\w$]*)\s*(?::\s*[^=]+?)?\s*=>"
    ))
    .expect("js arrow")
});
static JS_ASSIGNED: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(concat!(
        r"^([A-Za-z_$][\w$]*)\.(?:prototype\.)?([A-Za-z_$][\w$]*)\s*=\s*(?:async\s+)?function\b\s*\*?\s*",
        r"(?:[A-Za-z_$][\w$]*)?\s*(\([^)]*\))?"
    ))
    .expect("js assigned")
});
static JS_METHOD: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(concat!(
        r"^\s+(?:(?:public|private|protected|static|readonly|async|override|abstract|declare)\s+)*",
        r"(?:(get|set)\s+)?\*?\s*(#?[A-Za-z_$][\w$]*)\s*(?:<[^>]*>)?\s*(\([^)]*\)?)\s*(?::\s*[^{;]*)?(?:\{\s*\}?)?\s*$"
    ))
    .expect("js method")
});
const JS_NOT_METHOD: &[&str] = &[
    "if", "for", "while", "switch", "catch", "function", "return", "else", "do", "try", "with",
    "typeof", "new", "await", "delete", "void", "yield", "throw", "case", "import", "super",
];
static WS_RUN: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\s+").unwrap());
static JS_CLASS_HEAD: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\b").unwrap()
});

/// Line i starts a statement: the previous code line ends with `{`, `}`, `;`, `*/`
/// or is a decorator. Mirrors _after_statement() in map_workspace.py.
fn after_statement(lines: &[&str], i: usize, in_comment: &[bool]) -> bool {
    let mut j = i;
    while j > 0 {
        j -= 1;
        let t = py_strip(lines[j]);
        if t.is_empty() || in_comment[j] || t.starts_with("//") {
            continue;
        }
        return t.ends_with('{')
            || t.ends_with('}')
            || t.ends_with(';')
            || t.ends_with("*/")
            || t.starts_with('@');
    }
    true
}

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
    let flavor = match lang {
        Lang::Js => crate::langs::Flavor::Plain,
        Lang::Go | Lang::Rs => crate::langs::Flavor::CharLit,
        Lang::Other(l2) => crate::langs::flavor_of2(l2),
    };
    let in_comment = crate::langs::comment_mask(&lines, flavor);
    let mut found: Vec<(usize, String)> = Vec::new();
    // JS: (start, end, member indentation) of every class seen so far.
    let mut classes: Vec<(usize, usize, Option<usize>)> = Vec::new();
    for (idx, line) in lines.iter().copied().enumerate() {
        if in_comment[idx] {
            continue;
        }
        match lang {
            Lang::Js => {
                if JS_CLASS_HEAD.is_match(line) {
                    let end = crate::langs::block_end(&lines, idx, flavor);
                    let member = (idx + 1..=end)
                        .find(|&j| {
                            !py_strip(lines[j]).is_empty()
                                && !in_comment[j]
                                && !crate::langs::is_comment_line(lines[j], flavor)
                        })
                        .map(|j| crate::langs::indent_of(lines[j]));
                    classes.push((idx, end, member));
                }
                if let Some(a) = JS_ARROW.captures(line) {
                    let params = group(&a, 3);
                    let params = if params.starts_with('(') {
                        params.to_string()
                    } else {
                        format!("({params})")
                    };
                    let params = WS_RUN.replace_all(&params, " ");
                    let export = if group(&a, 1).is_empty() {
                        ""
                    } else {
                        "export "
                    };
                    let label = format!("{export}const {}{params}", group(&a, 2));
                    let indented = crate::langs::indent_of(line) > 0;
                    found.push((
                        idx,
                        if indented {
                            format!("  .{label}")
                        } else {
                            label
                        },
                    ));
                    continue;
                }
                if let Some(a) = JS_ASSIGNED.captures(line) {
                    if group(&a, 2) != "exports" {
                        let sig = group(&a, 3);
                        let sig = WS_RUN.replace_all(if sig.is_empty() { "()" } else { sig }, " ");
                        found.push((
                            idx,
                            format!("function {}.{}{sig}", group(&a, 1), group(&a, 2)),
                        ));
                        continue;
                    }
                }
                if let Some(mm) = JS_METHOD.captures(line) {
                    let name = group(&mm, 2);
                    let sig = group(&mm, 3);
                    let trimmed = line.trim_end_matches(crate::text::is_py_space);
                    let closed = sig.ends_with(')');
                    let ind = crate::langs::indent_of(line);
                    let in_class_body = classes
                        .iter()
                        .any(|&(s, e, m)| s < idx && idx <= e && m == Some(ind));
                    if !JS_NOT_METHOD.contains(&name)
                        && ((closed && (trimmed.ends_with('{') || trimmed.ends_with("{}")))
                            || (!closed
                                && in_class_body
                                && after_statement(&lines, idx, &in_comment)))
                    {
                        let sig = WS_RUN.replace_all(sig, " ");
                        let accessor = group(&mm, 1);
                        let accessor = if accessor.is_empty() {
                            String::new()
                        } else {
                            format!("{accessor} ")
                        };
                        found.push((idx, format!("  .{accessor}{name}{sig}")));
                        continue;
                    }
                }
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
    fn generics_and_es5_methods() {
        let ts = "class Hono<\n  S = {},\n> {\n  route(p: string) {\n    return this\n  }\n}\n\
                  type Req = Wrap<{\n  Body: string;\n}>\nfunction less(a, b) {\n  return a < b\n}\n";
        assert_eq!(
            extract_regex(ts, Lang::Js),
            vec![
                "class Hono [L1-7]",
                "  .route(p: string) [L4-6]",
                "type Req [L8-10]",
                "function less(a, b) [L11-13]"
            ]
        );
        let js = "Reply.prototype.send = function (payload) {\n  return this\n}\n\
                  res.json = function json (obj) {\n}\nmodule.exports = function build () {}\n";
        assert_eq!(
            extract_regex(js, Lang::Js),
            vec![
                "function Reply.send(payload) [L1-3]",
                "function res.json(obj) [L4-5]"
            ]
        );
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

//! Python skeleton + import extraction with rustpython-parser.
//! Mirrors `extract_python()` in scripts/map_workspace.py. Returns `None` whenever
//! the parser rejects the file, so Python's own `ast` makes the final call.

use crate::sig::signature;
use crate::text::{expandtabs, py_strip, splitlines};
use regex::Regex;
use rustpython_parser::ast::{self, Constant, Expr, Ranged, Stmt};
use rustpython_parser::Parse;
use serde_json::{json, Value};
use std::sync::LazyLock;

static MAIN_GUARD: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r#"(?m)^if\s+__name__\s*==\s*['"]__main__['"]\s*:"#).unwrap());

pub struct PyInfo {
    pub symbols: Vec<String>,
    pub imports: Vec<Value>,
    pub main: bool,
}

/// Byte offset → 1-based line number ('\n' line breaks, like CPython's tokenizer).
struct Lines {
    starts: Vec<usize>,
}

impl Lines {
    fn new(text: &str) -> Lines {
        let mut starts = vec![0];
        for (i, b) in text.bytes().enumerate() {
            if b == b'\n' {
                starts.push(i + 1);
            }
        }
        Lines { starts }
    }

    fn line_of(&self, offset: usize) -> usize {
        self.starts.partition_point(|&s| s <= offset)
    }
}

fn docstring(body: &[Stmt]) -> Option<String> {
    if let Some(Stmt::Expr(e)) = body.first() {
        if let Expr::Constant(c) = e.value.as_ref() {
            if let Constant::Str(s) = &c.value {
                return Some(s.clone());
            }
        }
    }
    None
}

/// `" — " + first line` exactly like `_first_doc_line` (ast.get_docstring + cleandoc).
fn first_doc_line(body: &[Stmt]) -> String {
    let doc = match docstring(body) {
        Some(d) => expandtabs(&d),
        None => return String::new(),
    };
    for line in splitlines(&doc) {
        let t = py_strip(line);
        if !t.is_empty() {
            let count = t.chars().count();
            let line: String = if count > 80 {
                t.chars().take(80).collect::<String>() + "…"
            } else {
                t.to_string()
            };
            return format!(" — {line}");
        }
    }
    String::new()
}

fn span(lines: &Lines, node: &Stmt, decorators: &[Expr]) -> String {
    let range = node.range();
    let mut first = lines.line_of(range.start().to_usize());
    for d in decorators {
        first = first.min(lines.line_of(d.range().start().to_usize()));
    }
    let end_off = range
        .end()
        .to_usize()
        .saturating_sub(1)
        .max(range.start().to_usize());
    let last = lines.line_of(end_off).max(first);
    if first == last {
        format!(" [L{first}]")
    } else {
        format!(" [L{first}-{last}]")
    }
}

fn collect_imports(stmts: &[Stmt], out: &mut Vec<Value>) {
    for s in stmts {
        match s {
            Stmt::Import(i) => {
                for alias in &i.names {
                    out.push(json!([
                        "import",
                        0,
                        alias.name.to_string(),
                        Vec::<String>::new()
                    ]));
                }
            }
            Stmt::ImportFrom(i) => {
                let names: Vec<String> = i
                    .names
                    .iter()
                    .map(|a| a.name.to_string())
                    .filter(|n| n != "*")
                    .collect();
                let level = i.level.as_ref().map(|l| l.to_u32()).unwrap_or(0);
                let module = i.module.as_ref().map(|m| m.to_string()).unwrap_or_default();
                out.push(json!(["from", level, module, names]));
            }
            // Same descent rule as `_shallow_statements`: skip def/class/lambda bodies.
            Stmt::FunctionDef(_) | Stmt::AsyncFunctionDef(_) | Stmt::ClassDef(_) => {}
            Stmt::If(x) => {
                collect_imports(&x.body, out);
                collect_imports(&x.orelse, out);
            }
            Stmt::For(x) => {
                collect_imports(&x.body, out);
                collect_imports(&x.orelse, out);
            }
            Stmt::AsyncFor(x) => {
                collect_imports(&x.body, out);
                collect_imports(&x.orelse, out);
            }
            Stmt::While(x) => {
                collect_imports(&x.body, out);
                collect_imports(&x.orelse, out);
            }
            Stmt::With(x) => collect_imports(&x.body, out),
            Stmt::AsyncWith(x) => collect_imports(&x.body, out),
            Stmt::Try(x) => {
                collect_imports(&x.body, out);
                for h in &x.handlers {
                    let ast::ExceptHandler::ExceptHandler(h) = h;
                    collect_imports(&h.body, out);
                }
                collect_imports(&x.orelse, out);
                collect_imports(&x.finalbody, out);
            }
            Stmt::TryStar(x) => {
                collect_imports(&x.body, out);
                for h in &x.handlers {
                    let ast::ExceptHandler::ExceptHandler(h) = h;
                    collect_imports(&h.body, out);
                }
                collect_imports(&x.orelse, out);
                collect_imports(&x.finalbody, out);
            }
            _ => {}
        }
    }
}

/// `def`/`async def` line for a function statement (module level or method).
fn function_symbol(text: &str, lines: &Lines, node: &Stmt, is_method: bool) -> Option<String> {
    let (is_async, name, decorators, body) = match node {
        Stmt::FunctionDef(f) => (false, f.name.as_str(), &f.decorator_list, &f.body),
        Stmt::AsyncFunctionDef(f) => (true, f.name.as_str(), &f.decorator_list, &f.body),
        _ => return None,
    };
    let keywords: &[&str] = if is_async {
        &["async", "def"]
    } else {
        &["def"]
    };
    let sig = signature(
        text,
        node.range().start().to_usize(),
        keywords,
        name,
        is_method,
    );
    let prefix = if is_async { "async def " } else { "def " };
    Some(format!(
        "{prefix}{name}{sig}{}{}",
        span(lines, node, decorators),
        first_doc_line(body)
    ))
}

pub fn extract(text: &str, path: &str) -> Option<PyInfo> {
    let suite = ast::Suite::parse(text, path).ok()?;
    let lines = Lines::new(text);
    let mut symbols = Vec::new();
    let mod_doc = first_doc_line(&suite);
    if !mod_doc.is_empty() {
        symbols.push(format!("module{mod_doc}"));
    }
    for node in &suite {
        match node {
            Stmt::ClassDef(c) => {
                let bases = signature(
                    text,
                    node.range().start().to_usize(),
                    &["class"],
                    c.name.as_str(),
                    false,
                );
                symbols.push(format!(
                    "class {}{bases}{}{}",
                    c.name,
                    span(&lines, node, &c.decorator_list),
                    first_doc_line(&c.body)
                ));
                for sub in &c.body {
                    let name = match sub {
                        Stmt::FunctionDef(f) => f.name.as_str(),
                        Stmt::AsyncFunctionDef(f) => f.name.as_str(),
                        _ => continue,
                    };
                    if name.starts_with('_') && name != "__init__" {
                        continue;
                    }
                    if let Some(s) = function_symbol(text, &lines, sub, true) {
                        symbols.push(format!("  .{s}"));
                    }
                }
            }
            Stmt::FunctionDef(_) | Stmt::AsyncFunctionDef(_) => {
                if let Some(s) = function_symbol(text, &lines, node, false) {
                    symbols.push(s);
                }
            }
            _ => {}
        }
    }
    let mut imports = Vec::new();
    collect_imports(&suite, &mut imports);
    Some(PyInfo {
        symbols,
        imports,
        main: MAIN_GUARD.is_match(text),
    })
}

#[cfg(test)]
mod tests {
    use super::extract;

    #[test]
    fn skeleton_matches_python_engine() {
        let src = "\"\"\"Service module.\"\"\"\nimport os\nfrom .models import User\nfrom pkg import *\n\
                   try:\n    import fast\nexcept ImportError:\n    from . import slow\n\
                   class Repo:\n    \"\"\"Stores users.\"\"\"\n    def __init__(self, db): pass\n\
                   \x20   def find(self, user_id, *, strict=False): pass\n    def _p(self): pass\n\
                   @deco\nasync def handler(req, **kw):\n    \"\"\"Handle request.\"\"\"\n    import lazy\n\
                   if __name__ == '__main__':\n    pass\n";
        let info = extract(src, "svc.py").expect("parses");
        assert_eq!(
            info.symbols,
            vec![
                "module — Service module.",
                "class Repo [L9-13] — Stores users.",
                "  .def __init__(db) [L11]",
                "  .def find(user_id, *, strict=False) [L12]",
                "async def handler(req, **kw) [L14-17] — Handle request.",
            ]
        );
        let imps: Vec<String> = info.imports.iter().map(|v| v.to_string()).collect();
        assert_eq!(imps.len(), 5, "{imps:?}");
        assert!(imps.contains(&r#"["from",1,"models",["User"]]"#.to_string()));
        assert!(imps.contains(&r#"["from",0,"pkg",[]]"#.to_string()));
        assert!(imps.contains(&r#"["from",1,"",["slow"]]"#.to_string()));
        assert!(!imps.iter().any(|s| s.contains("lazy")));
        assert!(info.main);
    }

    #[test]
    fn syntax_error_returns_none() {
        assert!(extract("def f(:\n", "bad.py").is_none());
    }
}

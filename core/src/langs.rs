//! Java, C#, Kotlin, Swift, PHP and Ruby declarations, plus block-end detection for all
//! regex languages. 1:1 port of LANG_PATTERNS, block_end() and _with_ranges() in
//! scripts/map_workspace.py, so both engines print identical `[La-b]` ranges.

use crate::sig::MAX_SIGNATURE;
use crate::text::{py_lstrip, py_strip};
use regex::Regex;
use std::sync::LazyLock;

const MODS_JAVA: &str = r"(?:(?:public|protected|private|static|final|abstract|sealed|non-sealed|strictfp|synchronized|native|default|transient|volatile)\s+)*";
const MODS_CS: &str = r"(?:(?:public|protected|private|internal|static|sealed|abstract|partial|readonly|unsafe|new|file|ref|async|override|virtual|extern|required)\s+)*";
const MODS_KT: &str = r"(?:(?:public|private|protected|internal|open|abstract|sealed|data|inline|value|enum|annotation|override|suspend|inner|companion|operator|infix|tailrec|external|actual|expect|private\(set\))\s+)*";
const MODS_SWIFT: &str = r"(?:(?:public|private|fileprivate|internal|open|final|static|class|override|mutating|nonmutating|convenience|required|indirect|@\w+(?:\([^)]*\))?)\s+)*";
const MODS_PHP: &str = r"(?:(?:public|protected|private|static|abstract|final|readonly)\s+)*";

const NOT_DECL: &[&str] = &[
    "return",
    "new",
    "else",
    "throw",
    "throws",
    "case",
    "if",
    "while",
    "for",
    "foreach",
    "switch",
    "catch",
    "synchronized",
    "do",
    "try",
    "await",
    "yield",
    "goto",
    "break",
    "continue",
    "in",
    "is",
    "as",
    "sizeof",
    "typeof",
    "nameof",
    "using",
    "lock",
    "fixed",
    "checked",
    "unchecked",
    "delete",
    "var",
    "val",
    "let",
    "const",
    "default",
    "assert",
    "when",
    "where",
    "super",
    "this",
    "echo",
    "print",
    "import",
    "package",
    "namespace",
];

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Lang2 {
    Java,
    Cs,
    Kt,
    Swift,
    Php,
    Rb,
}

pub struct Pattern {
    kind: &'static str,
    re: Regex,
    name_g: usize,
    sig_g: usize,
    type_g: usize,
}

fn pat(kind: &'static str, re: String, name_g: usize, sig_g: usize, type_g: usize) -> Pattern {
    Pattern {
        kind,
        re: Regex::new(&re).expect("language pattern"),
        name_g,
        sig_g,
        type_g,
    }
}

static JAVA: LazyLock<Vec<Pattern>> = LazyLock::new(|| {
    vec![
        pat(
            "type",
            format!(
                r"^\s*(?:@\w+(?:\([^)]*\))?\s+)*{MODS_JAVA}(class|interface|enum|record|@interface)\s+([A-Za-z_$][\w$]*)"
            ),
            2,
            0,
            1,
        ),
        pat(
            "method",
            format!(
                r"^\s*(?:@\w+(?:\([^)]*\))?\s+)*{MODS_JAVA}(?:<[^>]*>\s+)?([\w$.]+(?:<[^>]*>)?(?:\[\])*)\s+([A-Za-z_$][\w$]*)\s*(\([^)]*\)?)"
            ),
            2,
            3,
            1,
        ),
        pat(
            "ctor",
            r"^\s*(?:public|protected|private)\s+([A-Z][\w$]*)\s*(\([^)]*\)?)".to_string(),
            1,
            2,
            0,
        ),
    ]
});
static CS: LazyLock<Vec<Pattern>> = LazyLock::new(|| {
    vec![
        pat(
            "type",
            format!(
                r"^\s*(?:\[[^\]]*\]\s*)*{MODS_CS}(class|interface|struct|enum|record(?:\s+struct|\s+class)?|namespace)\s+([A-Za-z_][\w.]*)"
            ),
            2,
            0,
            1,
        ),
        pat(
            "method",
            format!(
                r"^\s*(?:\[[^\]]*\]\s*)*{MODS_CS}([\w.]+(?:<[^>]*>)?\??(?:\[\])*)\s+([A-Za-z_][\w]*)\s*(?:<[^>]*>)?\s*(\([^)]*\)?)"
            ),
            2,
            3,
            1,
        ),
    ]
});
static KT: LazyLock<Vec<Pattern>> = LazyLock::new(|| {
    vec![
        pat(
            "type",
            format!(
                r"^\s*(?:@\w+(?:\([^)]*\))?\s+)*{MODS_KT}(class|interface|object)\s+([A-Za-z_][\w]*)"
            ),
            2,
            0,
            1,
        ),
        pat(
            "fun",
            format!(
                r"^\s*(?:@\w+(?:\([^)]*\))?\s+)*{MODS_KT}fun\s+(?:<[^>]*>\s*)?(?:[\w.]+\.)?([A-Za-z_][\w]*)\s*(\([^)]*\)?)"
            ),
            1,
            2,
            0,
        ),
    ]
});
static SWIFT: LazyLock<Vec<Pattern>> = LazyLock::new(|| {
    vec![
        pat(
            "type",
            format!(
                r"^\s*{MODS_SWIFT}(class|struct|enum|protocol|extension|actor)\s+([A-Za-z_][\w.]*)"
            ),
            2,
            0,
            1,
        ),
        pat(
            "func",
            format!(r"^\s*{MODS_SWIFT}func\s+([A-Za-z_][\w]*)\s*(?:<[^>]*>)?\s*(\([^)]*\)?)"),
            1,
            2,
            0,
        ),
    ]
});
static PHP: LazyLock<Vec<Pattern>> = LazyLock::new(|| {
    vec![
        pat(
            "type",
            format!(r"^\s*{MODS_PHP}(class|interface|trait|enum)\s+([A-Za-z_][\w]*)"),
            2,
            0,
            1,
        ),
        pat(
            "function",
            format!(r"^\s*{MODS_PHP}function\s+&?\s*([A-Za-z_][\w]*)\s*(\([^)]*\)?)"),
            1,
            2,
            0,
        ),
    ]
});
static RB: LazyLock<Vec<Pattern>> = LazyLock::new(|| {
    vec![
        pat(
            "type",
            r"^\s*(class|module)\s+([A-Z][\w:]*)".to_string(),
            2,
            0,
            1,
        ),
        pat(
            "def",
            r"^\s*def\s+((?:self\.)?[\w?!=\[\]+\-*/<>%]+)\s*(\([^)]*\)?)?".to_string(),
            1,
            2,
            0,
        ),
    ]
});

static CHAR_LITERAL: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^'(?:\\.[^']*|[^'\\])'").unwrap());
static WS: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\s+").unwrap());
static MAIN_JAVA: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"\bstatic\s+void\s+main\s*\(").unwrap());
static MAIN_CS: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"\bstatic\s+(?:async\s+)?(?:void|int|Task(?:<int>)?)\s+Main\s*\(").unwrap()
});
static MAIN_KT: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"(?m)^\s*fun\s+main\s*\(").unwrap());
static MAIN_SWIFT: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"(?m)^\s*@main\b").unwrap());

pub fn lang2_for(ext: &str) -> Option<Lang2> {
    match ext {
        ".java" => Some(Lang2::Java),
        ".cs" => Some(Lang2::Cs),
        ".kt" | ".kts" => Some(Lang2::Kt),
        ".swift" => Some(Lang2::Swift),
        ".php" => Some(Lang2::Php),
        ".rb" => Some(Lang2::Rb),
        _ => None,
    }
}

static IMP_JAVA: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"(?m)^\s*import\s+(?:static\s+)?([\w.]+(?:\.\*)?)\s*;").unwrap());
static IMP_KT: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?m)^\s*import\s+([\w.]+(?:\.\*)?)(?:\s+as\s+\w+)?\s*;?[ \t]*$").unwrap()
});
static IMP_CS: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?m)^\s*(?:global\s+)?using\s+(?:static\s+)?([A-Za-z_][\w.]*)\s*;").unwrap()
});
static IMP_PHP: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(concat!(
        r#"(?m)^\s*(?:use\s+([A-Za-z_\\][\w\\]*)(?:\s+as\s+\w+)?\s*;"#,
        r#"|(?:require|include)(?:_once)?\s*\(?\s*(?:__DIR__\s*\.\s*)?['"]([^'"]+)['"])"#
    ))
    .unwrap()
});
static IMP_RB: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r#"(?m)^\s*(require_relative|require)\s*\(?\s*['"]([^'"]+)['"]"#).unwrap()
});

/// Import strings for Java/Kotlin/C#/PHP/Ruby (mirrors extract_lang2_imports()).
pub fn imports_for(lang: Lang2, text: &str) -> Vec<String> {
    let re: &Regex = match lang {
        Lang2::Java => &IMP_JAVA,
        Lang2::Kt => &IMP_KT,
        Lang2::Cs => &IMP_CS,
        Lang2::Php => &IMP_PHP,
        Lang2::Rb => &IMP_RB,
        Lang2::Swift => return Vec::new(),
    };
    let mut out: Vec<String> = Vec::new();
    for c in re.captures_iter(text) {
        let g = |i: usize| c.get(i).map(|m| m.as_str()).unwrap_or("");
        let spec = match lang {
            Lang2::Php => {
                if c.get(1).is_some() {
                    format!("use:{}", g(1).trim_start_matches('\\'))
                } else {
                    format!("file:{}", g(2))
                }
            }
            Lang2::Rb => {
                let kind = if g(1) == "require_relative" {
                    "rel"
                } else {
                    "req"
                };
                format!("{kind}:{}", g(2))
            }
            _ => g(1).to_string(),
        };
        if !out.contains(&spec) {
            out.push(spec);
        }
    }
    out
}

pub fn main_for(lang: Lang2, text: &str) -> bool {
    match lang {
        Lang2::Java => MAIN_JAVA.is_match(text),
        Lang2::Cs => MAIN_CS.is_match(text),
        Lang2::Kt => MAIN_KT.is_match(text),
        Lang2::Swift => MAIN_SWIFT.is_match(text),
        Lang2::Php | Lang2::Rb => false,
    }
}

/// Block-scanner flavour: how quotes, comments and block ends work.
#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Flavor {
    /// `'` starts a string (JS/TS)
    Plain,
    /// `'` is a char literal or a lifetime (Rust, Go, Java, C#, Kotlin, Swift)
    CharLit,
    /// like Plain, plus `#` line comments
    Php,
    /// `end`-terminated blocks
    Ruby,
}

pub fn flavor_of2(lang: Lang2) -> Flavor {
    match lang {
        Lang2::Php => Flavor::Php,
        Lang2::Rb => Flavor::Ruby,
        _ => Flavor::CharLit,
    }
}

pub fn indent_of(line: &str) -> usize {
    indent(line)
}

fn indent(line: &str) -> usize {
    line.chars().count() - py_lstrip(line).chars().count()
}

fn char_len_at(s: &str, k: usize) -> usize {
    s[k..].chars().next().map(char::len_utf8).unwrap_or(1)
}

static JS_REGEX_LITERAL: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^/(?:\\.|\[(?:\\.|[^\]\\])*\]|[^/\\\[])+/[A-Za-z]*").unwrap());
const REGEX_AFTER: &str = "(,=:[!&|?{};+-*%~^"; // not < > (JSX closing tags)
const REGEX_KEYWORDS: &[&str] = &[
    "return", "typeof", "case", "delete", "void", "throw", "in", "of", "yield", "await", "else",
];
const JS_CONTINUES: &[&str] = &[
    "=>", "(", "[", "{", ",", "+", "-", "*", "/", "%", "&&", "||", "??", "?", ":", "=", ".", "`",
    "\\",
];
const JS_CONTINUATION_START: &[&str] = &[
    ".", "?", ":", "&&", "||", "??", "+", "-", "*", "/", "%", ",", "{", "(", "[", ")", "]", "`",
    "=>", "=",
];

/// Cross-line lexer state (mirrors LexState in map_workspace.py).
#[derive(Default)]
pub struct LexState {
    in_block: bool,
    mquote: Option<&'static str>,
}

fn is_ident_char(c: char) -> bool {
    c.is_alphanumeric() || c == '_' || c == '$'
}

fn regex_allowed(line: &str, k: usize, prev: Option<char>) -> bool {
    match prev {
        None => return true,
        Some(p) if REGEX_AFTER.contains(p) => return true,
        _ => {}
    }
    let before = line[..k].trim_end_matches(crate::text::is_py_space);
    REGEX_KEYWORDS.iter().any(|w| {
        before.ends_with(w)
            && !before[..before.len() - w.len()]
                .chars()
                .next_back()
                .is_some_and(is_ident_char)
    })
}

/// Code characters of `line` (outside strings, char/regex literals and comments).
/// Mirrors code_chars() in map_workspace.py; used by block_end() and comment_mask().
pub fn code_chars(line: &str, state: &mut LexState, flavor: Flavor) -> Vec<char> {
    let mut out = Vec::new();
    let n = line.len();
    let mut k = 0usize;
    let mut quote: Option<char> = None;
    let mut prev: Option<char> = None;
    while k < n {
        let c = line[k..].chars().next().unwrap_or(' ');
        if state.in_block {
            if line[k..].starts_with("*/") {
                state.in_block = false;
                k += 2;
            } else {
                k += c.len_utf8();
            }
            continue;
        }
        if let Some(mq) = state.mquote {
            if c == '\\' {
                k += 1;
                if k < n {
                    k += char_len_at(line, k);
                }
            } else if line[k..].starts_with(mq) {
                k += mq.len();
                state.mquote = None;
            } else {
                k += c.len_utf8();
            }
            continue;
        }
        if let Some(q) = quote {
            if c == '\\' {
                k += 1;
                if k < n {
                    k += char_len_at(line, k);
                }
                continue;
            }
            if c == q {
                quote = None;
            }
            k += c.len_utf8();
            continue;
        }
        if line[k..].starts_with("//") || (flavor == Flavor::Php && c == '#') {
            break;
        }
        if line[k..].starts_with("/*") {
            state.in_block = true;
            k += 2;
            continue;
        }
        if line[k..].starts_with("\"\"\"") {
            state.mquote = Some("\"\"\"");
            k += 3;
            continue;
        }
        match c {
            '`' => {
                state.mquote = Some("`");
                k += 1;
                continue;
            }
            '"' => {
                quote = Some('"');
                k += 1;
                continue;
            }
            '\'' => {
                if flavor == Flavor::CharLit {
                    k += CHAR_LITERAL.find(&line[k..]).map(|m| m.end()).unwrap_or(1);
                    continue;
                }
                quote = Some('\'');
                k += 1;
                continue;
            }
            '/' if flavor == Flavor::Plain && regex_allowed(line, k, prev) => {
                if let Some(m) = JS_REGEX_LITERAL.find(&line[k..]) {
                    k += m.end();
                    prev = Some('/');
                    continue;
                }
            }
            _ => {}
        }
        out.push(c);
        if !crate::text::is_py_space(c) {
            prev = Some(c);
        }
        k += c.len_utf8();
    }
    out
}

fn next_code_line_continues(lines: &[&str], i: usize) -> bool {
    for line in lines.iter().skip(i + 1) {
        let text = py_strip(line);
        if !text.is_empty() && !text.starts_with("//") {
            return JS_CONTINUATION_START.iter().any(|p| text.starts_with(p));
        }
    }
    false
}

/// 0-based index of the last line of the block starting at `start` (see block_end()).
pub fn block_end(lines: &[&str], start: usize, flavor: Flavor) -> usize {
    if flavor == Flavor::Ruby {
        let ind = indent(lines[start]);
        for (i, line) in lines.iter().enumerate().skip(start + 1) {
            let text = py_strip(line);
            if !text.is_empty() && indent(line) <= ind {
                return if text == "end" || text.starts_with("end ") || text.starts_with("end#") {
                    i
                } else {
                    start
                };
            }
        }
        return start;
    }
    let mut depth: i64 = 0;
    let mut opened = false;
    let mut parens: i64 = 0;
    let mut angles: i64 = 0;
    let mut state = LexState::default();
    for (i, line) in lines.iter().enumerate().skip(start) {
        let chars = code_chars(line, &mut state, flavor);
        for (k, &c) in chars.iter().enumerate() {
            // Before the body opens, braces inside generics (`class Hono<S = {}>`) are types.
            if !opened && parens == 0 {
                if c == '<' && opens_generic(&chars, k) {
                    angles += 1;
                } else if c == '>'
                    && angles > 0
                    && (k == 0 || (chars[k - 1] != '=' && chars[k - 1] != '-'))
                {
                    angles -= 1;
                }
            }
            if angles > 0 && !opened && c != '(' && c != ')' {
                continue;
            }
            match c {
                '(' => parens += 1,
                ')' => parens = (parens - 1).max(0),
                // Braces inside (...) belong to arguments (destructuring, struct{}
                // types, callbacks); only top-level braces delimit the block.
                '{' if parens == 0 => {
                    depth += 1;
                    opened = true;
                }
                '}' if parens == 0 => {
                    depth -= 1;
                    if opened && depth <= 0 {
                        return i;
                    }
                }
                _ => {}
            }
        }
        let code: String = chars.iter().collect();
        let code = code.trim_end_matches(crate::text::is_py_space);
        if !opened
            && angles == 0
            && line
                .trim_end_matches(crate::text::is_py_space)
                .ends_with(';')
        {
            return i;
        }
        if flavor == Flavor::Plain
            && !opened
            && parens == 0
            && angles == 0
            && !code.is_empty()
            && !JS_CONTINUES.iter().any(|s| code.ends_with(s))
            && state.mquote.is_none()
            && !state.in_block
            && !next_code_line_continues(lines, i)
        {
            return i;
        }
    }
    if opened {
        lines.len() - 1
    } else {
        start
    }
}

/// `<` right after a name (`class Hono<`, `Vec<`), not `a < b`, `<=`, `<<` or `operator<(`.
fn opens_generic(chars: &[char], k: usize) -> bool {
    let before = if k > 0 { chars[k - 1] } else { ' ' };
    let after = chars.get(k + 1).copied().unwrap_or(' ');
    (before.is_alphanumeric() || before == '_' || before == '$')
        && !matches!(after, '(' | '=' | '<')
}

/// Per line: does it *start* inside a /* */ comment or a multi-line `...` / """..."""
/// string? Mirrors comment_mask() in map_workspace.py.
pub fn comment_mask(lines: &[&str], flavor: Flavor) -> Vec<bool> {
    let mut mask = Vec::with_capacity(lines.len());
    let mut state = LexState::default();
    for line in lines {
        mask.push(state.in_block || state.mquote.is_some());
        if flavor != Flavor::Ruby {
            code_chars(line, &mut state, flavor);
        }
    }
    mask
}

pub fn is_comment_line(text: &str, flavor: Flavor) -> bool {
    let t = py_strip(text);
    t.starts_with("//")
        || t.starts_with("/*")
        || t.starts_with('*')
        || ((flavor == Flavor::Php || flavor == Flavor::Ruby) && t.starts_with('#'))
}

/// `text [La-b]`, never running into the next declaration at the same or a shallower indent.
pub fn with_ranges(lines: &[&str], found: &[(usize, String)], flavor: Flavor) -> Vec<String> {
    let mut out = Vec::with_capacity(found.len());
    for (idx, (start, text)) in found.iter().enumerate() {
        let start = *start;
        let mut end = block_end(lines, start, flavor);
        let ind = indent(lines[start]);
        for (nxt, _) in &found[idx + 1..] {
            if *nxt > start && indent(lines[*nxt]) <= ind {
                end = end.min(nxt - 1);
                break;
            }
        }
        while end > start
            && (py_strip(lines[end]).is_empty() || is_comment_line(lines[end], flavor))
        {
            end -= 1;
        }
        let end = end.max(start);
        if end == start {
            out.push(format!("{text} [L{}]", start + 1));
        } else {
            out.push(format!("{text} [L{}-{}]", start + 1, end + 1));
        }
    }
    out
}

/// Declarations of one line for the Lang2 languages (None if the line declares nothing).
pub fn declare(lang: Lang2, line: &str) -> Option<String> {
    let table: &Vec<Pattern> = match lang {
        Lang2::Java => &JAVA,
        Lang2::Cs => &CS,
        Lang2::Kt => &KT,
        Lang2::Swift => &SWIFT,
        Lang2::Php => &PHP,
        Lang2::Rb => &RB,
    };
    for p in table.iter() {
        let m = match p.re.captures(line) {
            Some(m) => m,
            None => continue,
        };
        let g = |i: usize| m.get(i).map(|x| x.as_str()).unwrap_or("");
        let name = g(p.name_g);
        if NOT_DECL.contains(&name)
            || (p.type_g > 0 && p.kind != "type" && NOT_DECL.contains(&g(p.type_g)))
        {
            continue;
        }
        let trimmed = line.trim_end_matches(crate::text::is_py_space);
        if (p.kind == "method" || p.kind == "ctor")
            && trimmed.ends_with(';')
            && !line.contains("=>")
        {
            continue;
        }
        let mut sig = if p.sig_g > 0 {
            WS.replace_all(g(p.sig_g), " ").into_owned()
        } else {
            String::new()
        };
        if sig.chars().count() > MAX_SIGNATURE {
            sig = sig.chars().take(MAX_SIGNATURE - 1).collect::<String>() + "…";
        }
        let label = match p.kind {
            "type" => format!(
                "{} {name}",
                g(p.type_g).split_whitespace().collect::<Vec<_>>().join(" ")
            ),
            "method" | "ctor" => format!("{name}{sig}"),
            kind => format!("{kind} {name}{sig}"),
        };
        return Some(if indent(line) > 0 && p.kind != "type" {
            format!("  .{label}")
        } else {
            label
        });
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn java_ranges_skip_strings_chars_comments() {
        let src = "public class Shop {\n    public BigDecimal total(String c) {\n        String s = \"}{\";\n        char x = '}';\n        return y; // }\n    }\n    abstract void todo();\n}\n";
        let lines: Vec<&str> = src.lines().collect();
        let found: Vec<(usize, String)> = lines
            .iter()
            .enumerate()
            .filter_map(|(i, l)| declare(Lang2::Java, l).map(|t| (i, t)))
            .collect();
        assert_eq!(
            with_ranges(&lines, &found, Flavor::CharLit),
            vec!["class Shop [L1-8]", "  .total(String c) [L2-6]"]
        );
    }

    #[test]
    fn ruby_end_and_rust_lifetimes() {
        let rb = "class Cart\n  def total(x)\n    1\n  end\nend\n";
        let lines: Vec<&str> = rb.lines().collect();
        assert_eq!(block_end(&lines, 1, Flavor::Ruby), 3);
        assert_eq!(block_end(&lines, 0, Flavor::Ruby), 4);
        let rs = "fn f(x: &'static str) {\n    let c = '{';\n}\n";
        let lines: Vec<&str> = rs.lines().collect();
        assert_eq!(block_end(&lines, 0, Flavor::CharLit), 2);
    }
}

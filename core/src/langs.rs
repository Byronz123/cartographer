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

fn indent(line: &str) -> usize {
    line.chars().count() - py_lstrip(line).chars().count()
}

fn char_len_at(s: &str, k: usize) -> usize {
    s[k..].chars().next().map(char::len_utf8).unwrap_or(1)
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
    let mut in_block = false;
    let mut mquote: Option<&str> = None;
    for (i, line) in lines.iter().enumerate().skip(start) {
        let n = line.len();
        let mut k = 0usize;
        let mut quote: Option<char> = None;
        while k < n {
            let c = line[k..].chars().next().unwrap_or(' ');
            if in_block {
                if line[k..].starts_with("*/") {
                    in_block = false;
                    k += 2;
                } else {
                    k += c.len_utf8();
                }
                continue;
            }
            if let Some(mq) = mquote {
                if c == '\\' {
                    k += 1;
                    if k < n {
                        k += char_len_at(line, k);
                    }
                } else if line[k..].starts_with(mq) {
                    k += mq.len();
                    mquote = None;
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
                in_block = true;
                k += 2;
                continue;
            }
            if line[k..].starts_with("\"\"\"") {
                mquote = Some("\"\"\"");
                k += 3;
                continue;
            }
            match c {
                '`' => mquote = Some("`"),
                '"' => quote = Some('"'),
                '\'' => {
                    if flavor == Flavor::CharLit {
                        k += CHAR_LITERAL.find(&line[k..]).map(|m| m.end()).unwrap_or(1);
                        continue;
                    }
                    quote = Some('\'');
                }
                '{' => {
                    depth += 1;
                    opened = true;
                }
                '}' => {
                    depth -= 1;
                    if opened && depth <= 0 {
                        return i;
                    }
                }
                _ => {}
            }
            k += c.len_utf8();
        }
        if !opened
            && line
                .trim_end_matches(crate::text::is_py_space)
                .ends_with(';')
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
        while end > start && py_strip(lines[end]).is_empty() {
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

//! Python def/class header scanner. 1:1 port of `_find_decl`, `_scan_header`,
//! `_skip_string` and `_clean_signature` in scripts/map_workspace.py, so both
//! engines print byte-identical signatures (type hints, defaults, return types).

use regex::Regex;
use std::sync::LazyLock;

pub const MAX_SIGNATURE: usize = 160;

static STR_START: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r#"^(?i:rb|br|fr|rf|[rubf])?('''|"""|'|")"#).unwrap());
static WS: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\s+").unwrap());
static OPEN_SPACE: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"([(\[]) ").unwrap());
static SPACE_CLOSE: LazyLock<Regex> = LazyLock::new(|| Regex::new(r" ([)\],])").unwrap());

fn is_ident(c: char) -> bool {
    c.is_alphanumeric() || c == '_'
}

fn char_at(src: &str, k: usize) -> Option<char> {
    src.get(k..).and_then(|s| s.chars().next())
}

/// Byte index just after `<kw...> NAME` at or after `start` (keywords as whole words).
pub fn find_decl(src: &str, start: usize, keywords: &[&str], name: &str) -> Option<usize> {
    if name.is_empty() || start > src.len() {
        return None;
    }
    let mut i = start;
    loop {
        let idx = i + src.get(i..)?.find(name)?;
        i = idx + name.chars().next().map(char::len_utf8).unwrap_or(1);
        let end = idx + name.len();
        if char_at(src, end).is_some_and(is_ident) {
            continue;
        }
        let mut pos = idx;
        let mut ok = true;
        for kw in keywords.iter().rev() {
            let trimmed = src[..pos].trim_end_matches(char::is_whitespace);
            let j = trimmed.len();
            if j == pos || !trimmed.ends_with(kw) {
                ok = false;
                break;
            }
            pos = j - kw.len();
            if src[..pos].chars().next_back().is_some_and(is_ident) {
                ok = false;
                break;
            }
        }
        if ok {
            return Some(end);
        }
    }
}

fn skip_string(src: &str, mut k: usize, quote: &str) -> usize {
    let n = src.len();
    while k < n {
        let c = match char_at(src, k) {
            Some(c) => c,
            None => return n,
        };
        if c == '\\' {
            k += 1;
            if let Some(c2) = char_at(src, k) {
                k += c2.len_utf8();
            }
            continue;
        }
        if src[k..].starts_with(quote) {
            return k + quote.len();
        }
        if quote.len() == 1 && c == '\n' {
            return k;
        }
        k += c.len_utf8();
    }
    n
}

/// Header text from `k` up to the `:` at bracket depth 0 (comments dropped), or None.
fn scan_header(src: &str, mut k: usize) -> Option<String> {
    let n = src.len();
    let mut out = String::new();
    let mut depth: i64 = 0;
    while k < n {
        let c = char_at(src, k)?;
        if c == '#' {
            while k < n && src.as_bytes()[k] != b'\n' {
                k += char_at(src, k).map(char::len_utf8).unwrap_or(1);
            }
            continue;
        }
        if c == '\\' && src[k + 1..].starts_with('\n') {
            out.push(' ');
            k += 2;
            continue;
        }
        if "'\"rRuUbBfF".contains(c) {
            let prev_ident = src[..k].chars().next_back().is_some_and(is_ident);
            if !prev_ident {
                if let Some(caps) = STR_START.captures(&src[k..]) {
                    let whole = caps.get(0).map(|m| m.end()).unwrap_or(0);
                    let quote = caps.get(1).map(|m| m.as_str()).unwrap_or("\"");
                    let end = skip_string(src, k + whole, quote);
                    out.push_str(&src[k..end]);
                    k = end;
                    continue;
                }
            }
        }
        match c {
            '(' | '[' | '{' => depth += 1,
            ')' | ']' | '}' => {
                depth -= 1;
                if depth == 0 {
                    while out.ends_with(char::is_whitespace) {
                        out.pop();
                    }
                    if out.ends_with(',') {
                        out.pop();
                    }
                }
            }
            ':' if depth <= 0 => return Some(out),
            _ => {}
        }
        out.push(c);
        k += c.len_utf8();
    }
    None
}

fn clean_signature(text: &str, is_method: bool) -> String {
    let collapsed = WS.replace_all(text, " ");
    let mut sig = collapsed.trim().to_string();
    sig = OPEN_SPACE.replace_all(&sig, "$1").into_owned();
    sig = SPACE_CLOSE.replace_all(&sig, "$1").into_owned();
    if is_method {
        for first in ["(self", "(cls"] {
            if let Some(rest) = sig.strip_prefix(first) {
                if rest.starts_with(',') || rest.starts_with(')') {
                    let rest = rest
                        .strip_prefix(", ")
                        .or_else(|| rest.strip_prefix(','))
                        .unwrap_or(rest);
                    sig = format!("({rest}");
                    break;
                }
            }
        }
    }
    if sig.chars().count() > MAX_SIGNATURE {
        sig = sig.chars().take(MAX_SIGNATURE - 1).collect::<String>() + "…";
    }
    sig
}

/// Signature (params + return type, or class bases) of the def/class at or after `start`.
pub fn signature(
    src: &str,
    start: usize,
    keywords: &[&str],
    name: &str,
    is_method: bool,
) -> String {
    let mut k = match find_decl(src, start, keywords, name) {
        Some(k) => k,
        None => return String::new(),
    };
    while k < src.len() && matches!(src.as_bytes()[k], b' ' | b'\t') {
        k += 1;
    }
    if k < src.len() && src.as_bytes()[k] == b'[' {
        let mut depth = 0i64;
        while k < src.len() {
            match src.as_bytes()[k] {
                b'[' => depth += 1,
                b']' => {
                    depth -= 1;
                    if depth == 0 {
                        k += 1;
                        break;
                    }
                }
                _ => {}
            }
            k += char_at(src, k).map(char::len_utf8).unwrap_or(1);
        }
    }
    match scan_header(src, k) {
        Some(h) => clean_signature(&h, is_method),
        None => String::new(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn signatures() {
        let src =
            "def find(self, user_id: int, *, tag: str = \"a:)\") -> \"U | None\":\n    pass\n";
        assert_eq!(
            signature(src, 0, &["def"], "find", true),
            "(user_id: int, *, tag: str = \"a:)\") -> \"U | None\""
        );
        let src = "async def save(\n    self,\n    db: \"S\",   # c\n    n: int = 3,\n) -> None:\n";
        assert_eq!(
            signature(src, 0, &["async", "def"], "save", true),
            "(db: \"S\", n: int = 3) -> None"
        );
        let src = "class Repo(Base, metaclass=M):  # x\n";
        assert_eq!(
            signature(src, 0, &["class"], "Repo", false),
            "(Base, metaclass=M)"
        );
        assert_eq!(signature("class P:\n", 0, &["class"], "P", false), "");
        let src = "def lam(f=lambda x: x + 1, s=r'\\'#', t=f\"{1}:\"): pass\n";
        assert_eq!(
            signature(src, 0, &["def"], "lam", false),
            "(f=lambda x: x + 1, s=r'\\'#', t=f\"{1}:\")"
        );
        assert_eq!(
            signature("def selfish(selfx): pass", 0, &["def"], "selfish", true),
            "(selfx)"
        );
        assert_eq!(
            signature("x = undef f(): pass", 0, &["def"], "f", false),
            ""
        );
    }
}

#!/usr/bin/env python3
"""Line rules for code review: security holes, AI slop and leftovers.

`checkpoint_manager.py --verify` runs them on the lines you added. Run this file
directly to audit existing code:

    python3 review.py [PATH ...] [--only security|slop|leftover] [--tests] [--max N]

Every rule is one line of evidence: it never reads more than the line and its
neighbours, so a hit is cheap to check and a miss is never claimed as safety.
Uses only the Python standard library.
"""

import argparse
import ast
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import map_workspace  # noqa: E402  (same directory, stdlib only)

CODE_EXTS = {".py", ".pyw"} | set(map_workspace.REGEX_RULES)
TEXT_EXTS = CODE_EXTS | {".json", ".toml", ".yaml", ".yml", ".ini", ".cfg", ".env", ".sh", ".md"}
PY = {".py", ".pyw"}
JS = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"}
CONFIG = TEXT_EXTS - {".md"}
HASH_COMMENT = PY | {".rb", ".sh", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".env"}
ORDER = ("security", "slop", "leftover")
SHOW_MAX = 70

_STRING = re.compile(r"""(['"`])(?:\\.|(?!\1).)*\1""")
_SECRET_NAME = r"(?:api[_-]?key|secret|passw(?:or)?d|token|private[_-]?key|client[_-]?secret)"


# --------------------------------------------------------------------------- #
# Splitting a line into code and comment
# --------------------------------------------------------------------------- #
def split_comment(text, ext):
    """(code, comment body or None) for one line. Quotes are tracked so a `#` or `//`
    inside a string is not a comment."""
    hash_ok = ext in HASH_COMMENT or ext == ".php"
    slash_ok = ext not in HASH_COMMENT
    quote, k, n = None, 0, len(text)
    while k < n:
        c = text[k]
        if quote:
            if c == "\\":
                k += 2
                continue
            if c == quote:
                quote = None
        elif c in "'\"`":
            if c == "'" and ext in {".rs", ".go", ".java", ".cs", ".kt", ".swift"}:
                m = re.match(r"'(?:\\.[^']*|[^'\\])'", text[k:])
                k += m.end() if m else 1
                continue
            quote = c
        elif hash_ok and c == "#" and not (ext == ".rs" and text.startswith("#[", k)):
            return text[:k], text[k + 1:].strip()
        elif slash_ok and text.startswith("//", k):
            return text[:k], text[k + 2:].strip()
        elif slash_ok and text.startswith("/*", k):
            body = text[k + 2:]
            return text[:k], body.split("*/", 1)[0].strip(" *")
        k += 1
    return text, None


def code_only(text, ext):
    """The code part of a line with string literals emptied."""
    return _STRING.sub("''", split_comment(text, ext)[0])


# --------------------------------------------------------------------------- #
# Security
# --------------------------------------------------------------------------- #
_SQL_SHAPE = re.compile(r"(?i)\b(select\b.*\bfrom|insert\s+into|update\s+\S+\s+set|delete\s+from|"
                        r"drop\s+table|alter\s+table)\b")
_LITERAL = re.compile(r"""(?:(?<!\w)(?P<prefix>[rRbBuUfF]{1,2}))?(?P<q>"|'|`)(?P<body>(?:\\.|(?!(?P=q)).)*)(?P=q)""")


def sql_from_string(text, ext):
    """A SQL statement built by interpolation or concatenation instead of parameters."""
    for m in _LITERAL.finditer(text):
        body = m.group("body")
        if not _SQL_SHAPE.search(body):
            continue
        prefix, q = (m.group("prefix") or "").lower(), m.group("q")
        after = text[m.end():m.end() + 12]
        if "f" in prefix and re.search(r"\{[^}]", body):
            return True
        if q == "`" and "${" in body:
            return True
        if ext == ".rb" and q == '"' and "#{" in body:
            return True
        if ext == ".php" and q == '"' and re.search(r"\$\w", body):
            return True
        if re.match(r"\s*(\+|%\s*[\w(]|\.\s*format\(|\.\s*\$|\.\s*[\w(])", after) and ext != ".go":
            if not (ext in PY and re.match(r"\s*\.\s*(strip|lower|upper|split|join|encode)\(", after)):
                return True
        if ext == ".go" and re.search(r"Sprintf\(\s*$", text[:m.start()]) and re.search(r"%[sdvq]", body):
            return True
    return False


_REQUEST = r"\b(?:request|req|ctx|c)\.(?:args|form|query|params|body|files|values|GET|POST|json|Query|Param|PostForm|FormValue)\b"

SECURITY = [  # (match, message, extensions or None for every text file, kind)
    (re.compile(r"-----BEGIN ([A-Z]+ )?PRIVATE KEY-----"), "private key in the source", None, "raw"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b|\bgh[pousr]_[A-Za-z0-9]{36}\b|\bxox[baprs]-[A-Za-z0-9-]{10,}|"
                r"\b(sk|rk)_live_[0-9A-Za-z]{16,}|\bAIza[0-9A-Za-z_-]{35}\b"),
     "hard-coded credential (cloud/API token)", None, "raw"),
    (re.compile(rf"(?i)\b\w*{_SECRET_NAME}\w*\s*[:=]\s*['\"][^'\"\s]{{12,}}['\"]"),
     "possible hard-coded secret", None, "raw"),
    (re.compile(r"\b[a-z][a-z0-9+.-]*://[^/\s:@'\"]+:(?!\*+@|\$\{|\{|%|<)[^/\s@'\"]{3,}@"),
     "password inside a connection URL", None, "raw"),
    (sql_from_string, "SQL built from a string: use query parameters", "code", "raw"),
    (re.compile(r"(?<![\w.])(eval|exec)\s*\("), "eval/exec runs arbitrary code", PY, "code"),
    (re.compile(r"(?<![\w.])eval\s*\(|\bnew\s+Function\s*\("), "eval/new Function runs arbitrary code", JS, "code"),
    (re.compile(r"\bshell\s*=\s*True\b"), "shell=True: pass an argument list, no shell", PY, "code"),
    (re.compile(r"\bos\.(system|popen)\s*\("), "shell command via os.system/os.popen: use subprocess with a list",
     PY, "code"),
    (re.compile(r"\b(exec|execSync)\s*\(\s*(`[^`]*\$\{|['\"][^'\"]*['\"]\s*\+)"),
     "shell command built from a string: use execFile/spawn with an argument list", JS, "raw"),
    (re.compile(r"\bexec\.Command(Context)?\(\s*(ctx\s*,\s*)?\"(sh|bash|cmd)\"\s*,\s*\"(-c|/c)\""),
     "command run through a shell: pass the program and arguments directly", {".go"}, "raw"),
    (re.compile(r"\b(pickle|cPickle|marshal|dill)\.loads?\s*\(|\bshelve\.open\s*\("),
     "pickle/marshal load runs code from the data: only for data you wrote", PY, "code"),
    (re.compile(r"\byaml\.load\s*\((?![^)]*Safe)"), "yaml.load without SafeLoader: use yaml.safe_load", PY, "code"),
    (re.compile(r"\bunserialize\s*\("), "unserialize on input can build any object: use json_decode", {".php"}, "code"),
    (re.compile(r"\bverify\s*=\s*False\b|\b_create_unverified_context\b|\bCERT_NONE\b"),
     "TLS certificate check off", PY, "code"),
    (re.compile(r"\brejectUnauthorized\s*:\s*false\b|NODE_TLS_REJECT_UNAUTHORIZED"), "TLS certificate check off",
     JS, "raw"),
    (re.compile(r"\bInsecureSkipVerify\s*:\s*true\b"), "TLS certificate check off", {".go"}, "code"),
    (re.compile(r"(?i)verify_signature['\"]?\s*:\s*False|algorithms\s*[=:]\s*\[\s*['\"]none['\"]"),
     "JWT signature not checked", CONFIG, "raw"),
    (re.compile(r"\bjwt\.decode\s*\("), "jwt.decode does not check the signature: use jwt.verify", JS, "code"),
    (re.compile(r"(?i)\b(md5|sha1|sha224|sha256|sha384|sha512)\b.*passw|passw\w*.*\b(md5|sha1|sha256|sha512)\b"),
     "password hashed with a fast hash: use bcrypt, scrypt or argon2", "code", "code"),
    (re.compile(r"(?i)\brandom\.(random|randint|randrange|choice|choices|getrandbits|sample)\s*\(.*"
                r"(token|secret|passw|otp|nonce|salt|api_?key|session)|"
                r"(token|secret|passw|otp|nonce|salt|api_?key|session)\w*\s*=.*\brandom\.(random|randint|randrange|"
                r"choice|choices|getrandbits|sample)\s*\("),
     "predictable random for a secret: use the secrets module", PY, "code"),
    (re.compile(r"(?i)(token|secret|passw|otp|nonce|salt|session)\w*\s*[:=].*\bMath\.random\s*\("),
     "predictable random for a secret: use crypto.randomUUID/getRandomValues", JS, "code"),
    (re.compile(r"(?i)Access-Control-Allow-Origin['\"]?\]?\s*[,:=]\s*['\"]\*['\"]|\borigins?\s*[:=]\s*['\"]\*['\"]|"
                r"\bAllowOrigins\s*:\s*\[\]string\{\s*\"\*\"|\bCORS\(\s*\w+\s*\)\s*$"),
     "CORS open to every origin: list the allowed origins", CONFIG, "raw"),
    (re.compile(r"\bdebug\s*=\s*True\b.*\)|^\s*DEBUG\s*=\s*True\b"),
     "debug mode on: production must turn it off", PY, "code"),
    (re.compile(r"\bmark_safe\s*\(|\|\s*safe\b|dangerouslySetInnerHTML|\.innerHTML\s*=|\btemplate\.HTML\s*\("),
     "unescaped HTML: escape any user data in it", CONFIG, "code"),
    (re.compile(rf"\b(open|send_file|send_from_directory|sendFile|readFile|readFileSync|createReadStream|"
                rf"os\.path\.join|path\.join|os\.Open|ioutil\.ReadFile)\s*\(.*{_REQUEST}"),
     "file path from request input: resolve it and check it stays inside the base folder", "code", "code"),
    (re.compile(rf"\b(requests\.(get|post|put|delete|head|request)|urlopen|httpx\.\w+|fetch|axios(\.\w+)?|"
                rf"http\.Get|http\.Post)\s*\(\s*{_REQUEST}"),
     "URL from request input (SSRF): allow-list the hosts", "code", "code"),
    (re.compile(r"\bchmod\s*\(.*\b0o?777\b|\bchmod\s+777\b|\bos\.Chmod\(.*\b0777\b"),
     "world-writable permissions", CONFIG, "code"),
    (re.compile(r"\btempfile\.mktemp\s*\("), "tempfile.mktemp is race-prone: use mkstemp or NamedTemporaryFile",
     PY, "code"),
    (re.compile(r"(?i)\b(log(ger|ging)?|console|print|fmt\.Print\w*|log\.Print\w*)\b[\w.]*\s*\(.*"
                r"\b(password|passwd|pwd|secret|api_?key|access_token|refresh_token|auth_token)\b"),
     "secret written to a log", "code", "code"),
]


SECRETS = {rule[0] for rule in SECURITY[:4]}  # these apply to tests and docs too


# --------------------------------------------------------------------------- #
# AI slop
# --------------------------------------------------------------------------- #
_NARRATES_CHANGE = re.compile(
    r"(?i)^(added|updated|changed|modified|fixed|removed|refactored|moved|renamed|replaced)"
    r"(\s*:|\s+(to|the|this|that|from|so|for|logic|code|version|here|it|them)\b)|"
    r"\b(as requested|per (your|the user'?s?) request|as you asked|i('ve| have) (added|changed|updated|fixed)|"
    r"now (we|this|it) (use|uses|handle|handles|check|checks|return|returns)|"
    r"(new|updated|improved|enhanced|refactored) (code|version|implementation|logic) (here|below|above)|"
    r"(this|the) (fix|change) (ensures|makes|handles))\b")
_PLACEHOLDER = re.compile(
    r"(?i)(\.\.\.|…)\s*(the )?(rest|existing|other|remaining)\b|"
    r"\b(existing|rest of( the)?|remaining|other) (code|logic|implementation|methods|fields)( \w+)? "
    r"(here|unchanged|stays|remains|goes|omitted)|"
    r"\byour (code|logic|implementation) (goes )?here\b|\bimplement(ation)? (this|me|goes here)\b|"
    r"\b(placeholder|stub) (implementation|logic|code)\b|\bsame as (before|above)\b|^unchanged\.?$")
_EMOJI = re.compile("[\U0001F300-\U0001FAFF✅❌✨⭐‼⁉]")
_FILLER = {"here", "we", "now", "then", "first", "next", "finally", "this", "will", "lets", "let's", "simply",
           "just", "basically", "below", "above", "code", "to", "i", "the", "step", "and"}
_VERBS = {"import", "imports", "define", "defines", "initialize", "initialise", "init", "create", "creates",
          "set", "sets", "get", "gets", "return", "returns", "call", "calls", "loop", "iterate", "increment",
          "decrement", "add", "adds", "append", "check", "checks", "print", "prints", "open", "close", "read",
          "write", "update", "assign", "declare", "instantiate", "convert", "calculate", "compute", "store",
          "save", "load", "fetch", "send", "parse", "run", "start", "sort", "raise", "throw", "log"}
_GENERIC = {"a", "an", "the", "of", "to", "for", "in", "on", "into", "from", "with", "and", "or", "it", "its",
            "this", "that", "new", "variable", "variables", "value", "values", "result", "results", "data",
            "function", "method", "class", "object", "list", "array", "dict", "map", "loop", "over", "through",
            "each", "all", "every", "item", "items", "element", "elements", "is", "are", "if", "whether",
            "necessary", "needed", "required", "module", "modules", "library", "libraries", "statement", "line",
            "number", "string", "counter", "instance", "constructor", "properties", "property", "attributes",
            "attribute", "parameters", "params", "args", "arguments", "response", "request", "true", "false",
            "none", "null", "by", "one", "default", "exists", "exist", "empty", "valid", "present"}
_WORD = re.compile(r"[A-Za-z][a-z]*|[A-Z]+(?![a-z])")


def _words(text):
    return [w.lower() for w in _WORD.findall(text)]


def _stem(w):
    for suf in ("ing", "es", "ed", "s"):
        if len(w) > len(suf) + 2 and w.endswith(suf):
            return w[:-len(suf)]
    return w


def _next_code(lines, n, ext):
    for k in range(n, min(len(lines), n + 3)):  # lines is 0-based; n is the 1-based comment line
        code = split_comment(lines[k], ext)[0].strip()
        if code:
            return code
    return ""


def restates_code(comment, code):
    """A comment made of a narrating verb plus words already in the code it sits on."""
    words = [w for w in re.findall(r"[a-z']+", comment.lower())]
    while words and words[0] in _FILLER:
        words.pop(0)
    if not words or words[0] not in _VERBS or len(words) > 8:
        return False
    if not code or re.search(r"[.?!]\s+\S", comment):
        return False
    have = {_stem(w) for w in _words(code)}
    rest = [_stem(w) for w in words[1:] if w not in _GENERIC and w not in _FILLER]
    return all(w in have for w in rest)


def _looks_like_code(body, ext):
    if len(body) < 4 or body.endswith((".", "?", "!")) or body[0].isupper() and " " in body and "(" not in body:
        return False
    if ext in PY:
        if not re.search(r"[=(\[:]|^(return|import|from|if|for|while|raise|print)\b", body):
            return False
        try:
            ast.parse(body.rstrip(":") + ("\n    pass" if body.rstrip().endswith(":") else ""))
        except (SyntaxError, ValueError):
            return False
        return not re.fullmatch(r"[A-Za-z_]\w*( [A-Za-z_]\w*)*", body) and not re.search(r"[A-Za-z] \(", body)
    return bool(re.fullmatch(r"(return\b.*|(const|let|var)\s+\w+\s*=.*|[\w.$\[\]]+\s*(=|\+=|-=)\s*[^=].*|"
                             r"[\w.$]+\(.*\)\s*;?|(if|for|while)\s*\(.*\)\s*\{?|\}\s*(else)?\s*\{?)\s*;?", body)
                and (body.endswith((";", "{", "}", ")")) or "=" in body))


def slop_comment(text, ext, n, lines):
    """Message for a comment that is AI slop, or None."""
    code, comment = split_comment(text, ext)
    if comment is None or not comment or code.strip().startswith("*") or comment.startswith(("!", "#!", "-*-", "noqa", "type:", "pylint",
                                                             "eslint", "@ts-", "nolint", "go:", "region",
                                                             "endregion", "fmt:", "pragma", "istanbul")):
        return None
    if _PLACEHOLDER.search(comment):
        return "placeholder comment: the code it stands for is missing"
    if _NARRATES_CHANGE.search(comment):
        return "comment narrates the change: that belongs in the commit message"
    if _EMOJI.search(comment):
        return "emoji in a code comment"
    target = code.strip() or _next_code(lines, n, ext)
    if restates_code(comment, target) and not _indented_example(text, ext):
        return "comment repeats the code: delete it, or say why instead of what"
    if not code.strip() and _looks_like_code(comment, ext) and not _in_doc_block(text, ext, n, lines):
        return "commented-out code: delete it (git keeps the history)"
    return None


def _indented_example(text, ext):
    marker = text[len(split_comment(text, ext)[0]):].lstrip()
    body = marker[2:] if marker.startswith(("//", "/*")) else marker[1:]
    return body.startswith(("\t", "  "))


def _in_doc_block(text, ext, n, lines):
    """An indented example inside a comment, or a comment line next to prose comment lines:
    documentation showing usage, not code switched off."""
    if _indented_example(text, ext):
        return True
    for k in (n - 2, n):  # 0-based neighbours of the 1-based line n
        if 0 <= k < len(lines):
            code, near = split_comment(lines[k], ext)
            if near and not code.strip() and (near.endswith((".", ":")) or
                                              (len(near.split()) >= 5 and not _looks_like_code(near, ext))):
                return True
    return False


_DOCSTRING = re.compile(r"""^\s*[rRuU]?("{3}|'{3})(.*?)\1\s*$""")
_DEF = re.compile(r"^\s*(async\s+)?(def|class)\s+(\w+)")


def slop_docstring(text, ext, n, lines):
    if ext not in PY:
        return None
    m = _DOCSTRING.match(text)
    if not m:
        return None
    for k in range(n - 2, max(-1, n - 12), -1):
        d = _DEF.match(lines[k]) if k < len(lines) else None
        if d:
            break
        if lines[k].strip().startswith(('"""', "'''", "@")) or not lines[k].strip():
            return None
    else:
        return None
    doc = [w for w in _words(m.group(2)) if w not in _GENERIC and w not in _FILLER]
    name = {_stem(w) for w in _words(d.group(3))}
    if len(_words(m.group(2))) <= 6 and all(_stem(w) in name or w in _VERBS for w in doc):
        return "docstring repeats the name: say what the name can't, or drop it"
    return None


SLOP = [slop_comment, slop_docstring]


# --------------------------------------------------------------------------- #
# Leftovers: debug code, swallowed errors, focused tests, open TODOs
# --------------------------------------------------------------------------- #
LEFTOVER = [
    (re.compile(r"^(<{7}|>{7})( |$)|^={7}$"), "merge conflict marker", "code", "raw"),
    (re.compile(r"^(<{7}|>{7})( |$)"), "merge conflict marker", TEXT_EXTS - CODE_EXTS, "raw"),
    (re.compile(r"\bbreakpoint\(\)|\bpdb\.set_trace\(|^\s*import i?pdb\b"), "debugger left in", PY, "code"),
    (re.compile(r"(^|[;{}\s])debugger\s*;?\s*$"), "debugger left in", JS, "code"),
    (re.compile(r"\bconsole\.log\("), "console.log left in? (fine if intended)", JS, "code"),
    (re.compile(r"\bdbg!\("), "dbg! left in", {".rs"}, "code"),
    (re.compile(r"\b(binding\.pry|byebug)\b"), "debugger left in", {".rb"}, "code"),
    (re.compile(r"\bvar_dump\(|\bdd\("), "debug dump left in", {".php"}, "code"),
    (re.compile(r"^\s*except\s*:|except\s+(BaseException|Exception)\s*(as\s+\w+\s*)?:\s*pass\b"),
     "error swallowed (bare except / except: pass)", PY, "code"),
    (re.compile(r"\bcatch\s*\([^)]*\)\s*\{\s*\}"), "error swallowed (empty catch)",
     JS | {".java", ".kt", ".cs", ".php"}, "code"),
    (re.compile(r"\bif\s+err\s*!=\s*nil\s*\{\s*\}"), "error swallowed (empty if err != nil)", {".go"}, "code"),
    (re.compile(r"\b(it|describe|test)\.only\(|\b(fit|fdescribe)\("), "focused test left in (.only)", JS, "code"),
    (re.compile(r"(#|//|/\*|<!--|^\s*\*|^\s*--)[^'\"]*(\b(TODO|FIXME)\b|\bXXX\s*:)"), "new TODO/FIXME", "code", "stripped"),
]
TODO_MESSAGE = "new TODO/FIXME"


def _applies(exts, ext):
    if exts is None:
        return ext in TEXT_EXTS or ext == ""
    if exts == "code":
        return ext in CODE_EXTS
    return ext in exts


def mask(shown):
    shown = re.sub(r"(['\"`])[^'\"`]{8,}\1", r"\1****\1", shown)
    shown = re.sub(r"(://[^/\s:@'\"]+:)[^/\s@'\"]+@", r"\1****@", shown)
    return SECURITY[1][0].sub("****", SECURITY[0][0].sub("****", shown))


def check_line(rel, n, text, lines, is_test=False):
    """(category, message) for the first rule a line breaks, or None. `lines` is the whole
    file (0-based) so comment rules can see the code they describe."""
    ext = Path(rel).suffix.lower()
    if ext not in TEXT_EXTS and ext != "":
        return None
    code = code_only(text, ext) if ext in CODE_EXTS else text
    stripped = _STRING.sub("''", text) if ext in CODE_EXTS else text
    subjects = {"raw": text, "code": code, "stripped": stripped}
    for category, rules in (("security", SECURITY), ("leftover", LEFTOVER[:2])):
        for match, msg, exts, kind in rules:
            if not _applies(exts, ext) or (is_test and category == "security" and match not in SECRETS):
                continue
            subject = subjects[kind]
            hit = match(subject, ext) if callable(match) and not hasattr(match, "search") else match.search(subject)
            if hit:
                return category, msg
    if ext in CODE_EXTS:
        for rule in SLOP:
            msg = rule(text, ext, n, lines)
            if msg:
                return "slop", msg
    for match, msg, exts, kind in LEFTOVER[2:]:
        if _applies(exts, ext) and match.search(subjects[kind]):
            return "leftover", msg
    return None


def format_hit(rel, n, text, category, msg):
    shown = text.strip()
    if category == "security" and re.search(r"secret|credential|password inside|private key", msg):
        shown = mask(shown)
    shown = shown if len(shown) <= SHOW_MAX else shown[:SHOW_MAX - 1] + "…"
    label = "" if category == "leftover" else f"{category}: "
    return f"  ⚠ {rel}:L{n} {label}{msg}: `{shown}`"


# --------------------------------------------------------------------------- #
# Audit of existing code
# --------------------------------------------------------------------------- #
def audit(root, paths, only=None, tests=False):
    """[(category, rel, line, text, message)] over the project's code files under `paths`."""
    _, _, _, infos, _ = map_workspace.scan(root, map_workspace.UNLIMITED_DEPTH)
    wanted = [p.strip("/").replace("\\", "/") for p in paths if p not in (".", "./", "")]
    hits = []
    for rel in sorted(infos):
        if wanted and not any(rel == w or rel.startswith(w + "/") for w in wanted):
            continue
        is_test = map_workspace.is_test_path(rel)
        if is_test and not tests:
            continue
        text = map_workspace.read_text(root / rel)
        if text is None:
            continue
        lines = text.splitlines()
        for n, line in enumerate(lines, 1):
            found = check_line(rel, n, line, lines, is_test)
            if found and (only is None or found[0] == only):
                hits.append((found[0], rel, n, line, found[1]))
    hits.sort(key=lambda h: (ORDER.index(h[0]), h[1], h[2]))
    return hits


def main(argv=None):
    parser = argparse.ArgumentParser(description="Audit code for security holes, AI slop and leftovers.")
    parser.add_argument("paths", nargs="*", default=["."], help="Files or folders, relative to --path")
    parser.add_argument("--path", default=".", help="Project root (default: .)")
    parser.add_argument("--only", choices=ORDER, help="One category")
    parser.add_argument("--tests", action="store_true", help="Include test files")
    parser.add_argument("--max", type=int, default=40, help="Lines to show (default 40)")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except (ValueError, OSError):
            pass
    root = Path(args.path).resolve()
    if not root.is_dir():
        print(f"error: '{args.path}' is not a directory")
        return 2
    hits = audit(root, args.paths, args.only, args.tests)
    counts = {c: sum(h[0] == c for h in hits) for c in ORDER}
    print("Audit: " + ", ".join(f"{counts[c]} {c}" for c in ORDER if args.only in (None, c)))
    for category, rel, n, line, msg in hits[:args.max]:
        print(format_hit(rel, n, line, category, msg))
    if len(hits) > args.max:
        print(f"  … +{len(hits) - args.max} more (--max, --only)")
    if hits:
        print("Each line is a lead, not a verdict: read it, fix the real ones, say which stay and why.")
    return 1 if counts["security"] else 0


if __name__ == "__main__":
    sys.exit(main())

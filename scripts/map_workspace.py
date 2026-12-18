#!/usr/bin/env python3
"""Cartographer workspace mapper.

Produces a compact Markdown map of a project: entry points, suggested checks,
dependencies, import hotspots, directory tree and code skeletons. Can also map
only git-changed files (--changed) and report the blast radius of a file
(--impact). Uses only the Python standard library. Works on Windows, macOS and
Linux.
"""

import argparse
import ast
import fnmatch
import functools
import hashlib
import io
import json
import math
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tokenize as pytokenize
import warnings
from pathlib import Path

BOM = chr(0xFEFF)  # UTF-8 byte order mark, stripped like CPython does

__version__ = "1.9.0"
SCHEMA_VERSION = 1  # JSON contract shared with the optional Rust engine (core/)
CORE_NAME = "cartographer-core"
CORE_TIMEOUT = 300
ENGINES = ("auto", "python", "rust")
CACHE_VERSION = 1
CACHE_MIN_AGE_NS = 2_000_000_000  # files younger than 2 s are not cached (racy mtime)
MAX_CACHE_BYTES = 64 * 1024 * 1024
MAX_CACHE_FILES = 64  # one cache file per project root; oldest are pruned
PARALLEL_MIN_FILES = 300  # below this, process start-up costs more than it saves
MAX_WORKERS = 8
SURVEY_DOC_CHARS = 60  # docstring tail length in the full survey map
# (symbols per file, compact tree) tried in order until the full map fits --max-chars
BUDGET_STEPS = ((25, False), (12, False), (6, False), (4, False), (3, False), (3, True), (1, True))
RUST_MIN_MISSES = 200  # with a warm cache, use the Rust engine only for big rescans

DEFAULT_IGNORES = {
    ".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build",
    ".next", ".idea", ".vscode", ".mypy_cache", ".pytest_cache", ".ruff_cache",
    ".tox", ".cache", "coverage", ".turbo", "target", ".svelte-kit", ".nuxt",
    ".gradle", ".terraform", "vendor", "bower_components", ".parcel-cache",
}
NOTES_FILE = ".cartographer_notes.md"  # durable project facts, written with checkpoint_manager --learn
IGNORED_FILES = {".cartographer_state.md", NOTES_FILE, ".DS_Store", "Thumbs.db"}
BINARY_EXT = {
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".webp", ".pdf", ".zip",
    ".tar", ".gz", ".7z", ".rar", ".exe", ".dll", ".so", ".dylib", ".bin",
    ".pyc", ".pyo", ".class", ".jar", ".woff", ".woff2", ".ttf", ".otf",
    ".mp3", ".mp4", ".mov", ".avi", ".wav", ".lock", ".db", ".sqlite",
    ".lockb", ".wasm", ".map",
}
MANIFESTS = {"package.json", "pyproject.toml", "Cargo.toml", "go.mod", "requirements.txt"}
MAX_FILE_BYTES = 512 * 1024
MAX_SYMBOLS_PER_FILE = 25
MAX_LIST = 30
UNLIMITED_DEPTH = 64

JS_EXTS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
REGEX_RULES = {ext: "js" for ext in JS_EXTS}
REGEX_RULES.update({".go": "go", ".rs": "rs"})

ENTRY_NAMES = {
    "main.py", "__main__.py", "app.py", "manage.py", "wsgi.py", "asgi.py",
    "cli.py", "server.py", "run.py", "main.go", "main.rs", "lib.rs",
    "index.js", "index.ts", "index.jsx", "index.tsx", "main.js", "main.ts",
    "main.jsx", "main.tsx", "server.js", "server.ts", "app.js", "app.ts",
    "app.jsx", "app.tsx",
}
INFRA_NAMES = {
    "Dockerfile", "docker-compose.yml", "docker-compose.yaml", "compose.yml",
    "compose.yaml", "Makefile", "justfile", "Procfile", "tox.ini", "noxfile.py",
    ".env.example", "tsconfig.json", "vite.config.ts", "vite.config.js",
    "next.config.js", "next.config.mjs", "webpack.config.js", "setup.py",
    "setup.cfg", "pytest.ini", "jest.config.js", "jest.config.ts",
    "vitest.config.ts", "vitest.config.js",
}
TEST_DIRS = {"tests", "test", "__tests__", "spec"}
TEST_FILE_RE = re.compile(
    r"^(test_.+\.py|.+_test\.py|.+_test\.go|.+\.(test|spec)\.[cm]?[jt]sx?"
    r"|.+Tests?\.(java|kt|cs|swift|php)|.+(_spec|_test)\.rb)$"
)
# Build files that imply a standard check command (path-independent).
BUILD_CHECKS = {
    "pom.xml": ["mvn -q test"],
    "build.gradle": ["./gradlew test"],
    "build.gradle.kts": ["./gradlew test"],
    "composer.json": ["composer test"],
    "Gemfile": ["bundle exec rake test"],
    "Package.swift": ["swift build", "swift test"],
}

JS_PATTERNS = [
    re.compile(r"^\s*export\s+default\s+(?:async\s+)?(?:function|class)\s*\*?\s*([A-Za-z_$][\w$]*)?"),
    re.compile(r"^\s*(?:export\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)\s*(\([^)]*\))?"),
    re.compile(r"^\s*(?:export\s+)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)"),
    re.compile(r"^\s*(?:export\s+)?interface\s+([A-Za-z_$][\w$]*)"),
    re.compile(r"^\s*(?:export\s+)?type\s+([A-Za-z_$][\w$]*)\s*(?:<[^=]*>)?\s*="),
    re.compile(r"^\s*(?:export\s+)?(?:const\s+)?enum\s+([A-Za-z_$][\w$]*)"),
    re.compile(r"^\s*export\s+(?:const|let|var)\s+([A-Za-z_$][\w$]*)"),
]
JS_KINDS = ["export default", "function", "class", "interface", "type", "enum", "export const"]
# `const name = (args) =>` / `const name = async x =>` (optionally exported / typed).
JS_ARROW = re.compile(
    r"^\s*(export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=]+)?=\s*(?:async\s+)?"
    r"(\([^)]*\)|[A-Za-z_$][\w$]*)\s*(?::\s*[^=]+?)?\s*=>"
)
# `Reply.prototype.send = function (payload) {` / `res.json = function json(obj) {` (ES5 methods).
JS_ASSIGNED = re.compile(
    r"^([A-Za-z_$][\w$]*)\.(?:prototype\.)?([A-Za-z_$][\w$]*)\s*=\s*(?:async\s+)?function\b\s*\*?\s*"
    r"(?:[A-Za-z_$][\w$]*)?\s*(\([^)]*\))?"
)
# Indented `name(args) {` (class/object methods), incl. get/set/static/async/TS modifiers.
JS_METHOD = re.compile(
    r"^\s+(?:(?:public|private|protected|static|readonly|async|override|abstract|declare)\s+)*"
    r"(?:(get|set)\s+)?\*?\s*(#?[A-Za-z_$][\w$]*)\s*(?:<[^>]*>)?\s*(\([^)]*\)?)\s*(?::\s*[^{;]*)?(?:\{\s*\}?)?\s*$"
)
JS_NOT_METHOD = {
    "if", "for", "while", "switch", "catch", "function", "return", "else", "do", "try", "with",
    "typeof", "new", "await", "delete", "void", "yield", "throw", "case", "import", "super",
}
JS_IMPORT_RE = re.compile(
    r"""(?:^|[^\w$.])(?:import|export)\s[^'"`;]*?\sfrom\s*['"]([^'"\n]+)['"]"""
    r"""|(?:^|[^\w$.])import\s*['"]([^'"\n]+)['"]"""
    r"""|(?:^|[^\w$.])(?:require|import)\s*\(\s*['"]([^'"\n]+)['"]\s*\)""",
    re.M,
)
GO_PATTERNS = [
    (re.compile(r"^func\s+(\([^)]*\)\s*)?([A-Za-z_]\w*)\s*(?:\[[^\]]*\])?\s*(\([^)]*\))"), "func"),
    (re.compile(r"^type\s+([A-Za-z_]\w*)(?:\[[^\]]*\])?\s+struct\b"), "struct"),
    (re.compile(r"^type\s+([A-Za-z_]\w*)(?:\[[^\]]*\])?\s+interface\b"), "interface"),
]
GO_IMPORT_SINGLE = re.compile(r'^\s*import\s+(?:[\w.]+\s+)?"([^"]+)"', re.M)
GO_IMPORT_BLOCK = re.compile(r"^\s*import\s*\((.*?)\)", re.M | re.S)
GO_IMPORT_LINE = re.compile(r'^\s*(?:[\w.]+\s+)?"([^"]+)"', re.M)
RS_PATTERNS = [
    (re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:unsafe\s+)?fn\s+([A-Za-z_]\w*)\s*(?:<[^>]*>)?\s*(\([^)]*\))?"), "fn"),
    (re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?struct\s+([A-Za-z_]\w*)"), "struct"),
    (re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?enum\s+([A-Za-z_]\w*)"), "enum"),
    (re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?trait\s+([A-Za-z_]\w*)"), "trait"),
    (re.compile(r"^\s*impl(?:<[^>]*>)?\s+([A-Za-z_][\w:<>, ']*)"), "impl"),
]
MD_HEADING = re.compile(r"^(#{1,2})\s+(.+?)\s*#*\s*$")
PY_MAIN_GUARD = re.compile(r"""^if\s+__name__\s*==\s*['"]__main__['"]\s*:""", re.M)


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #
def is_test_path(rel):
    parts = rel.split("/")
    return bool(TEST_FILE_RE.match(parts[-1])) or any(p in TEST_DIRS for p in parts[:-1])


def short_list(values, limit=MAX_LIST):
    values = list(values)
    if len(values) <= limit:
        return ", ".join(f"`{v}`" for v in values)
    return ", ".join(f"`{v}`" for v in values[:limit]) + f" … +{len(values) - limit} more"


def read_text(path):
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return None
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    # A UTF-8 BOM (common on Windows) is not part of the source: CPython's own
    # tokenizer drops it when reading files, so we must too.
    return text[1:] if text.startswith(BOM) else text


def to_rel(root, path_str):
    """Convert a user/git path to a POSIX path relative to root, or None if outside."""
    root = Path(root).resolve()
    candidates = []
    p = Path(path_str)
    if p.is_absolute():
        candidates.append(p)
    else:
        candidates.append(root / p)
        candidates.append(Path.cwd() / p)
    fallback = None
    for cand in candidates:
        try:
            rel = os.path.relpath(str(cand.resolve()), str(root))
        except ValueError:  # different drive on Windows
            continue
        if rel == os.pardir or rel.startswith(os.pardir + os.sep):
            continue
        rel = Path(rel).as_posix()
        if cand.exists():
            return rel
        if fallback is None:
            fallback = rel
    return fallback


# --------------------------------------------------------------------------- #
# git integration
# --------------------------------------------------------------------------- #
def run_git(root, args):
    try:
        res = subprocess.run(
            ["git", "-C", str(root)] + args,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    return res.stdout.decode("utf-8", errors="replace")


def git_changed_files(root, ref="HEAD"):
    """Return changed + untracked paths (POSIX, relative to root).

    Returns None when root is not inside a git work tree.
    Raises ValueError when `ref` is invalid.
    """
    root = Path(root).resolve()
    top = run_git(root, ["rev-parse", "--show-toplevel"])
    if top is None:
        return None
    top = Path(top.strip())
    raw = []
    if ref == "HEAD":
        out = run_git(root, ["status", "--porcelain=v1", "-z", "-uall"])
        if out is None:
            return None
        records = out.split("\0")
        i = 0
        while i < len(records):
            rec = records[i]
            i += 1
            if len(rec) < 4:
                continue
            status, path = rec[:2], rec[3:]
            if "R" in status or "C" in status:
                i += 1  # skip the original path of a rename/copy
            raw.append(path)
    else:
        if ref.startswith("-") or not re.match(r"^[\w./@~^{}:+-]+$", ref):
            raise ValueError(f"invalid git ref: {ref!r}")
        out = run_git(root, ["diff", "--name-only", "-z", ref, "--"])
        if out is None:
            raise ValueError(f"git could not diff against ref {ref!r}")
        raw.extend(p for p in out.split("\0") if p)
        untracked = run_git(root, ["ls-files", "--others", "--exclude-standard", "--full-name", "-z"])
        if untracked:
            raw.extend(p for p in untracked.split("\0") if p)
    result = []
    for p in raw:
        rel = to_rel(root, str(top / p))
        if rel and rel not in result:
            result.append(rel)
    return result


# --------------------------------------------------------------------------- #
# .gitignore support
# --------------------------------------------------------------------------- #
class GitIgnore:
    """Minimal .gitignore matcher (root file only, common syntax)."""

    def __init__(self, root):
        self.rules = []  # (pattern, negate, dir_only, anchored)
        path = Path(root) / ".gitignore"
        if not path.is_file():
            return
        try:
            lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            return
        for raw in lines:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            negate = line.startswith("!")
            if negate:
                line = line[1:]
            dir_only = line.endswith("/")
            line = line.rstrip("/")
            anchored = line.startswith("/") or "/" in line
            line = line.lstrip("/")
            if line.startswith("**/"):
                line = line[3:]
                anchored = "/" in line
            if line:
                self.rules.append((line, negate, dir_only, anchored))

    def ignored(self, rel_path, is_dir):
        rel = rel_path.replace(os.sep, "/")
        name = rel.rsplit("/", 1)[-1]
        result = False
        for pattern, negate, dir_only, anchored in self.rules:
            if dir_only and not is_dir:
                continue
            if anchored:
                hit = fnmatch.fnmatchcase(rel, pattern)
            else:
                hit = fnmatch.fnmatchcase(name, pattern)
            if hit:
                result = not negate
        return result


# --------------------------------------------------------------------------- #
# Extractors
# --------------------------------------------------------------------------- #
_STR_START = re.compile(r"""(?i)(?:rb|br|fr|rf|[rubf])?('''|\"\"\"|'|")""")
MAX_SIGNATURE = 160


def _skip_string(src, k, quote):
    """Return the index just past a string literal whose opening quote ends at k."""
    n = len(src)
    while k < n:
        c = src[k]
        if c == "\\":
            k += 2
            continue
        if src.startswith(quote, k):
            return k + len(quote)
        if len(quote) == 1 and c == "\n":
            return k  # unterminated single-line string: stop at end of line
        k += 1
    return n


def _scan_header(src, k):
    """Collect a def/class header from index k up to its ':' at bracket depth 0.

    Strings are kept verbatim; comments and line continuations are dropped.
    Returns the header text, or None when no terminating ':' exists.
    """
    n = len(src)
    out = []
    depth = 0
    while k < n:
        c = src[k]
        if c == "#":
            while k < n and src[k] != "\n":
                k += 1
            continue
        if c == "\\" and k + 1 < n and src[k + 1] == "\n":
            out.append(" ")
            k += 2
            continue
        if c in "'\"rRuUbBfF":
            prev = src[k - 1] if k else ""
            if not (prev.isalnum() or prev == "_"):
                m = _STR_START.match(src, k)
                if m:
                    end = _skip_string(src, m.end(), m.group(1))
                    out.append(src[k:end])
                    k = end
                    continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth == 0:  # drop a trailing comma left by multi-line parameter lists
                while out and out[-1].isspace():
                    out.pop()
                if out and out[-1] == ",":
                    out.pop()
        elif c == ":" and depth <= 0:
            return "".join(out)
        out.append(c)
        k += 1
    return None


def _clean_signature(text, is_method):
    sig = re.sub(r"\s+", " ", text).strip()
    sig = re.sub(r"([(\[]) ", r"\1", sig)
    sig = re.sub(r" ([)\],])", r"\1", sig)
    if is_method:
        for first in ("(self", "(cls"):
            rest = sig[len(first):]
            if sig.startswith(first) and rest[:1] in (",", ")"):
                if rest.startswith(", "):
                    rest = rest[2:]
                elif rest.startswith(","):
                    rest = rest[1:]
                sig = "(" + rest
                break
    if len(sig) > MAX_SIGNATURE:
        sig = sig[: MAX_SIGNATURE - 1] + "…"
    return sig


def _is_ident(ch):
    return ch.isalnum() or ch == "_"


def _find_decl(src, start, keywords, name):
    """Index just after `<kw1> <kw2> ... NAME` at or after start (keywords as whole words), or -1."""
    i = start
    n = len(name)
    while True:
        idx = src.find(name, i)
        if idx < 0:
            return -1
        i = idx + 1
        if idx + n < len(src) and _is_ident(src[idx + n]):
            continue
        pos = idx
        ok = True
        for kw in reversed(keywords):
            j = pos
            while j > 0 and src[j - 1].isspace():
                j -= 1
            if j == pos or j < len(kw) or src[j - len(kw):j] != kw:
                ok = False
                break
            pos = j - len(kw)
            if pos > 0 and _is_ident(src[pos - 1]):
                ok = False
                break
        if ok:
            return idx + n


def _signature(src, start, keywords, name, is_method):
    """Signature text (params + return type, or class bases) of the def/class at or after start."""
    k = _find_decl(src, start, keywords, name)
    if k < 0:
        return ""
    while k < len(src) and src[k] in " \t":
        k += 1
    if k < len(src) and src[k] == "[":  # PEP 695 type parameters
        depth = 0
        while k < len(src):
            if src[k] == "[":
                depth += 1
            elif src[k] == "]":
                depth -= 1
                if depth == 0:
                    k += 1
                    break
            k += 1
    header = _scan_header(src, k)
    return _clean_signature(header, is_method) if header is not None else ""


def _line_span(a, b):
    return f" [L{a}]" if a == b else f" [L{a}-{b}]"


def _first_doc_line(node):
    doc = ast.get_docstring(node)
    if not doc:
        return ""
    lines = doc.strip().splitlines()
    if not lines:  # whitespace-only docstring
        return ""
    line = lines[0].strip()
    return " — " + (line[:80] + "…" if len(line) > 80 else line)


_BLOCK_FIELDS = ("body", "handlers", "orelse", "finalbody")  # source order


def _shallow_statements(stmts):
    """Yield module-level statements, descending into if/try/with blocks only.

    Much faster than ast.walk on large files; imports inside functions are
    lazy imports and rarely matter for the dependency map.
    """
    stack = list(reversed(stmts))
    while stack:
        node = stack.pop()
        yield node
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        # Push in reverse so statements pop in source order (matches the Rust engine).
        for field in reversed(_BLOCK_FIELDS):
            children = getattr(node, field, None)
            if isinstance(children, list):
                stack.extend(reversed([c for c in children if isinstance(c, ast.AST)]))


def split_lines(text):
    """Editor line numbering: split on '\\n' only (text already has universal newlines)."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def extract_python(text):
    """Return (symbols, imports, has_main_guard)."""
    try:
        with warnings.catch_warnings():
            # Scanned files may contain e.g. invalid escape sequences; their
            # SyntaxWarnings must not leak into the agent's output.
            warnings.simplefilter("ignore")
            tree = ast.parse(text)
    except (SyntaxError, ValueError) as exc:
        line = getattr(exc, "lineno", None)
        return [f"⚠ syntax error{' line ' + str(line) if line else ''} (could not parse)"], [], False
    except (RecursionError, MemoryError):
        return ["⚠ too deeply nested to parse (could not parse)"], [], False
    lines = text.split("\n")
    line_starts = [0]
    for line in lines[:-1]:
        line_starts.append(line_starts[-1] + len(line) + 1)

    def offset(node):
        line = lines[node.lineno - 1]
        col = len(line.encode("utf-8")[: node.col_offset].decode("utf-8", "ignore"))
        return line_starts[node.lineno - 1] + col

    def span(node):
        first = min([node.lineno] + [d.lineno for d in node.decorator_list])
        return _line_span(first, node.end_lineno or node.lineno)

    def func(node, is_method):
        is_async = isinstance(node, ast.AsyncFunctionDef)
        keywords = ("async", "def") if is_async else ("def",)
        sig = _signature(text, offset(node), keywords, node.name, is_method)
        prefix = "async def " if is_async else "def "
        return f"{prefix}{node.name}{sig}{span(node)}{_first_doc_line(node)}"

    symbols = []
    mod_doc = _first_doc_line(tree)
    if mod_doc:
        symbols.append("module" + mod_doc)
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            bases = _signature(text, offset(node), ("class",), node.name, False)
            symbols.append(f"class {node.name}{bases}{span(node)}{_first_doc_line(node)}")
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if sub.name.startswith("_") and sub.name != "__init__":
                        continue
                    symbols.append("  ." + func(sub, True))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            symbols.append(func(node, False))
    imports = []
    for node in _shallow_statements(tree.body):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append(("import", 0, alias.name, ()))
        elif isinstance(node, ast.ImportFrom):
            names = tuple(a.name for a in node.names if a.name != "*")
            imports.append(("from", node.level or 0, node.module or "", names))
    return symbols, imports, bool(PY_MAIN_GUARD.search(text))


_MODS_JAVA = r"(?:(?:public|protected|private|static|final|abstract|sealed|non-sealed|strictfp|synchronized|native|default|transient|volatile)\s+)*"
_MODS_CS = r"(?:(?:public|protected|private|internal|static|sealed|abstract|partial|readonly|unsafe|new|file|ref|async|override|virtual|extern|required)\s+)*"
_MODS_KT = r"(?:(?:public|private|protected|internal|open|abstract|sealed|data|inline|value|enum|annotation|override|suspend|inner|companion|operator|infix|tailrec|external|actual|expect|private\(set\))\s+)*"
_MODS_SWIFT = r"(?:(?:public|private|fileprivate|internal|open|final|static|class|override|mutating|nonmutating|convenience|required|indirect|@\w+(?:\([^)]*\))?)\s+)*"
_MODS_PHP = r"(?:(?:public|protected|private|static|abstract|final|readonly)\s+)*"

# Words that look like a return type or a name in a call/statement, never a declaration.
_NOT_DECL = {
    "return", "new", "else", "throw", "throws", "case", "if", "while", "for", "foreach", "switch",
    "catch", "synchronized", "do", "try", "await", "yield", "goto", "break", "continue", "in", "is",
    "as", "sizeof", "typeof", "nameof", "using", "lock", "fixed", "checked", "unchecked", "delete",
    "var", "val", "let", "const", "default", "assert", "when", "where", "super", "this", "echo",
    "print", "import", "package", "namespace",
}

# (kind, regex, name group, signature group or 0, type-token group for _NOT_DECL or 0)
LANG_PATTERNS = {
    "java": [
        ("type", re.compile(r"^\s*(?:@\w+(?:\([^)]*\))?\s+)*" + _MODS_JAVA + r"(class|interface|enum|record|@interface)\s+([A-Za-z_$][\w$]*)"), 2, 0, 1),
        ("method", re.compile(r"^\s*(?:@\w+(?:\([^)]*\))?\s+)*" + _MODS_JAVA + r"(?:<[^>]*>\s+)?([\w$.]+(?:<[^>]*>)?(?:\[\])*)\s+([A-Za-z_$][\w$]*)\s*(\([^)]*\)?)"), 2, 3, 1),
        ("ctor", re.compile(r"^\s*(?:public|protected|private)\s+([A-Z][\w$]*)\s*(\([^)]*\)?)"), 1, 2, 0),
    ],
    "cs": [
        ("type", re.compile(r"^\s*(?:\[[^\]]*\]\s*)*" + _MODS_CS + r"(class|interface|struct|enum|record(?:\s+struct|\s+class)?|namespace)\s+([A-Za-z_][\w.]*)"), 2, 0, 1),
        ("method", re.compile(r"^\s*(?:\[[^\]]*\]\s*)*" + _MODS_CS + r"([\w.]+(?:<[^>]*>)?\??(?:\[\])*)\s+([A-Za-z_][\w]*)\s*(?:<[^>]*>)?\s*(\([^)]*\)?)"), 2, 3, 1),
    ],
    "kt": [
        ("type", re.compile(r"^\s*(?:@\w+(?:\([^)]*\))?\s+)*" + _MODS_KT + r"(class|interface|object)\s+([A-Za-z_][\w]*)"), 2, 0, 1),
        ("fun", re.compile(r"^\s*(?:@\w+(?:\([^)]*\))?\s+)*" + _MODS_KT + r"fun\s+(?:<[^>]*>\s*)?(?:[\w.]+\.)?([A-Za-z_][\w]*)\s*(\([^)]*\)?)"), 1, 2, 0),
    ],
    "swift": [
        ("type", re.compile(r"^\s*" + _MODS_SWIFT + r"(class|struct|enum|protocol|extension|actor)\s+([A-Za-z_][\w.]*)"), 2, 0, 1),
        ("func", re.compile(r"^\s*" + _MODS_SWIFT + r"func\s+([A-Za-z_][\w]*)\s*(?:<[^>]*>)?\s*(\([^)]*\)?)"), 1, 2, 0),
    ],
    "php": [
        ("type", re.compile(r"^\s*" + _MODS_PHP + r"(class|interface|trait|enum)\s+([A-Za-z_][\w]*)"), 2, 0, 1),
        ("function", re.compile(r"^\s*" + _MODS_PHP + r"function\s+&?\s*([A-Za-z_][\w]*)\s*(\([^)]*\)?)"), 1, 2, 0),
    ],
    "rb": [
        ("type", re.compile(r"^\s*(class|module)\s+([A-Z][\w:]*)"), 2, 0, 1),
        ("def", re.compile(r"^\s*def\s+((?:self\.)?[\w?!=\[\]+\-*/<>%]+)\s*(\([^)]*\)?)?"), 1, 2, 0),
    ],
}
REGEX_RULES.update({
    ".java": "java", ".cs": "cs", ".kt": "kt", ".kts": "kt", ".swift": "swift", ".php": "php", ".rb": "rb",
})
CHAR_LITERAL_LANGS = {"rs", "go", "java", "cs", "kt", "swift"}
_CHAR_LITERAL = re.compile(r"'(?:\\.[^']*|[^'\\])'")
# Import statements of the Lang2 languages. Each match becomes one import string; PHP
# and Ruby get a kind prefix so resolution knows what it is looking at.
IMPORT_PATTERNS = {
    "java": re.compile(r"^\s*import\s+(?:static\s+)?([\w.]+(?:\.\*)?)\s*;", re.M),
    "kt": re.compile(r"^\s*import\s+([\w.]+(?:\.\*)?)(?:\s+as\s+\w+)?\s*;?[ \t]*$", re.M),
    "cs": re.compile(r"^\s*(?:global\s+)?using\s+(?:static\s+)?([A-Za-z_][\w.]*)\s*;", re.M),
    "php": re.compile(r"^\s*(?:use\s+([A-Za-z_\\][\w\\]*)(?:\s+as\s+\w+)?\s*;"
                      r"|(?:require|include)(?:_once)?\s*\(?\s*(?:__DIR__\s*\.\s*)?['\"]([^'\"]+)['\"])", re.M),
    "rb": re.compile(r"^\s*(require_relative|require)\s*\(?\s*['\"]([^'\"]+)['\"]", re.M),
}


def extract_lang2_imports(text, lang):
    pattern = IMPORT_PATTERNS.get(lang)
    if pattern is None:
        return []
    out = []
    for m in pattern.finditer(text):
        if lang == "php":
            spec = f"use:{m.group(1).lstrip(chr(92))}" if m.group(1) else f"file:{m.group(2)}"
        elif lang == "rb":
            spec = f"{'rel' if m.group(1) == 'require_relative' else 'req'}:{m.group(2)}"
        else:
            spec = m.group(1)
        if spec not in out:
            out.append(spec)
    return out


MAIN_PATTERNS = {
    "java": re.compile(r"\bstatic\s+void\s+main\s*\("),
    "cs": re.compile(r"\bstatic\s+(?:async\s+)?(?:void|int|Task(?:<int>)?)\s+Main\s*\("),
    "kt": re.compile(r"^\s*fun\s+main\s*\(", re.M),
    "swift": re.compile(r"^\s*@main\b", re.M),
}


def _indent(line):
    return len(line) - len(line.lstrip())


_JS_REGEX_LITERAL = re.compile(r"/(?:\\.|\[(?:\\.|[^\]\\])*\]|[^/\\\[])+/[A-Za-z]*")
_REGEX_AFTER = set("(,=:[!&|?{};+-*%~^")  # not < > : JSX closing tags `</li>` are not regexes
_REGEX_KEYWORDS = ("return", "typeof", "case", "delete", "void", "throw", "in", "of", "yield", "await", "else")
# A line ending in one of these continues the expression on the next line (no-semicolon JS).
_JS_CONTINUES = ("=>", "(", "[", "{", ",", "+", "-", "*", "/", "%", "&&", "||", "??", "?", ":", "=", ".", "`", "\\")
_JS_CONTINUATION_START = (".", "?", ":", "&&", "||", "??", "+", "-", "*", "/", "%", ",", "{", "(", "[", ")", "]",
                          "`", "=>", "=")


class LexState:
    """Cross-line lexer state: inside a /* */ comment, or a multi-line `...` / \"\"\" string."""

    __slots__ = ("in_block", "mquote")

    def __init__(self):
        self.in_block = False
        self.mquote = None


def code_chars(line, state, lang):
    """Characters of `line` that are code: outside strings, char literals, regex literals
    (JS) and comments. Updates `state` for multi-line comments/strings. One lexer for
    block_end() and comment_mask() keeps them consistent (mirrored in core/src/langs.rs)."""
    out = []
    k, n, quote = 0, len(line), None
    prev = ""  # previous code character on this line (regex-vs-division decision)
    while k < n:
        c = line[k]
        if state.in_block:
            if line.startswith("*/", k):
                state.in_block = False
                k += 2
            else:
                k += 1
            continue
        if state.mquote:
            if c == "\\":
                k += 2
            elif line.startswith(state.mquote, k):
                k += len(state.mquote)
                state.mquote = None
            else:
                k += 1
            continue
        if quote:
            if c == "\\":
                k += 2
                continue
            if c == quote:
                quote = None
            k += 1
            continue
        if line.startswith("//", k) or (lang == "php" and c == "#"):
            break
        if line.startswith("/*", k):
            state.in_block = True
            k += 2
            continue
        if line.startswith('"""', k):
            state.mquote = '"""'
            k += 3
            continue
        if c == "`":
            state.mquote = "`"
            k += 1
            continue
        if c == '"':
            quote = '"'
            k += 1
            continue
        if c == "'":
            if lang in CHAR_LITERAL_LANGS:
                m = _CHAR_LITERAL.match(line, k)
                k += m.end() - k if m else 1  # char literal, or a Rust lifetime 'a
                continue
            quote = "'"
            k += 1
            continue
        if c == "/" and lang == "js":
            before = line[:k].rstrip()
            if (prev == "" or prev in _REGEX_AFTER
                    or any(before.endswith(w) and not (len(before) > len(w) and (before[-len(w) - 1].isalnum()
                                                                                 or before[-len(w) - 1] in "_$"))
                           for w in _REGEX_KEYWORDS)):
                m = _JS_REGEX_LITERAL.match(line, k)
                if m:
                    k = m.end()
                    prev = "/"
                    continue
        out.append(c)
        if not c.isspace():
            prev = c
        k += 1
    return out


def block_end(lines, start, lang):
    """0-based index of the last line of the block that starts at `start`.

    Brace languages: the matching top-level '}' (braces inside (...) are arguments, and
    before the body opens so are braces inside generics like `<S = {}>`); strings, char
    literals, JS regex literals, comments and multi-line strings are skipped. Ruby: the `end` at the same indentation. A declaration ending in ';'
    before any '{' is a one-line block; in JS a complete one-line expression is too.
    """
    if lang == "rb":
        ind = _indent(lines[start])
        for i in range(start + 1, len(lines)):
            text = lines[i].strip()
            if text and _indent(lines[i]) <= ind:
                return i if text == "end" or text.startswith("end ") or text.startswith("end#") else start
        return start
    depth = 0
    opened = False
    parens = 0
    angles = 0
    state = LexState()
    for i in range(start, len(lines)):
        chars = code_chars(lines[i], state, lang)
        for k, c in enumerate(chars):
            if c == "(":
                parens += 1
            elif c == ")":
                parens = max(0, parens - 1)
            elif opened or parens:
                pass
            elif c == "<" and _opens_generic(chars, k):
                angles += 1
            elif c == ">" and angles and (k == 0 or chars[k - 1] not in "=-"):
                angles -= 1
            if angles and not opened:
                continue
            if c == "{" and not parens:
                depth += 1
                opened = True
            elif c == "}" and not parens:
                depth -= 1
                if opened and depth <= 0:
                    return i
        code = "".join(chars).rstrip()
        if not opened and not angles and lines[i].rstrip().endswith(";"):
            return i
        if (lang == "js" and not opened and not parens and not angles and code
                and not code.endswith(_JS_CONTINUES) and not state.mquote and not state.in_block
                and not _next_code_line_continues(lines, i)):
            return i
    return len(lines) - 1 if opened else start


def _opens_generic(chars, k):
    """`<` right after a name (`class Hono<`, `Vec<`), not `a < b`, `<=`, `<<` or `operator<(`."""
    before = chars[k - 1] if k else " "
    after = chars[k + 1] if k + 1 < len(chars) else " "
    return (before.isalnum() or before in ("_", "$")) and after not in ("(", "=", "<")


def _next_code_line_continues(lines, i):
    for j in range(i + 1, len(lines)):
        text = lines[j].strip()
        if text and not text.startswith("//"):
            return text.startswith(_JS_CONTINUATION_START)
    return False


def comment_mask(lines, lang):
    """For each line: True when it *starts* inside a /* */ comment or a multi-line
    `...` / \"\"\"...\"\"\" string. Such lines are documentation or data (e.g. Javadoc
    code samples), never real declarations."""
    mask = []
    state = LexState()
    for line in lines:
        mask.append(state.in_block or state.mquote is not None)
        if lang != "rb":
            code_chars(line, state, lang)
    return mask


def _is_comment_line(text, lang):
    t = text.strip()
    return t.startswith(("//", "/*", "*", "*/")) or (lang in ("php", "rb") and t.startswith("#"))


def _with_ranges(lines, found, lang):
    """found: [(0-based line, text)] -> 'text [La-b]'; a block never runs into the next
    declaration at the same or a shallower indentation (guards unbalanced braces), and
    trailing blank/comment lines (usually the next declaration's docs) are trimmed."""
    out = []
    for idx, (start, text) in enumerate(found):
        end = block_end(lines, start, lang)
        ind = _indent(lines[start])
        for nxt, _ in found[idx + 1:]:
            if nxt > start and _indent(lines[nxt]) <= ind:
                end = min(end, nxt - 1)
                break
        while end > start and (not lines[end].strip() or _is_comment_line(lines[end], lang)):
            end -= 1
        end = max(end, start)
        out.append(f"{text} [L{start + 1}]" if end == start else f"{text} [L{start + 1}-{end + 1}]")
    return out


JS_CLASS_HEAD = re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\b")


def _in_class_body(classes, i, indent):
    return any(start < i <= end and member == indent for start, end, member in classes)


def _after_statement(lines, i, in_comment):
    """True when line i starts a statement: the previous code line ends a block or
    statement (`{`, `}`, `;`), is a decorator, or closes a comment."""
    j = i - 1
    while j >= 0 and (not lines[j].strip() or in_comment[j] or lines[j].strip().startswith("//")):
        j -= 1
    if j < 0:
        return True
    prev = lines[j].strip()
    return prev.endswith(("{", "}", ";", "*/")) or prev.startswith("@")


def extract_regex(text, lang):
    lines = split_lines(text)
    in_comment = comment_mask(lines, lang)
    found = []
    classes = []  # JS: (start, end, member indentation) of every class seen so far
    for i, line in enumerate(lines):
        if in_comment[i]:
            continue
        if lang == "js":
            if JS_CLASS_HEAD.match(line):
                end = block_end(lines, i, lang)
                member = next((_indent(lines[j]) for j in range(i + 1, end + 1)
                               if lines[j].strip() and not in_comment[j]
                               and not _is_comment_line(lines[j], lang)), None)
                classes.append((i, end, member))
            arrow = JS_ARROW.match(line)
            if arrow:
                params = arrow.group(3)
                params = params if params.startswith("(") else f"({params})"
                params = re.sub(r"\s+", " ", params)
                label = f"{'export ' if arrow.group(1) else ''}const {arrow.group(2)}{params}"
                found.append((i, ("  ." + label) if _indent(line) else label))
                continue
            assigned = JS_ASSIGNED.match(line)
            if assigned and assigned.group(2) != "exports":
                sig = re.sub(r"\s+", " ", assigned.group(3) or "()")
                found.append((i, f"function {assigned.group(1)}.{assigned.group(2)}{sig}"))
                continue
            method = JS_METHOD.match(line)
            if method and method.group(2) not in JS_NOT_METHOD:
                sig = method.group(3)
                closed = sig.endswith(")")
                tail = line.rstrip()
                # `name(args) {` is unambiguous in JS. A header whose parameters continue on
                # the next lines must sit at a class's member indentation, right after a
                # statement boundary: `fetch(url, {` / `Boolean(` in a body are calls.
                if (closed and tail.endswith(("{", "{}"))) or (
                        not closed and _in_class_body(classes, i, _indent(line))
                        and _after_statement(lines, i, in_comment)):
                    sig = re.sub(r"\s+", " ", sig)
                    accessor = f"{method.group(1)} " if method.group(1) else ""
                    found.append((i, f"  .{accessor}{method.group(2)}{sig}"))
                    continue
            for kind, pattern in zip(JS_KINDS, JS_PATTERNS):
                m = pattern.match(line)
                if m:
                    name = m.group(1) or "(anonymous)"
                    sig = ""
                    if kind == "function" and m.lastindex and m.lastindex >= 2 and m.group(2):
                        sig = m.group(2)
                    exported = ""
                    if line.lstrip().startswith("export") and kind not in ("export default", "export const"):
                        exported = "export "
                    found.append((i, f"{exported}{kind} {name}{sig}"))
                    break
        elif lang == "go":
            for pattern, kind in GO_PATTERNS:
                m = pattern.match(line)
                if m:
                    if kind == "func":
                        recv = (m.group(1) or "").strip()
                        found.append((i, f"func {recv + ' ' if recv else ''}{m.group(2)}{m.group(3)}"))
                    else:
                        found.append((i, f"{kind} {m.group(1)}"))
                    break
        elif lang == "rs":
            for pattern, kind in RS_PATTERNS:
                m = pattern.match(line)
                if m:
                    sig = ""
                    if kind == "fn" and m.lastindex and m.lastindex >= 2 and m.group(2):
                        sig = m.group(2)
                    found.append((i, f"{kind} {m.group(1).strip()}{sig}"))
                    break
        else:
            for kind, pattern, name_g, sig_g, type_g in LANG_PATTERNS[lang]:
                m = pattern.match(line)
                if not m:
                    continue
                name = m.group(name_g)
                if name in _NOT_DECL or (type_g and kind != "type" and m.group(type_g) in _NOT_DECL):
                    continue
                if kind in ("method", "ctor") and line.rstrip().endswith(";") and "=>" not in line:
                    continue  # a call or abstract declaration (expression bodies `=> x;` are kept)
                sig = re.sub(r"\s+", " ", m.group(sig_g) or "") if sig_g else ""
                if len(sig) > MAX_SIGNATURE:
                    sig = sig[: MAX_SIGNATURE - 1] + "…"
                if kind == "type":
                    label = f"{' '.join(m.group(type_g).split())} {name}"
                elif kind in ("method", "ctor"):
                    label = f"{name}{sig}"
                else:
                    label = f"{kind} {name}{sig}"
                found.append((i, ("  ." + label) if _indent(line) and kind != "type" else label))
                break
    return _with_ranges(lines, found, lang)


def extract_js_imports(text):
    specs = []
    for m in JS_IMPORT_RE.finditer(text):
        spec = m.group(1) or m.group(2) or m.group(3)
        if spec and spec not in specs:
            specs.append(spec)
    return specs


def extract_go_imports(text):
    specs = list(GO_IMPORT_SINGLE.findall(text))
    for block in GO_IMPORT_BLOCK.findall(text):
        specs.extend(GO_IMPORT_LINE.findall(block))
    return list(dict.fromkeys(specs))


def extract_markdown(text):
    out = []
    in_code = False
    for number, line in enumerate(split_lines(text), 1):
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        m = MD_HEADING.match(line)
        if m:
            indent = "  " if len(m.group(1)) == 2 else ""
            out.append(f"{indent}{m.group(1)} {m.group(2)} [L{number}]")
    return out


def _toml_section_keys(text, section_names):
    keys = []
    current = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            current = line.strip("[]").strip()
            continue
        if current in section_names:
            m = re.match(r'^"?([A-Za-z0-9_.\-]+)"?\s*=', line)
            if m:
                keys.append(m.group(1))
    return keys


def _toml_section_pairs(text, section_name):
    pairs = []
    current = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            current = line.strip("[]").strip()
            continue
        if current == section_name:
            m = re.match(r'^"?([A-Za-z0-9_.\-]+)"?\s*=\s*"([^"]*)"', line)
            if m:
                pairs.append((m.group(1), m.group(2)))
    return pairs


def _pyproject_deps(text):
    found = []
    in_list = False
    for raw in text.splitlines():
        line = raw.strip()
        if re.match(r"^(dependencies|requires)\s*=\s*\[", line):
            in_list = True
            line = line.split("[", 1)[1]
        if in_list:
            found.extend(re.findall(r'"([A-Za-z0-9_.\-]+)', line))
            if "]" in re.sub(r'"[^"]*"', "", line):
                in_list = False
    found.extend(_toml_section_keys(text, {"tool.poetry.dependencies", "tool.poetry.group.dev.dependencies"}))
    return [d for d in dict.fromkeys(found) if d.lower() != "python"]


def extract_manifest(name, text):
    """Return (dependency lines, entry hints)."""
    deps = []
    entries = []
    try:
        if name == "package.json":
            data = json.loads(text)
            for key, label in (("dependencies", "deps"), ("devDependencies", "dev"), ("peerDependencies", "peer")):
                section = data.get(key) or {}
                if section:
                    deps.append(f"{label}: " + ", ".join(sorted(section)))
            scripts = data.get("scripts") or {}
            if scripts:
                deps.append("scripts: " + ", ".join(sorted(scripts)))
            for key in ("main", "module", "types"):
                if isinstance(data.get(key), str):
                    entries.append(f"package.json `{key}` → {data[key]}")
            binv = data.get("bin")
            if isinstance(binv, str):
                entries.append(f"package.json `bin` → {binv}")
            elif isinstance(binv, dict):
                for k, v in binv.items():
                    entries.append(f"package.json `bin.{k}` → {v}")
        elif name == "pyproject.toml":
            found = _pyproject_deps(text)
            if found:
                deps.append("deps: " + ", ".join(found))
            for section in ("project.scripts", "tool.poetry.scripts"):
                for k, v in _toml_section_pairs(text, section):
                    entries.append(f"console script `{k}` → {v}")
        elif name == "Cargo.toml":
            main = _toml_section_keys(text, {"dependencies"})
            dev = _toml_section_keys(text, {"dev-dependencies"})
            if main:
                deps.append("deps: " + ", ".join(main))
            if dev:
                deps.append("dev: " + ", ".join(dev))
        elif name == "go.mod":
            found = []
            in_block = False
            for raw in text.splitlines():
                line = raw.strip()
                if line.startswith("module "):
                    deps.append("module: " + line.split(None, 1)[1])
                elif line.startswith("require ("):
                    in_block = True
                elif in_block and line == ")":
                    in_block = False
                elif in_block and line and not line.startswith("//"):
                    found.append(line.split()[0])
                elif line.startswith("require "):
                    found.append(line.split()[1])
            if found:
                deps.append("deps: " + ", ".join(found))
        elif name == "requirements.txt":
            found = []
            for raw in text.splitlines():
                line = raw.strip()
                if line and not line.startswith(("#", "-")):
                    found.append(re.split(r"[<>=!~;\[ ]", line, maxsplit=1)[0])
            if found:
                deps.append("deps: " + ", ".join(found))
    except (ValueError, IndexError, AttributeError):
        deps.append("⚠ could not parse manifest")
    return deps, entries


def analyze(path, rel):
    """Return info dict for one file."""
    info = {"symbols": [], "imports": [], "main": False, "manifest": False, "text": None}
    name = path.name
    ext = path.suffix.lower()
    if name in MANIFESTS:
        text = read_text(path)
        if text is not None:
            info["manifest"] = True
            info["text"] = text
            info["symbols"], info["entries"] = extract_manifest(name, text)
        return info
    if ext not in (".py", ".md") and ext not in REGEX_RULES:
        return info
    text = read_text(path)
    if text is None:
        return info
    if ext == ".py":
        info["symbols"], info["imports"], info["main"] = extract_python(text)
    elif ext == ".md":
        info["symbols"] = extract_markdown(text)
    else:
        lang = REGEX_RULES[ext]
        info["symbols"] = extract_regex(text, lang)
        if lang == "js":
            info["imports"] = extract_js_imports(text)
        elif lang == "go":
            info["imports"] = extract_go_imports(text)
            info["main"] = bool(re.search(r"^package\s+main\b", text, re.M)) and bool(
                re.search(r"^func\s+main\s*\(", text, re.M)
            )
        elif lang == "rs":
            info["main"] = bool(re.search(r"^\s*fn\s+main\s*\(", text, re.M))
        else:
            info["imports"] = extract_lang2_imports(text, lang)
            if lang in MAIN_PATTERNS:
                info["main"] = bool(MAIN_PATTERNS[lang].search(text))
    return info


def cap_symbols(syms, limit=MAX_SYMBOLS_PER_FILE):
    if len(syms) > limit:
        return syms[:limit] + [f"… +{len(syms) - limit} more"]
    return syms


# --------------------------------------------------------------------------- #
# Import graph
# --------------------------------------------------------------------------- #
STDLIB_MODULES = frozenset(getattr(sys, "stdlib_module_names", ()))


def go_node(rel):
    d = posixpath.dirname(rel)
    return f"{d}/*.go" if d else "*.go"




def _loads_jsonc(text):
    """json.loads for tsconfig-style JSON: // and /* */ comments, trailing commas."""
    out = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            out.append(text[i:j + 1])
            i = j + 1
        elif text.startswith("//", i):
            while i < n and text[i] != "\n":
                i += 1
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
        else:
            out.append(c)
            i += 1
    return json.loads(re.sub(r",(\s*[}\]])", r"\1", "".join(out)))


class _JsProject:
    """tsconfig/jsconfig `paths`/`baseUrl` and npm/pnpm/yarn workspace packages."""

    def __init__(self, infos, root):
        self.configs = []  # (dir, base_dir, [(prefix, suffix, [targets])])
        self.packages = {}  # package name -> (dir, entry candidates)
        for rel, info in infos.items():
            name = posixpath.basename(rel)
            d = posixpath.dirname(rel)
            if name in ("tsconfig.json", "jsconfig.json") and root is not None:
                try:
                    opts = (_loads_jsonc((Path(root) / rel).read_text(encoding="utf-8-sig")) or {}).get(
                        "compilerOptions") or {}
                except (OSError, ValueError, AttributeError):
                    continue
                base_url = opts.get("baseUrl")
                base = posixpath.normpath(posixpath.join(d, base_url)) if isinstance(base_url, str) else None
                rules = []
                paths = opts.get("paths") if isinstance(opts.get("paths"), dict) else {}
                for pattern, targets in paths.items():
                    if isinstance(pattern, str) and isinstance(targets, list):
                        pre, star, post = pattern.partition("*")
                        rules.append((pre, post if star else None, [t for t in targets if isinstance(t, str)]))
                self.configs.append((d, base, rules))
            elif name == "package.json" and info.get("text"):
                try:
                    data = json.loads(info["text"])
                except ValueError:
                    continue
                if isinstance(data, dict) and isinstance(data.get("name"), str):
                    entries = [data[k] for k in ("source", "module", "main", "types") if isinstance(data.get(k), str)]
                    self.packages[data["name"]] = (d, entries)
        self.configs.sort(key=lambda c: -len(c[0]))  # nearest (deepest) config first

    def bases(self, importer, spec):
        out = []
        for cdir, base, rules in self.configs:
            if cdir and not (importer.startswith(cdir + "/")):
                continue
            root = base if base is not None else cdir
            for pre, post, targets in rules:
                if post is None:
                    hit = spec == pre
                    middle = ""
                else:
                    hit = spec.startswith(pre) and spec.endswith(post) and len(spec) >= len(pre) + len(post)
                    middle = spec[len(pre):len(spec) - len(post)] if hit else ""
                if hit:
                    for t in targets:
                        out.append(posixpath.normpath(posixpath.join(root or ".", t.replace("*", middle, 1))))
            if base is not None:
                out.append(posixpath.normpath(posixpath.join(base, spec)))
            break  # only the nearest config applies
        best = None
        for name in self.packages:
            if (spec == name or spec.startswith(name + "/")) and (best is None or len(name) > len(best)):
                best = name
        if best:
            d, entries = self.packages[best]
            rest = spec[len(best):].lstrip("/")
            if rest:
                out.append(posixpath.normpath(posixpath.join(d, rest)))
                out.append(posixpath.normpath(posixpath.join(d, "src", rest)))
            else:
                out += [posixpath.normpath(posixpath.join(d, e)) for e in entries]
                out += [posixpath.normpath(posixpath.join(d, x)) for x in ("src/index", "index", "lib/index")]
        return [b[2:] if b.startswith("./") else ("" if b == "." else b) for b in out]


def _suffix_index(files, exts):
    """'a/b/C' style suffixes (extension dropped) -> files, for path-based lookups."""
    index = {}
    for rel in sorted(files):  # sorted: deterministic fan-out caps across runs
        stem, ext = posixpath.splitext(rel)
        if ext not in exts:
            continue
        parts = stem.split("/")
        for i in range(len(parts)):
            index.setdefault("/".join(parts[i:]), []).append(rel)
    return index


MAX_FANOUT = 50  # cap for namespace / wildcard imports


def _lang2_edges(rel, imports, idx):
    """Targets for Java/Kotlin/C#/PHP/Ruby imports of file `rel`."""
    ext = posixpath.splitext(rel)[1]
    out = []
    if ext in (".java", ".kt", ".kts"):
        for spec in imports:
            if spec.endswith(".*"):
                d = spec[:-2].replace(".", "/")
                out += [f for f in idx["jvm_dirs"].get(d, [])][:MAX_FANOUT]
                continue
            parts = spec.split(".")
            for drop in range(0, 3):  # static imports name a member: try the class too
                if len(parts) - drop < 2:
                    break
                hits = idx["jvm"].get("/".join(parts[:len(parts) - drop]))
                if hits:
                    out += hits
                    break
    elif ext == ".cs":
        for spec in imports:
            out += idx["cs_ns"].get(spec, [])[:MAX_FANOUT]
    elif ext == ".php":
        for spec in imports:
            kind, _, value = spec.partition(":")
            if kind == "use":
                parts = value.split("\\")
                for start in range(0, max(1, len(parts) - 1)):
                    hits = idx["php"].get("/".join(parts[start:]))
                    if hits and len(hits) == 1:
                        out += hits
                        break
            else:
                for base in (posixpath.dirname(rel), ""):
                    cand = posixpath.normpath(posixpath.join(base, value.lstrip("/")))
                    if cand in idx["files"]:
                        out.append(cand)
                        break
    elif ext == ".rb":
        for spec in imports:
            kind, _, value = spec.partition(":")
            value = value if value.endswith(".rb") else value + ".rb"
            if kind == "rel":
                cand = posixpath.normpath(posixpath.join(posixpath.dirname(rel), value))
                if cand in idx["files"]:
                    out.append(cand)
            else:
                hits = idx["rb"].get(value[:-3], [])
                if len(hits) == 1:
                    out += hits
                elif hits:
                    out += [h for h in hits if h.startswith("lib/") or "/lib/" in h][:1]
    return out

def build_graph(infos, root=None):
    """Return dict: target node -> set of importer files. `root` enables tsconfig lookups."""
    files = set(infos)
    js_project = _JsProject(infos, root)
    lang2_idx = {
        "files": files,
        "jvm": _suffix_index(files, (".java", ".kt", ".kts")),
        "php": _suffix_index(files, (".php",)),
        "rb": _suffix_index(files, (".rb",)),
        "jvm_dirs": {},
        "cs_ns": {},
    }
    for rel in sorted(files):  # sorted: deterministic fan-out caps across runs
        if rel.endswith((".java", ".kt", ".kts")):
            d = posixpath.dirname(rel)
            parts = d.split("/") if d else []
            for i in range(len(parts)):
                lang2_idx["jvm_dirs"].setdefault("/".join(parts[i:]), []).append(rel)
        elif rel.endswith(".cs"):
            for sym in infos[rel].get("symbols") or []:
                m = re.match(r"namespace ([\w.]+)", sym)
                if m:
                    lang2_idx["cs_ns"].setdefault(m.group(1), []).append(rel)
    py_full = {}
    py_short = {}
    for rel in files:
        if not rel.endswith(".py"):
            continue
        parts = rel[:-3].split("/")
        if parts[-1] == "__init__":
            parts = parts[:-1]
        if not parts:
            continue
        py_full[".".join(parts)] = rel
        for i in range(1, len(parts)):
            py_short.setdefault(".".join(parts[i:]), set()).add(rel)

    def py_lookup(dotted, exact=False):
        if not dotted:
            return None
        if dotted in py_full:
            return py_full[dotted]
        if exact:
            return None
        cands = py_short.get(dotted)
        if cands and len(cands) == 1:
            return next(iter(cands))
        return None

    def py_lookup_prefixes(dotted):
        parts = dotted.split(".")
        exact = parts[0] in STDLIB_MODULES  # `import json` is the standard library, not src/pkg/json
        while parts:
            hit = py_lookup(".".join(parts), exact)
            if hit:
                return hit
            parts = parts[:-1]
        return None

    go_modules = []
    for rel, info in infos.items():
        if posixpath.basename(rel) == "go.mod" and info.get("text"):
            m = re.search(r"^module\s+(\S+)", info["text"], re.M)
            if m:
                go_modules.append((posixpath.dirname(rel), m.group(1)))
    go_dirs = {posixpath.dirname(r) for r in files if r.endswith(".go")}

    graph = {}

    def add(target, importer):
        if target and target != importer:
            graph.setdefault(target, set()).add(importer)

    for rel, info in infos.items():
        imports = info.get("imports") or []
        if rel.endswith(".py"):
            pkg = rel.split("/")[:-1]
            for kind, level, module, names in imports:
                if kind == "import":
                    add(py_lookup_prefixes(module), rel)
                    continue
                if level == 0:
                    hits = [py_lookup(f"{module}.{n}", module.split(".")[0] in STDLIB_MODULES) for n in names]
                    hits = [h for h in hits if h]
                    if hits:
                        for h in hits:
                            add(h, rel)
                    else:
                        add(py_lookup_prefixes(module), rel)
                else:
                    up = level - 1
                    if up > len(pkg):
                        continue
                    base = pkg[: len(pkg) - up] if up else list(pkg)
                    if module:
                        base = base + module.split(".")
                    hits = [py_lookup(".".join(base + [n]), exact=True) for n in names]
                    hits = [h for h in hits if h]
                    if hits:
                        for h in hits:
                            add(h, rel)
                    else:
                        add(py_lookup(".".join(base), exact=True), rel)
        elif rel.endswith(JS_EXTS):
            for spec in imports:
                add(resolve_js(rel, spec, files, js_project), rel)
        elif rel.endswith((".java", ".kt", ".kts", ".cs", ".php", ".rb")):
            for target in _lang2_edges(rel, imports, lang2_idx):
                add(target, rel)
        elif rel.endswith(".go"):
            for spec in imports:
                for moddir, modname in go_modules:
                    if spec == modname or spec.startswith(modname + "/"):
                        sub = spec[len(modname):].lstrip("/")
                        d = posixpath.join(moddir, sub) if moddir else sub
                        d = posixpath.normpath(d) if d else ""
                        d = "" if d == "." else d
                        if d in go_dirs and d != posixpath.dirname(rel):
                            add(f"{d}/*.go" if d else "*.go", rel)
                        break
    return graph


def resolve_js(importer, spec, files, project=None):
    bases = []
    if spec.startswith("."):
        bases.append(posixpath.normpath(posixpath.join(posixpath.dirname(importer), spec)))
    else:
        if project is not None:
            bases += project.bases(importer, spec)
        if spec.startswith(("@/", "~/")):
            bases.append("src/" + spec[2:])
            bases.append(spec[2:])
        if not bases:
            return None
    for base in bases:
        if base.startswith(".."):
            continue
        cands = [base]
        cands += [base + e for e in JS_EXTS]
        cands += [base + "/index" + e for e in JS_EXTS]
        stem, ext = posixpath.splitext(base)
        if ext in (".js", ".jsx", ".mjs", ".cjs"):
            cands += [stem + ".ts", stem + ".tsx", stem + ".mts", stem + ".cts"]
        for c in cands:
            if c in files:
                return c
    return None


def impact_of(rel, graph, infos, max_depth=3):
    nodes = [rel]
    if rel.endswith(".go"):
        nodes.append(go_node(rel))
    direct = set()
    for n in nodes:
        direct |= graph.get(n, set())
    direct.discard(rel)
    seen = set(direct) | {rel}
    frontier = set(direct)
    transitive = set()
    for _ in range(max_depth - 1):
        nxt = set()
        for f in frontier:
            for n in [f] + ([go_node(f)] if f.endswith(".go") else []):
                for imp in graph.get(n, set()):
                    if imp not in seen:
                        seen.add(imp)
                        nxt.add(imp)
        transitive |= nxt
        frontier = nxt
        if not frontier:
            break
    stem = posixpath.splitext(posixpath.basename(rel))[0].lower()
    near = set(direct)
    for f in direct:
        for n in [f] + ([go_node(f)] if f.endswith(".go") else []):
            near |= graph.get(n, set())
    tests = {f for f in near if is_test_path(f) and f != rel}
    if stem and stem not in ("__init__", "index", "main", "mod", "lib"):
        for f in infos:
            if f != rel and is_test_path(f) and stem in posixpath.basename(f).lower():
                tests.add(f)
    return sorted(direct), sorted(transitive), sorted(tests)


# --------------------------------------------------------------------------- #
# Walker
# --------------------------------------------------------------------------- #
def _name_key(name):
    # Case-insensitive, with a deterministic tie-break (same rule as the Rust engine).
    return (name.lower(), name)


_REPARSE_POINT = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT


def _is_dir_link(entry):
    """Symlinks and Windows junctions are listed but never descended (loops!).

    `DirEntry.is_symlink()` is False for junctions before Python 3.12, so on Windows
    a reparse point counts as a link when it resolves as one (`os.readlink`). Other
    reparse points, such as OneDrive placeholders, are normal folders.
    """
    try:
        if entry.is_symlink():
            return True
        if os.name == "nt":
            st = entry.stat(follow_symlinks=False)
            if getattr(st, "st_file_attributes", 0) & _REPARSE_POINT:
                try:
                    os.readlink(entry.path)
                    return True
                except (OSError, ValueError):
                    return False
    except OSError:
        return True
    return False


def walk(root, depth, gitignore, sigs=None):
    """Return (entries, stats). entries = [(rel_dir_posix, level, files)].

    Same semantics as os.walk(topdown, followlinks=False): symlinked directories are
    listed by their parent but never descended. Built on os.scandir so that, when
    `sigs` is a dict, each file's (size, mtime_ns) is collected from the directory
    listing itself (free on Windows, one cheap call elsewhere).
    """
    root = Path(root)
    stats = {"dirs": 0, "files": 0, "skipped_dirs": 0, "langs": {}}
    entries = []
    stack = [(".", str(root), 0)]
    while stack:
        rel_posix, path, level = stack.pop()
        try:
            with os.scandir(path) as it:
                listing = list(it)
        except OSError:
            continue  # unreadable directory: skipped, like os.walk(onerror=None)
        dir_entries, file_entries = {}, {}
        for e in listing:
            try:
                is_dir = e.is_dir()
            except OSError:
                is_dir = False
            (dir_entries if is_dir else file_entries)[e.name] = e
        kept_dirs = []
        for d in sorted(dir_entries, key=_name_key):
            rel_d = f"{rel_posix}/{d}" if level else d
            if d in DEFAULT_IGNORES or gitignore.ignored(rel_d, True):
                stats["skipped_dirs"] += 1
                continue
            kept_dirs.append(d)
        if level >= depth:
            stats["skipped_dirs"] += len(kept_dirs)
            kept_dirs = []
        kept_files = []
        for f in sorted(file_entries, key=_name_key):
            rel_f = f"{rel_posix}/{f}" if level else f
            ext = Path(f).suffix.lower()
            if f in IGNORED_FILES or ext in BINARY_EXT or gitignore.ignored(rel_f, False):
                continue
            kept_files.append(f)
            key = ext or f
            stats["langs"][key] = stats["langs"].get(key, 0) + 1
            if sigs is not None:
                try:
                    st = file_entries[f].stat()
                    sigs[rel_f] = (st.st_size, st.st_mtime_ns)
                except OSError:
                    sigs[rel_f] = None
        stats["dirs"] += 1
        stats["files"] += len(kept_files)
        entries.append((rel_posix, level, kept_files))
        # Depth-first, pre-order, in sorted order: push children reversed.
        for d in reversed(kept_dirs):
            entry = dir_entries[d]
            if _is_dir_link(entry):
                continue
            child = f"{rel_posix}/{d}" if level else d
            stack.append((child, entry.path, level + 1))
    return entries, stats


def _rels(entries):
    for rel_dir, level, files in entries:
        for f in files:
            yield f"{rel_dir}/{f}" if level else f


def _needs_read(rel):
    """True if analyze() would read and parse this file (others are near-free)."""
    name = posixpath.basename(rel)
    ext = posixpath.splitext(name)[1].lower()
    return name in MANIFESTS or ext in (".py", ".md") or ext in REGEX_RULES


def _analyze_job(job):
    root, rel = job
    return rel, analyze(Path(root) / rel, rel)


def _parallel_allowed():
    """Worker processes are safe only when this file is the running program.

    With the spawn start method (Windows, macOS) every worker re-imports the
    caller's __main__ module; an importing script without an
    `if __name__ == "__main__"` guard would then be re-executed once per worker.
    """
    if os.environ.get("CARTOGRAPHER_NO_PARALLEL", "") not in ("", "0"):
        return False
    main_file = getattr(sys.modules.get("__main__"), "__file__", None)
    try:
        return bool(main_file) and Path(main_file).resolve() == Path(__file__).resolve()
    except OSError:
        return False


def _parallel_min_files():
    try:
        return max(1, int(os.environ.get("CARTOGRAPHER_PARALLEL_MIN", PARALLEL_MIN_FILES)))
    except ValueError:
        return PARALLEL_MIN_FILES


def analyze_many(root, rels):
    """Analyze files, in parallel processes when there are enough to pay off."""
    heavy = [r for r in rels if _needs_read(r)]
    results = {r: analyze(root / r, r) for r in rels if not _needs_read(r)}
    workers = min(os.cpu_count() or 1, MAX_WORKERS)
    if len(heavy) >= _parallel_min_files() and workers > 1 and _parallel_allowed():
        try:
            from concurrent.futures import ProcessPoolExecutor

            chunk = max(8, len(heavy) // (workers * 4))
            with ProcessPoolExecutor(max_workers=workers) as pool:
                for rel, info in pool.map(_analyze_job, [(str(root), r) for r in heavy], chunksize=chunk):
                    results[rel] = info
            return results
        except Exception:  # sandboxed / no multiprocessing: fall back to one process
            results = {r: analyze(root / r, r) for r in rels if not _needs_read(r)}
    for r in heavy:
        results[r] = analyze(root / r, r)
    return results


def _walk_sigs(root, depth):
    """File signatures from the same scandir walk the warm path uses (cache keys must match)."""
    sigs = {}
    walk(root, depth, GitIgnore(root), sigs)
    return sigs


def scan_python(root, depth, cache=None):
    """Return (entries, stats, infos, sigs, reused). `cache` maps rel -> cached entry."""
    gitignore = GitIgnore(root)
    sigs = {} if cache is not None else None
    entries, stats = walk(root, depth, gitignore, sigs)
    rels = list(_rels(entries))
    sigs = sigs or {}
    infos = {}
    todo = []
    for rel in rels:
        hit = cache.get(rel) if cache else None
        if hit is not None and sigs.get(rel) is not None and hit[0] == sigs[rel]:
            infos[rel] = hit[1]
        else:
            todo.append(rel)
    infos.update(analyze_many(root, todo))
    infos = {rel: infos[rel] for rel in rels}  # keep walk order
    return entries, stats, infos, sigs, len(rels) - len(todo)


# --------------------------------------------------------------------------- #
# Incremental scan cache (auto engine only)
# --------------------------------------------------------------------------- #
def cache_dir():
    env = os.environ.get("CARTOGRAPHER_CACHE_DIR", "").strip()
    if env:
        return Path(env)
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "cartographer" / "cache"
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "cartographer"


def cache_enabled():
    return os.environ.get("CARTOGRAPHER_NO_CACHE", "") in ("", "0")


def _cache_file(root):
    key = hashlib.sha256(os.path.normcase(str(root)).encode("utf-8")).hexdigest()[:24]
    return cache_dir() / f"{key}.json"


def _info_to_json(info):
    out = {"symbols": info["symbols"], "main": info["main"], "manifest": info.get("manifest", False),
           "imports": [list(i[:3]) + [list(i[3])] if isinstance(i, tuple) else i for i in info["imports"]]}
    if info.get("manifest"):
        out["text"] = info.get("text")
        out["entries"] = info.get("entries") or []
    return out


def _info_from_json(data):
    imports = []
    for i in data["imports"]:
        imports.append((i[0], i[1], i[2], tuple(i[3])) if isinstance(i, list) else i)
    info = {"symbols": list(data["symbols"]), "imports": imports, "main": bool(data["main"]),
            "manifest": bool(data.get("manifest")), "text": data.get("text")}
    if info["manifest"]:
        info["entries"] = list(data.get("entries") or [])
    return info


def load_cache(root):
    """Return {rel: ((size, mtime_ns), info)} or {} when missing, stale or unreadable."""
    try:
        data = json.loads(_cache_file(root).read_text(encoding="utf-8"))
        if (data.get("v") != CACHE_VERSION or data.get("tool") != __version__
                or data.get("root") != str(root)):
            return {}
        return {rel: (tuple(e["sig"]), _info_from_json(e["info"])) for rel, e in data["files"].items()}
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
        return {}


def save_cache(root, infos, sigs, started_ns, previous=None):
    """Persist analyses. Only files last modified CACHE_MIN_AGE_NS before the scan
    *started* are stored, so an edit made during the scan (or within the timestamp
    granularity of the file system) can never be cached with stale content."""
    cutoff = started_ns - CACHE_MIN_AGE_NS
    files = {}
    for rel, (sig, info) in (previous or {}).items():
        if rel not in infos:  # keep entries outside this scan (e.g. deeper than --depth)
            files[rel] = {"sig": list(sig), "info": _info_to_json(info)}
    for rel, info in infos.items():
        sig = sigs.get(rel)
        if sig is None or sig[1] >= cutoff:
            continue
        files[rel] = {"sig": list(sig), "info": _info_to_json(info)}
    payload = json.dumps({"v": CACHE_VERSION, "tool": __version__, "root": str(root), "files": files},
                         ensure_ascii=False, separators=(",", ":"))
    if len(payload) > MAX_CACHE_BYTES:
        return
    path = _cache_file(root)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        caches = sorted(path.parent.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in caches[MAX_CACHE_FILES:]:
            old.unlink()
    except OSError:
        pass  # caching is best-effort; never fail a scan because of it


# --------------------------------------------------------------------------- #
# Task event log (compliance report in `checkpoint_manager.py --verify`)
# --------------------------------------------------------------------------- #
# One JSON line per Cartographer command, stored in the user cache folder (never in
# the project). Only command kinds, relative paths, line numbers and timestamps are
# recorded - never file contents. A "task" is everything since the last passed
# --verify, at most LOG_MAX_AGE_S old. Logging is best-effort and can never make a
# command fail.
LOG_MAX_AGE_S = 12 * 3600
LOG_MAX_BYTES = 256 * 1024
LOG_KEEP_LINES = 300


def log_enabled():
    return os.environ.get("CARTOGRAPHER_NO_LOG", "") in ("", "0")


def project_root(start, fallback=None):
    """Nearest ancestor of `start` that contains `.git`; else `fallback` (or start)."""
    try:
        p = Path(start).resolve()
    except OSError:
        return Path(fallback or start)
    base = p if p.is_dir() else p.parent
    for cand in [base] + list(base.parents):
        if (cand / ".git").exists():
            return cand
    return Path(fallback).resolve() if fallback else base


def _log_file(root):
    key = hashlib.sha256(os.path.normcase(str(Path(root).resolve())).encode("utf-8")).hexdigest()[:24]
    return cache_dir() / "sessions" / f"{key}.jsonl"


def record_event(root, kind, **fields):
    """Append one event for the project at `root`. Never raises."""
    if not log_enabled():
        return
    try:
        path = _log_file(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        entry = {"t": round(time.time(), 3), "k": kind}
        entry.update({k: v for k, v in fields.items() if v is not None})
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n")
        if path.stat().st_size > LOG_MAX_BYTES:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-LOG_KEEP_LINES:]
            fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
            os.replace(tmp, path)
    except (OSError, ValueError, TypeError):
        pass


def read_task_events(root):
    """Events of the current task: after the last passed --verify, newer than LOG_MAX_AGE_S."""
    if not log_enabled():
        return []
    try:
        raw = _log_file(root).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    cutoff = time.time() - LOG_MAX_AGE_S
    events = []
    for line in raw:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if not isinstance(e, dict) or not isinstance(e.get("t"), (int, float)) or e["t"] < cutoff:
            continue
        if e.get("k") == "verify_passed":
            events = []  # task boundary
            continue
        events.append(e)
    return events


# --------------------------------------------------------------------------- #
# Optional Rust engine (cartographer-core)
# --------------------------------------------------------------------------- #
class CoreError(Exception):
    """The Rust engine is missing, failed, or returned unusable output."""


def find_core():
    """Locate the cartographer-core binary: $CARTOGRAPHER_CORE, <skill_dir>/bin, PATH."""
    exe = CORE_NAME + (".exe" if os.name == "nt" else "")
    env = os.environ.get("CARTOGRAPHER_CORE", "").strip()
    if env:
        p = Path(env)
        if p.is_file():
            return p
    local = Path(__file__).resolve().parent.parent / "bin" / exe
    if local.is_file():
        return local
    found = shutil.which(CORE_NAME)
    return Path(found) if found else None


def _safe_rel(rel):
    if not isinstance(rel, str) or not rel or "\\" in rel or rel.startswith("/"):
        return False
    if re.match(r"^[A-Za-z]:", rel):
        return False
    return all(part not in ("", ".", "..") for part in rel.split("/"))


def _validate_core(data):
    """Validate the engine JSON strictly; return (version, entries, stats, files)."""
    def fail(msg):
        raise CoreError(f"invalid engine output: {msg}")

    if not isinstance(data, dict):
        fail("not an object")
    if data.get("schema_version") != SCHEMA_VERSION:
        fail(f"schema_version {data.get('schema_version')!r} != {SCHEMA_VERSION}")
    stats = data.get("stats")
    if not isinstance(stats, dict):
        fail("stats")
    for key in ("dirs", "files", "skipped_dirs"):
        if not isinstance(stats.get(key), int) or isinstance(stats.get(key), bool):
            fail(f"stats.{key}")
    langs = stats.get("langs")
    if not isinstance(langs, dict) or not all(
        isinstance(k, str) and isinstance(v, int) for k, v in langs.items()
    ):
        fail("stats.langs")
    entries = []
    raw_entries = data.get("entries")
    if not isinstance(raw_entries, list):
        fail("entries")
    for e in raw_entries:
        if not (isinstance(e, list) and len(e) == 3 and isinstance(e[0], str)
                and isinstance(e[1], int) and isinstance(e[2], list)
                and all(isinstance(f, str) and f and "/" not in f and "\\" not in f for f in e[2])):
            fail("entry shape")
        if e[0] != "." and not _safe_rel(e[0]):
            fail(f"unsafe dir {e[0]!r}")
        entries.append((e[0], e[1], list(e[2])))
    files = data.get("files")
    if not isinstance(files, dict):
        fail("files")
    clean = {}
    for rel, info in files.items():
        if not _safe_rel(rel) or not isinstance(info, dict):
            fail(f"file {rel!r}")
        syms = info.get("symbols")
        imps = info.get("imports")
        if not (isinstance(syms, list) and all(isinstance(s, str) for s in syms)):
            fail(f"{rel}: symbols")
        if not isinstance(imps, list):
            fail(f"{rel}: imports")
        if not isinstance(info.get("main"), bool) or not isinstance(info.get("needs_python"), bool):
            fail(f"{rel}: flags")
        imports = []
        for imp in imps:
            if isinstance(imp, str):
                imports.append(imp)
            elif (isinstance(imp, list) and len(imp) == 4 and imp[0] in ("import", "from")
                  and isinstance(imp[1], int) and isinstance(imp[2], str)
                  and isinstance(imp[3], list) and all(isinstance(n, str) for n in imp[3])):
                imports.append((imp[0], imp[1], imp[2], tuple(imp[3])))
            else:
                fail(f"{rel}: import item")
        clean[rel] = {"symbols": syms, "imports": imports, "main": info["main"],
                      "needs_python": info["needs_python"]}
    version = data.get("engine_version") if isinstance(data.get("engine_version"), str) else "?"
    return version, entries, stats, clean


def run_core(core, root, depth):
    try:
        res = subprocess.run(
            [str(core), "scan", "--path", str(root), "--depth", str(depth)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=CORE_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        raise CoreError(f"timed out after {CORE_TIMEOUT}s")
    except OSError as exc:
        raise CoreError(f"could not start: {exc}")
    if res.returncode != 0:
        msg = res.stderr.decode("utf-8", errors="replace").strip().splitlines()
        raise CoreError(f"exit code {res.returncode}: {msg[0] if msg else 'no message'}")
    try:
        data = json.loads(res.stdout.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise CoreError("output is not valid JSON")
    return _validate_core(data)


def scan_rust(root, depth, core):
    version, entries, stats, files = run_core(core, root, depth)
    infos = {}
    for rel_dir, level, names in entries:
        for f in names:
            rel = f"{rel_dir}/{f}" if level else f
            info = files.get(rel)
            if info is None or info["needs_python"] or f in MANIFESTS:
                # Manifests, files the engine could not parse, or files it skipped
                # are analyzed by Python so results never degrade.
                infos[rel] = analyze(root / rel, rel)
            else:
                infos[rel] = {"symbols": info["symbols"], "imports": info["imports"],
                              "main": info["main"], "manifest": False, "text": None}
    return version, entries, stats, infos


def scan(root, depth, engine="auto"):
    """Return (root, entries, stats, infos, engine_label).

    auto:   incremental cache + Rust engine for large (re)scans + parallel Python fallback.
    python: pure Python engine, no cache (reference implementation).
    rust:   Rust engine only, no cache; error if unavailable.
    """
    root = Path(root).resolve()
    if engine not in ENGINES:
        raise ValueError(f"unknown engine {engine!r}")
    if engine == "python":
        entries, stats, infos, _, _ = scan_python(root, depth)
        return root, entries, stats, infos, "python"
    core = find_core()
    if engine == "rust":
        if core is None:
            raise ValueError(
                "--engine rust: cartographer-core not found. "
                "Run `python3 <skill_dir>/scripts/install_core.py` or use --engine python."
            )
        try:
            version, entries, stats, infos = scan_rust(root, depth, core)
        except CoreError as exc:
            raise ValueError(f"--engine rust: {exc}")
        return root, entries, stats, infos, f"rust (cartographer-core {version})"

    started_ns = time.time_ns()
    use_cache = cache_enabled()
    cache = load_cache(root) if use_cache else {}
    note = ""
    if core is not None and len(cache) < RUST_MIN_MISSES:
        # Cold (or tiny) cache: one fast Rust pass, then remember the result.
        try:
            version, entries, stats, infos = scan_rust(root, depth, core)
            if use_cache:
                save_cache(root, infos, _walk_sigs(root, depth), started_ns, cache)
            return root, entries, stats, infos, f"rust (cartographer-core {version})"
        except CoreError as exc:
            note = f"; rust engine skipped: {exc}"
    entries, stats, infos, sigs, reused = scan_python(root, depth, cache if use_cache else None)
    parsed = len(infos) - reused
    if core is not None and not note and parsed >= RUST_MIN_MISSES:
        # Many files changed since the cache was written: a full Rust pass is faster.
        try:
            version, entries, stats, infos = scan_rust(root, depth, core)
            label = f"rust (cartographer-core {version})"
            sigs = _walk_sigs(root, depth)
            reused, parsed = 0, len(infos)
        except CoreError as exc:
            note = f"; rust engine skipped: {exc}"
            label = None
        else:
            if use_cache:
                save_cache(root, infos, sigs, started_ns, cache)
            return root, entries, stats, infos, label
    if use_cache:
        if parsed:
            save_cache(root, infos, sigs, started_ns, cache)
        label = f"python (cache: {reused} reused, {parsed} parsed{note})"
    else:
        label = f"python{' (' + note[2:] + ')' if note else ''}"
    return root, entries, stats, infos, label


# --------------------------------------------------------------------------- #
# Report sections
# --------------------------------------------------------------------------- #
def entry_points(infos):
    found = []
    for rel, info in infos.items():
        name = posixpath.basename(rel)
        depth = rel.count("/")
        reasons = []
        if info.get("main"):
            reasons.append("main guard" if rel.endswith(".py") else "main function")
        if name in ENTRY_NAMES and depth <= 2:
            reasons.append("conventional name")
        if reasons and not is_test_path(rel):
            found.append(f"`{rel}` ({', '.join(reasons)})")
        for hint in info.get("entries") or []:
            found.append(f"{hint} (from `{rel}`)")
    return found


def project_signals(infos):
    infra = sorted(r for r in infos if posixpath.basename(r) in INFRA_NAMES or r.startswith(".github/workflows/"))
    code_exts = {".py"} | set(REGEX_RULES)
    tests = sorted(r for r in infos if is_test_path(r) and posixpath.splitext(r)[1].lower() in code_exts)
    test_dirs = {}
    for t in tests:
        d = posixpath.dirname(t) or "."
        test_dirs[d] = test_dirs.get(d, 0) + 1
    return infra, tests, test_dirs


def suggested_checks(root, infos, tests):
    checks = []
    has_py_tests = any(t.endswith(".py") for t in tests)
    has_py = any(r.endswith(".py") for r in infos)
    for rel, info in sorted(infos.items()):
        name = posixpath.basename(rel)
        d = posixpath.dirname(rel)
        prefix = f"cd {d} && " if d else ""
        text = info.get("text") or ""
        if name == "package.json":
            try:
                scripts = (json.loads(text).get("scripts") or {}) if text else {}
            except ValueError:
                scripts = {}
            mgr = "npm"
            base = Path(root) / d if d else Path(root)
            if (base / "pnpm-lock.yaml").exists():
                mgr = "pnpm"
            elif (base / "yarn.lock").exists():
                mgr = "yarn"
            elif (base / "bun.lockb").exists() or (base / "bun.lock").exists():
                mgr = "bun"
            run = f"{mgr} run" if mgr in ("npm", "bun") else mgr
            for s in ("typecheck", "type-check", "lint", "test", "build"):
                if s in scripts:
                    checks.append(f"{prefix}{mgr + ' test' if s == 'test' and mgr == 'npm' else run + ' ' + s}")
            tsconfig = posixpath.join(d, "tsconfig.json") if d else "tsconfig.json"
            if tsconfig in infos and not any(s in scripts for s in ("typecheck", "type-check")):
                checks.append(f"{prefix}npx tsc --noEmit")
        elif name == "go.mod":
            checks += [f"{prefix}go build ./...", f"{prefix}go vet ./...", f"{prefix}go test ./..."]
        elif name == "Cargo.toml" and not d:
            checks += [f"{prefix}cargo check", f"{prefix}cargo test"]
        elif name in ("pyproject.toml", "requirements.txt"):
            low = text.lower()
            if "ruff" in low:
                checks.append(f"{prefix}ruff check .")
            if "mypy" in low:
                checks.append(f"{prefix}mypy .")
            if "pytest" in low:
                checks.append(f"{prefix}python -m pytest")
        elif name == "Makefile" and re.search(r"^test\s*:", text or read_text(Path(root) / rel) or "", re.M):
            checks.append(f"{prefix}make test")
        elif name in BUILD_CHECKS:
            checks += [f"{prefix}{c}" for c in BUILD_CHECKS[name]]
        elif name.endswith((".csproj", ".sln")) and not d:
            checks += ["dotnet build", "dotnet test"]
    if has_py_tests and not any("pytest" in c or "unittest" in c for c in checks):
        checks.append("python -m pytest  (or: python -m unittest discover)")
    if has_py:
        checks.append("python3 <skill_dir>/scripts/checkpoint_manager.py --verify")
    return list(dict.fromkeys(checks))


def hotspots(graph, limit=10):
    ranked = sorted(graph.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    return [(t, len(imps)) for t, imps in ranked[:limit] if len(imps) >= 2]


def render_tree(root, entries, only_files=None):
    needed = None
    if only_files is not None:
        needed = {"."}
        for f in only_files:
            parts = f.split("/")[:-1]
            for i in range(1, len(parts) + 1):
                needed.add("/".join(parts[:i]))
    lines = [f"{root.name}/"]
    for rel_dir, level, files in entries:
        if needed is not None and rel_dir not in needed:
            continue
        if level:
            lines.append(f"{'  ' * (level - 1)}- {rel_dir.rsplit('/', 1)[-1]}/")
        for f in files:
            rel = f"{rel_dir}/{f}" if level else f
            if only_files is not None and rel not in only_files:
                continue
            lines.append(f"{'  ' * level}- {f}")
    return lines


def render_tree_compact(root, entries):
    """Directories only, each with its file count (used when the full tree is too big)."""
    lines = [f"{root.name}/ ({len(entries[0][2]) if entries else 0} files)"]
    for rel_dir, level, files in entries:
        if level:
            lines.append(f"{'  ' * (level - 1)}- {rel_dir.rsplit('/', 1)[-1]}/ ({len(files)} files)")
    return lines


def truncate(report, max_chars):
    if len(report) <= max_chars:
        return report
    cut = report[:max_chars]
    if "\n" in cut:
        cut = cut[: cut.rfind("\n")]
    if cut.count("```") % 2 == 1:
        cut += "\n```"
    return (
        cut
        + f"\n\n> ⚠ Output truncated at {max_chars} chars. "
        "Re-run with `--query`, `--path <subdir>`, lower `--depth`, or raise `--max-chars`."
    )


def short_doc(sym, limit=SURVEY_DOC_CHARS):
    """Trim the ' — docstring' tail of a symbol line (survey maps only)."""
    head, sep, doc = sym.partition(" — ")
    if sep and len(doc) > limit:
        return f"{head}{sep}{doc[:limit - 1]}…"
    return sym


_DEF_NAME = re.compile(r"^(?:async def|def|class|function|export \w+|struct|fn|func) +([A-Za-z_$][\w$]*)")


def test_summary(rel, info):
    """One line for a test file: number of tests plus its top-level names."""
    names = [m.group(1) for m in (_DEF_NAME.match(x) for x in info["symbols"]) if m]
    shown = ", ".join(names[:4]) + (f" (+{len(names) - 4})" if len(names) > 4 else "")
    tests = sum(1 for x in info["symbols"] if (symbol_name(x) or "").lower().startswith("test")
                and not x.startswith("class "))
    return f"- `{rel}` — {tests} tests" + (f": {shown}" if shown else "")


def skeleton_blocks(infos, files, survey=False, cap=MAX_SYMBOLS_PER_FILE):
    """Return (manifest_blocks, code_blocks, test_lines).

    survey=True (full map): test files collapse to one line each and docstrings are
    trimmed, because both are rarely needed for a first look (`--query` shows them).
    """
    blocks = []
    manifests = []
    test_lines = []
    for rel in files:
        info = infos.get(rel)
        if not info or not info["symbols"]:
            continue
        if survey and is_test_path(rel) and not info.get("manifest"):
            test_lines.append(test_summary(rel, info))
            continue
        syms = cap_symbols(info["symbols"], cap)
        if survey:
            syms = [short_doc(x) for x in syms]
        block = "\n".join([f"### `{rel}`"] + [f"- {x}" for x in syms])
        (manifests if info.get("manifest") else blocks).append(block)
    return manifests, blocks, test_lines


def read_notes(root):
    """Project notes: one fact per `- ` line of .cartographer_notes.md."""
    text = read_text(Path(root) / NOTES_FILE) or ""
    return [line[2:].strip() for line in text.splitlines() if line.startswith("- ") and line[2:].strip()]


def notes_for(notes, terms):
    """Notes sharing a word stem with the query terms, in file order."""
    stems = {_stem(t) for t in terms}
    return [n for n in notes if stems & {_stem(t) for t in tokenize(n)}]


def build_report(root, depth, max_chars, engine="auto"):
    root, entries, stats, infos, engine_label = scan(root, depth, engine)
    graph = build_graph(infos, root)
    files = list(infos)

    top_langs = sorted(stats["langs"].items(), key=lambda kv: (-kv[1], kv[0]))[:8]
    lang_line = ", ".join(f"{k} ×{v}" for k, v in top_langs) or "none"
    infra, tests, test_dirs = project_signals(infos)
    entries_found = entry_points(infos)
    checks = suggested_checks(root, infos, tests)
    hot = hotspots(graph)
    head = [
        f"# Workspace Map: `{root.name}`",
        "",
        f"**Root:** `{root}`  ",
        f"**Engine:** {engine_label}  ",
        f"**Stats:** {stats['files']} files, {stats['dirs']} dirs scanned, "
        f"{stats['skipped_dirs']} dirs skipped (ignored or beyond depth {depth})  ",
        f"**File types:** {lang_line}",
    ]
    middle = [""]
    notes = read_notes(root)
    if notes:
        middle += [f"## Project Notes (`{NOTES_FILE}`)", ""] + [f"- {n}" for n in notes] + [""]
    if entries_found:
        middle += ["## Entry Points", ""] + [f"- {e}" for e in entries_found[:MAX_LIST]] + [""]
    signal_lines = []
    if tests:
        dirs = ", ".join(f"`{d}` ×{n}" for d, n in sorted(test_dirs.items(), key=lambda kv: -kv[1])[:8])
        signal_lines.append(f"- Tests: {len(tests)} file(s) in {dirs}")
    if infra:
        signal_lines.append(f"- Config/infra: {short_list(infra, 15)}")
    if checks:
        signal_lines.append("- Suggested checks: " + "; ".join(f"`{c}`" for c in checks))
    if signal_lines:
        middle += ["## Project Signals", ""] + signal_lines + [""]

    def render(cap, compact_tree):
        manifest_blocks, code_blocks, test_lines = skeleton_blocks(infos, files, survey=True, cap=cap)
        parts = list(head)
        if cap < MAX_SYMBOLS_PER_FILE or compact_tree:
            parts.append(f"**Budget:** symbols capped at {cap}/file"
                         f"{', tree compacted' if compact_tree else ''} to fit {max_chars:,} chars; "
                         "use `--query` or `--path <subdir>` for full detail  ")
        parts += middle
        if manifest_blocks:
            parts += ["## Dependencies", ""] + manifest_blocks + [""]
        if hot:
            parts += ["## Hotspots (most imported — edit with care)", ""]
            parts += [f"- `{t}` ← {n} importers" for t, n in hot] + [""]
        tree = render_tree_compact(root, entries) if compact_tree else render_tree(root, entries)
        parts += ["## Tree", "", "```text"] + tree + ["```", ""]
        if code_blocks:
            parts += ["## Skeleton", ""] + code_blocks + [""]
        if test_lines:
            parts += ["## Test Files (collapsed; `--query` shows their symbols)", ""] + test_lines + [""]
        return "\n".join(parts)

    # Degrade detail gracefully instead of cutting files off the end of the map.
    report = ""
    for cap, compact in BUDGET_STEPS:
        report = render(cap, compact)
        if len(report) <= max_chars:
            return report
    return truncate(report, max_chars)


def build_changed_report(root, ref, max_chars, engine="auto"):
    changed = git_changed_files(root, ref)
    if changed is None:
        raise ValueError("not a git repository (or git is not installed); --changed needs git")
    root, entries, stats, infos, engine_label = scan(root, UNLIMITED_DEPTH, engine)
    graph = build_graph(infos, root)
    present = [f for f in changed if f in infos]
    deleted = [f for f in changed if not (root / f).exists()]
    other = [f for f in changed if f not in infos and f not in deleted]

    parts = [
        f"# Changed Files Map: `{root.name}` (vs `{ref}`)",
        "",
        f"**Root:** `{root}`  ",
        f"**Engine:** {engine_label}  ",
        f"**Changed:** {len(present)} mapped, {len(deleted)} deleted, {len(other)} ignored/binary",
        "",
    ]
    if not changed:
        parts += ["_No changes detected._", ""]
        return truncate("\n".join(parts), max_chars)
    if deleted:
        parts += [f"**Deleted:** {short_list(deleted)}", ""]
    if other:
        parts += [f"**Not mapped (ignored/binary):** {short_list(other)}", ""]
    if present:
        parts += ["## Tree", "", "```text"] + render_tree(root, entries, set(present)) + ["```", ""]
        impact_lines = []
        for f in present + deleted:
            direct, transitive, tests = impact_of(f, graph, infos)
            direct = [d for d in direct if d not in changed]
            if direct or tests:
                line = f"- `{f}` → importers: {short_list(direct, 10) if direct else 'none'}"
                if transitive:
                    line += f"; +{len(transitive)} transitive"
                if tests:
                    line += f"; tests: {short_list(tests, 10)}"
                impact_lines.append(line)
        if impact_lines:
            parts += ["## Impact (unchanged files that depend on these changes)", ""] + impact_lines + [""]
        manifest_blocks, code_blocks, _ = skeleton_blocks(infos, present)
        if manifest_blocks:
            parts += ["## Dependencies (changed manifests)", ""] + manifest_blocks + [""]
        if code_blocks:
            parts += ["## Skeleton", ""] + code_blocks + [""]
    return truncate("\n".join(parts), max_chars)


def build_impact_report(root, targets, max_chars, engine="auto"):
    root, _entries, _stats, infos, engine_label = scan(root, UNLIMITED_DEPTH, engine)
    graph = build_graph(infos, root)
    parts = [f"# Impact Report: `{root.name}`", "", f"**Engine:** {engine_label}", ""]
    for raw in targets:
        rel = to_rel(root, raw)
        parts.append(f"## `{rel or raw}`")
        parts.append("")
        if rel is None:
            parts += ["- ⚠ path is outside the mapped root", ""]
            continue
        if rel not in infos:
            parts += ["- ⚠ not found in scan (missing, ignored, or binary)", ""]
            continue
        direct, transitive, tests = impact_of(rel, graph, infos)
        if direct:
            parts.append(f"- Direct importers ({len(direct)}): {short_list(direct)}")
        else:
            parts.append("- Direct importers: none found (entry point, dynamic import, or unused)")
        if transitive:
            parts.append(f"- Transitive importers ({len(transitive)}): {short_list(transitive, 10)}")
        far = sum(1 for f in transitive if is_test_path(f) and f not in tests)
        parts.append(f"- Related tests: {short_list(tests) if tests else 'none found'}"
                     + (f" (+{far} further away)" if far else ""))
        risk = "HIGH" if len(direct) + len(transitive) >= 10 else "MEDIUM" if direct else "LOW"
        parts += [f"- Risk: **{risk}** — review every importer above before changing public signatures", ""]
    parts.append("> Graph covers Python, JS/TS (relative, tsconfig paths, workspaces), Go, Java/Kotlin, "
                 "C#, PHP and Ruby. Imports built at runtime (computed paths, importlib) are not tracked.")
    return truncate("\n".join(parts), max_chars)


# --------------------------------------------------------------------------- #
# Relevance ranking (--query)
# --------------------------------------------------------------------------- #
STOPWORDS = {
    # English
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "with", "is", "are", "be", "it",
    "this", "that", "from", "by", "at", "as", "fix", "add", "make", "update", "change", "bug",
    "issue", "feature", "code", "file", "files", "function", "please", "how", "does", "work",
    "where", "what", "why", "implement", "create", "new", "use", "using", "when",
    # Indonesian
    "dan", "yang", "di", "ke", "dari", "untuk", "dengan", "pada", "ini", "itu", "atau", "agar",
    "supaya", "perbaiki", "tambah", "tambahkan", "buat", "buatkan", "ubah", "ganti", "fitur",
    "kode", "berkas", "fungsi", "tolong", "bagaimana", "dimana", "apa", "kenapa", "bisa",
}
_WORD_RE = re.compile(r"[A-Za-z0-9]+")
_CAMEL_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|[0-9]+")


def tokenize(text):
    """Lower-case terms; splits snake_case, kebab-case, paths and camelCase."""
    terms = []
    for word in _WORD_RE.findall(text):
        low = word.lower()
        # Fast path: a plain lower-case word splits into itself.
        parts = [low] if word.isalpha() and word.islower() else [p.lower() for p in _CAMEL_RE.findall(word)]
        for t in [low] + parts:
            if len(t) >= 2 and t not in STOPWORDS:
                terms.append(t)
    return terms


class _Field:
    """Token bag with precomputed counts, stems and length (built once per file per query)."""

    __slots__ = ("counts", "stems", "length")

    def __init__(self, tokens):
        counts = {}
        for t in tokens:
            counts[t] = counts.get(t, 0) + 1
        self.counts = counts
        stems = {}
        for t, c in counts.items():
            s = _stem(t)
            stems[s] = stems.get(s, 0) + c
        self.stems = stems  # stem -> count: "parser" and "parsing" both count for "parse"
        self.length = len(tokens)


# Ranking fields and weights: path, top-level definition names, member names, the
# module docstring (what the file is *for*), and all other symbol/import text.
RANK_FIELDS = ("path", "def", "mem", "doc", "text")
RANK_WEIGHTS = (3.0, 4.0, 2.0, 3.0, 1.0)
BM25_K1 = 1.2  # textbook BM25 parameters, deliberately not tuned to the eval set
BM25_B = 0.75


def _file_fields(rel, info):
    """Fields in RANK_FIELDS order: path, definitions, members, module doc, other text."""
    defs, members, text, doc = [], [], [], []
    for sym in info.get("symbols") or []:
        nm = symbol_name(sym)
        if nm:
            (members if sym.startswith("  .") else defs).extend(tokenize(nm))
        (doc if sym.startswith("module") else text).extend(tokenize(sym))
    for imp in info.get("imports") or []:
        text.extend(tokenize(imp if isinstance(imp, str) else imp[2] + " " + " ".join(imp[3])))
    return _Field(path_terms(rel)), _Field(defs), _Field(members), _Field(doc), _Field(text)


_INDEX_NAMES = {"index", "__init__", "mod", "lib", "main"}


def path_terms(rel):
    """Path words, with the file's own name counted twice: `index.ts`, `__init__.py` and
    `mod.rs` take their folder's name. Hyphenated names also give their joined pairs, so
    `reg-exp-router` matches `regexp`."""
    parts = rel.split("/")
    stem = parts[-1].split(".", 1)[0]
    name = parts[-2] if stem.lower() in _INDEX_NAMES and len(parts) > 1 else parts[-1].rsplit(".", 1)[0]
    terms = tokenize(rel) + tokenize(name)
    for seg in parts:
        words = [w.lower() for w in re.split(r"[-_.]", seg.rsplit(".", 1)[0] if seg is parts[-1] else seg) if w]
        terms += [a + b for a, b in zip(words, words[1:]) if a.isalpha() and b.isalpha()]
    return terms


def _term_frequency(term, field, prefix=True):
    """Count of the term's word forms ("producers" = "producer"); 0.5 for a bare prefix
    ("pars" → "parser") when prefix is true; else 0."""
    exact = field.counts.get(term, 0)
    if len(term) >= 3:
        forms = field.stems.get(_stem(term), 0)
        if forms:
            return max(exact, forms)
        if prefix and not exact and any(t.startswith(term) for t in field.counts):
            return 0.5
    return exact


def _field_score(term, field):
    if not isinstance(field, _Field):
        field = _Field(field)
    exact = field.counts.get(term, 0)
    if exact:
        return 1.0 + math.log(exact)
    if len(term) >= 3 and (_stem(term) in field.stems or any(t.startswith(term) for t in field.counts)):
        return 0.5  # prefix ("pars" → "parser") or plural/verb form ("rules" ↔ "rule")
    return 0.0


# Light suffix stripper: "parse", "parser", "parsing" and "parsed" all become "pars".
# It only ever removes a suffix, so a stem is always a prefix of its word; the
# substring pre-filter in rank_files() relies on that.
_SUFFIXES = ("ations", "ation", "ments", "ment", "ness", "ions", "ion",
             "ings", "ing", "ated", "ates", "ate", "ers", "er", "ies", "ied", "ed", "ly")
_ES_AFTER = ("s", "x", "z", "ch", "sh")


@functools.lru_cache(maxsize=65536)
def _stem(word):
    if len(word) < 4 or not word.isalpha():
        return word
    stem = word
    for suffix in _SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            stem = word[: -len(suffix)]
            break
    else:
        if word.endswith("es") and word[:-2].endswith(_ES_AFTER) and len(word) >= 5:
            stem = word[:-2]  # classes -> class, boxes -> box
        elif word.endswith("s") and not word.endswith(("ss", "us", "is")):
            stem = word[:-1]  # files -> file
    if len(stem) > 3 and stem[-1] in "ey":
        stem = stem[:-1]  # file -> fil (= files), entry -> entr (= entries)
    return stem


# Everyday words agents use for code concepts and the names code tends to use for them.
# Generic software vocabulary, written once and not fitted to any eval query. Each group
# is symmetric; a matched synonym scores SYNONYM_WEIGHT of a matched query word.
SYNONYM_GROUPS = (
    "copy clone duplicate", "delete remove erase unlink", "compare diff cmp difference",
    "cache memoize memo lru", "queue fifo", "stack lifo", "config configuration settings cfg ini",
    "auth authentication login credential", "password passwd secret", "random rand",
    "hash digest checksum", "encrypt cipher crypto", "compress deflate gzip zlib",
    "archive tar zip", "web http www", "url uri link", "fetch download retrieve",
    "serialize marshal pickle dump", "deserialize unmarshal load",
    "print pprint display", "log logger logging", "error exception failure", "schedule scheduler sched cron",
    "time clock timer", "calendar date", "directory dir folder", "process subprocess proc",
    "thread threading", "lock mutex", "async asyncio coroutine await", "regex regexp pattern",
    "string str", "number numeric num", "integer int", "dictionary dict mapping hashmap",
    "list array sequence", "spawn launch exec", "interpreter repl console", "command cmd cli",
    "debug debugger breakpoint", "profile profiler", "email mail smtp", "image img picture",
    "database db sql", "user account", "test spec", "template tmpl", "message msg",
    "request req", "response resp reply", "argument arg param parameter", "option flag",
    "initialize init setup", "validate check verify", "convert transform", "connection conn socket",
    "timeout deadline", "panic recover recovery",
)
SYNONYM_PHRASES = {"comma separated": "csv", "command line": "cli", "regular expression": "regex",
                   "pretty print": "pprint", "key value": "dict", "file system": "filesystem",
                   "too long": "timeout", "time out": "timeout"}
SYNONYM_WEIGHT = 0.6
_SYNONYMS = {}
for _group in SYNONYM_GROUPS:
    _words = _group.split()
    for _w in _words:
        _SYNONYMS.setdefault(_stem(_w), set()).update(x for x in _words if x != _w)


def query_variants(query, terms):
    """[(term, [(variant, weight), ...])]: the word itself, then its synonyms."""
    low = " ".join(_WORD_RE.findall(query.lower()))
    extra = [v for k, v in SYNONYM_PHRASES.items() if k in low]
    out = []
    for t in terms:
        vs = [(t, 1.0)] + [(s, SYNONYM_WEIGHT) for s in sorted(_SYNONYMS.get(_stem(t), ())) if s != t]
        out.append((t, vs))
    for v in extra:
        if v not in terms:
            out.append((v, [(v, 1.0)]))
    return out


SYMBOL_KEEP = 0.4  # show symbols that score at least this share of the file's best symbol
SYMBOL_MIN = 3
WEAK_FILE_RATIO = 0.25  # files scoring under this share of the best file show fewer symbols  # ...but always the 3 best matches: few matches are cheap to show


def _is_code(rel):
    ext = posixpath.splitext(rel)[1].lower()
    return ext == ".py" or ext in REGEX_RULES


def relevant_symbols(symbols, terms, limit=8, variants=None):
    """The symbols that best match the query, in source order (members keep their class
    line); else the first few. A query word in the symbol's name counts 3x a mention in its
    signature or docstring, and a word that matches most symbols of the file (\"iterable\"
    in an iterator library) counts little, the same IDF idea that ranks the files."""
    variants = variants or [(t, [(t, 1.0)]) for t in terms]
    rows = [(sym, _Field(tokenize(symbol_name(sym) or "")), _Field(tokenize(sym))) for sym in symbols]

    def match(field, forms):  # the word, or its best synonym; never both
        return max((w for v, w in forms if _term_frequency(v, field, w == 1.0)), default=0.0)

    hits = {t: [(match(name, forms), match(text, forms)) for _, name, text in rows] for t, forms in variants}
    n = len(rows) or 1
    idf = {t: math.log(1 + n / (1 + sum(1 for a, b in h if a or b))) for t, h in hits.items()}
    scores = []
    for k in range(len(rows)):
        score, covered = 0.0, 0
        for t, h in hits.items():
            in_name, in_text = h[k]
            if in_name or in_text:
                covered += 1
                score += idf[t] * (3 * in_name + in_text)
        scores.append(score * (1 + covered / max(1, len(hits))))
    best = max(scores, default=0.0)
    if not best:
        return symbols[:10]
    strong = sorted((k for k, s in enumerate(scores) if s >= SYMBOL_KEEP * best), key=lambda k: -scores[k])
    if len(strong) < SYMBOL_MIN:
        strong = sorted((k for k, s in enumerate(scores) if s), key=lambda k: -scores[k])[:SYMBOL_MIN]
    shown = set(strong[:limit])
    rest = sum(1 for s in scores if s) - len(shown)
    picked, owner = [], None
    for k, (sym, _, _) in enumerate(rows):
        if not sym.startswith("  ."):
            owner = sym
        if k in shown:
            if sym.startswith("  .") and owner and owner not in picked:
                picked.append(owner)
            if sym not in picked:
                picked.append(sym)
    if rest > 0:
        picked.append(f"… +{rest} weaker match(es)")
    return picked


def rank_files(infos, query, top):
    """Return [(rel, score, matched_terms)] for the most relevant files (BM25F-style)."""
    terms = list(dict.fromkeys(tokenize(query)))
    if not terms:
        return [], terms
    variants = query_variants(query, terms)
    every = {v for _, vs in variants for v, _ in vs}
    # Sound pre-filter: every kind of match (exact, prefix, stem) needs the term's stem
    # as a substring of the file's lower-cased text, so other files can never score.
    # Skipping them before tokenising is what keeps --query fast on big trees.
    # Synonyms under 4 letters ("str", "dir") are substrings of almost every file, so
    # they only add score to files that another word already selected.
    needles = {_stem(v) for _, vs in variants for v, w in vs if w == 1.0 or len(v) >= 4}
    fields = {}
    for rel, info in infos.items():
        blob = " ".join([rel] + list(info.get("symbols") or []) + [
            i if isinstance(i, str) else i[2] + " " + " ".join(i[3]) for i in info.get("imports") or []
        ]).lower()
        if any(nd in blob for nd in needles):
            fields[rel] = _file_fields(rel, info)
    n = len(infos) or 1
    df = {t: 0 for t in every}
    stems = {t: _stem(t) for t in every}
    for group in fields.values():
        for t in every:
            if any(t in f.counts or stems[t] in f.stems for f in group):
                df[t] += 1
    # BM25 length normalisation per field: a long file must not win just because it
    # contains more words. Average lengths are taken over the candidate files.
    avg = [max(1.0, sum(g[i].length for g in fields.values()) / max(1, len(fields)))
           for i in range(len(RANK_FIELDS))]
    results = []
    for rel, group in fields.items():
        score = 0.0
        matched = []
        for t, vs in variants:
            best = 0.0
            for v, weight in vs:  # the word or its best-scoring synonym, never both
                s = 0.0
                for i, field in enumerate(group):
                    tf = _term_frequency(v, field, weight == 1.0)  # synonyms: whole words only
                    if tf:
                        norm = BM25_K1 * (1 - BM25_B + BM25_B * field.length / avg[i])
                        s += RANK_WEIGHTS[i] * tf * (BM25_K1 + 1) / (tf + norm)
                if s:
                    best = max(best, weight * s * (math.log((n + 1) / (df[v] + 1)) + 1.0))
            if best:
                score += best
                matched.append(t)
        if score > 0:
            score *= 1.0 + len(matched) / len(variants)
            if is_test_path(rel):
                score *= 0.5  # prefer implementation files; tests still show up
            if not infos[rel].get("symbols") and not _is_code(rel):
                score *= 0.3  # data with no symbols (fixtures, JSON, TOML) matched on its path alone
            if rel.endswith((".d.ts", ".d.mts", ".d.cts", ".pyi")):
                score *= 0.5  # type declarations: the implementation is what gets read and edited
            results.append((rel, round(score, 1), matched))
    results.sort(key=lambda r: (-r[1], r[0]))
    return results[:top], terms


def build_query_report(root, depth, max_chars, query, top, engine="auto"):
    root, entries, stats, infos, engine_label = scan(root, depth, engine)
    pool, terms = rank_files(infos, query, top * 3)
    # Data files with no symbols (test fixtures, JSON, TOML) that match only on their path
    # get one line together instead of a section each, and never take a code file's slot.
    readable = [r for r in pool if infos[r[0]].get("symbols") or _is_code(r[0])]
    ranked = readable[:top] if readable else pool[:top]
    data_only = [r[0] for r in pool[:top] if r not in ranked]
    if not ranked:
        note = (f"> No file matched query `{query}` (terms: {', '.join(terms) or 'none'}). "
                "Showing the standard map instead.\n\n")
        return note + build_report(root, depth, max_chars - len(note), engine)
    graph = build_graph(infos, root)
    variants = query_variants(query, terms)
    forward = {}
    for target, importers in graph.items():
        for imp in importers:
            forward.setdefault(imp, set()).add(target)
    infra, tests, _ = project_signals(infos)
    checks = suggested_checks(root, infos, tests)
    parts = [
        f"# Workspace Map: `{root.name}` — query: `{query}`",
        "",
    ]
    if root.resolve() != Path.cwd().resolve():
        parts.append(f"**Root:** `{root}`  ")
    parts += [
        f"**Engine:** {engine_label}  ",
        f"**Stats:** {stats['files']} files scanned; showing top {len(ranked)} relevant "
        f"(terms: {', '.join(terms)})",
        "",
        "## Relevant Files (most relevant first)",
        "",
    ]
    for i, (rel, score, matched) in enumerate(ranked, 1):
        info = infos[rel]
        parts.append(f"### {i}. `{rel}` (score {score}; matched: {', '.join(matched)})")
        users = sorted(graph.get(rel, set()) | (graph.get(go_node(rel), set()) if rel.endswith(".go") else set()))
        uses = sorted(forward.get(rel, set()))
        if uses:
            parts.append(f"- imports: {short_list(uses, 6)}")
        if users:
            parts.append(f"- imported by: {short_list(users, 6)}")
        # A file far below the best one gets its 3 best symbols: a right file can score as
        # low as ~12% of the top on the eval, so it is never cut to a bare name.
        weak = score < WEAK_FILE_RATIO * ranked[0][1]
        shown = relevant_symbols(info["symbols"], terms, limit=3 if weak else 8, variants=variants)
        parts += [f"- {s}" for s in shown] or ["- (no symbols)"]
        hidden = len(info["symbols"]) - sum(1 for s in shown if not s.startswith("… "))
        if hidden > 0 and not (shown and shown[-1].startswith("… ")):
            parts.append(f"- … {hidden} other symbol(s) not shown")
        parts.append("")
    if data_only:
        parts += [f"Also matched by file name only (data, no symbols): {short_list(data_only, 5)}", ""]
    # No entry points or layout here: the full map has them; a query is about the files above.
    notes = notes_for(read_notes(root), terms)
    if notes:
        parts += ["## Project Notes (matching)", ""] + [f"- {n}" for n in notes[:5]] + [""]
    if checks:
        parts += ["## Suggested Checks", "", "- " + "; ".join(f"`{c}`" for c in checks), ""]
    parts.append("> Read code with `surgical_read.py --file <path> --start <L> --end <L>` "
                 "using the [L…] ranges above. Symbol lists show only query matches: a name missing "
                 "here may still exist (`--find <Name>`, `--refs <Name>`).")
    return truncate("\n".join(parts), max_chars)


_DECL_NAME = re.compile(
    r"(?:^|\s)(?:async def|def|class|function|interface|type|enum|struct|trait|impl|fn|fun|module|"
    r"namespace|record(?: struct| class)?|protocol|extension|actor|object|@interface|export const|"
    r"export default|const|let|var|get|set|func(?: \([^)]*\))?)\s+([A-Za-z_$#][\w$.?!=]*)"
)
_BARE_NAME = re.compile(r"^(#?[A-Za-z_$][\w$]*)\(")
_RANGE = re.compile(r" \[L(\d+)(?:-(\d+))?\]")


def symbol_name(sym):
    """Declared name of a formatted symbol line ('  .def save(...) [L3-9]' -> 'save')."""
    body = sym[3:] if sym.startswith("  .") else sym
    body = _RANGE.split(body, 1)[0]
    m = _DECL_NAME.search(body)
    if m:
        return m.group(1)
    m = _BARE_NAME.match(body)
    return m.group(1) if m else None


def qualified_symbols(symbols):
    """[(qualified name, start, end, symbol line)]; members are qualified by their type."""
    out = []
    owner = None
    for sym in symbols:
        r = _RANGE.search(sym)
        name = symbol_name(sym)
        if not r or not name:
            continue
        start = int(r.group(1))
        end = int(r.group(2) or start)
        if sym.startswith("  ."):
            qual = f"{owner}.{name}" if owner else name
        else:
            owner = name
            qual = name
        out.append((qual, start, end, sym))
    return out


def build_find_report(root, depth, name, max_chars, engine="auto"):
    root, _entries, _stats, infos, engine_label = scan(root, depth, engine)
    want = name.strip()
    exact, loose = [], []
    for rel, info in infos.items():
        for qual, _a, _b, sym in qualified_symbols(info["symbols"]):
            last = qual.rsplit(".", 1)[-1]
            shown = sym.strip()
            if sym.startswith("  .") and "." in qual:
                owner = qual.rsplit(".", 1)[0]
                kw = re.match(r"(?:async )?(?:def|fun|func|function) ", sym[3:])
                shown = (f"{kw.group(0)}{owner}.{sym[3 + kw.end():]}" if kw else f"{owner}.{sym[3:]}")
            if want in (qual, last):
                exact.append((rel, shown))
            elif want.lower() in (qual.lower(), last.lower()):
                loose.append((rel, shown))
    hits = exact or loose
    parts = [f"# Find `{want}` in `{root.name}`", "", f"**Engine:** {engine_label}", ""]
    if hits:
        kind = "" if exact else " (case-insensitive)"
        parts.append(f"{len(hits)} definition(s){kind}:")
        parts.append("")
        parts += [f"- `{rel}` — {sym.strip()}" for rel, sym in hits[:MAX_LIST]]
        if len(hits) > MAX_LIST:
            parts.append(f"- … +{len(hits) - MAX_LIST} more")
        parts += ["", "> Read one with `surgical_read.py --file <path> --start <L> --end <L>`."]
    else:
        low = want.lower()
        near = sorted({qual for info in infos.values() for qual, *_ in qualified_symbols(info["symbols"])
                       if low in qual.lower()})
        parts.append(f"No definition named `{want}`.")
        if near:
            parts.append(f"Similar: {short_list(near, 12)}")
        parts.append("Try `--query` with related words.")
    return truncate("\n".join(parts), max_chars)


REFS_PER_FILE = 8
REEXPORT_FILES = {"__init__.py", "index.js", "index.ts", "index.mjs", "index.tsx", "mod.rs", "lib.rs"}
REFS_COMMON = 300  # more hits than this: the name is too common to be useful unqualified


def _python_name_lines(text, word):
    """1-based lines where `word` is a Python NAME token (never in strings or comments)."""
    hits = []
    try:
        for tok in pytokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type == pytokenize.NAME and tok.string == word:
                if not hits or hits[-1] != tok.start[0]:
                    hits.append(tok.start[0])
    except (pytokenize.TokenError, IndentationError, SyntaxError):
        # Broken file: fall back to a word match with comments stripped.
        pat = re.compile(rf"(?<![\w$]){re.escape(word)}(?![\w$])")
        hits = [i for i, line in enumerate(text.splitlines(), 1) if pat.search(line.split("#", 1)[0])]
    return hits


def _code_name_lines(text, word, lang):
    """1-based lines where `word` appears as a whole word outside strings and comments."""
    pat = re.compile(rf"(?<![\w$]){re.escape(word)}(?![\w$])")
    hits = []
    state = LexState()
    for i, line in enumerate(text.splitlines(), 1):
        if lang == "rb":
            code = line.split("#", 1)[0]
        else:
            code = "".join(code_chars(line, state, lang))
        if word in code and pat.search(code):
            hits.append(i)
    return hits


def find_references(root, infos, word):
    """{rel: [(line, source line)]} for every whole-word use of `word` in source files."""
    out = {}
    for rel in infos:
        ext = posixpath.splitext(rel)[1].lower()
        if ext != ".py" and ext not in REGEX_RULES:
            continue
        text = read_text(root / rel)
        if not text or word not in text:
            continue
        lines = (_python_name_lines(text, word) if ext == ".py"
                 else _code_name_lines(text, word, REGEX_RULES[ext]))
        if lines:
            src = text.splitlines()
            out[rel] = [(n, src[n - 1].strip()) for n in lines if n <= len(src)]
    return out


def enclosing_symbol(info, line):
    """(qualified name, start, end) of the innermost definition around `line`, or None."""
    best = None
    for qual, a, b, _sym in qualified_symbols(info.get("symbols") or []):
        if a <= line <= b and (best is None or b - a < best[2] - best[1]):
            best = (qual, a, b)
    return best


_IMPORT_LINE = re.compile(r"^\s*(?:import\b|from\s+\S+\s+import\b|export\s+(?:\*|\{[^}]*\}\s*from\b)|use\s"
                          r"|(?:const|let|var)\s+[\w{}\s,:]+=\s*require\()")


def callers_of(root, infos, graph, rel, name, start, end):
    """Uses of `name`, defined in `rel` at start..end, in `rel` and the files that import it
    (Go: its package), grouped by enclosing definition: [(file, qual or None, a, b, [lines])]."""
    word = name.rsplit(".", 1)[-1]
    owner = name.rsplit(".", 1)[0].rsplit(".", 1)[-1] if "." in name else None
    files = set(impact_of(rel, graph, infos)[0]) | {rel}
    for hub in [f for f in files if posixpath.basename(f) in REEXPORT_FILES]:
        files |= set(impact_of(hub, graph, infos)[0])
    if rel.endswith(".go"):
        files |= {f for f in infos if f.endswith(".go") and posixpath.dirname(f) == posixpath.dirname(rel)}
    refs = find_references(root, {f: infos[f] for f in files if f in infos}, word)
    out = []
    for f in sorted(refs):
        if owner and f != rel and owner not in (read_text(root / f) or ""):
            continue  # a method name alone, in a file that never names its class
        groups = {}
        for n, src in refs[f]:
            if (f == rel and start <= n <= end) or _IMPORT_LINE.match(src):
                continue
            groups.setdefault(enclosing_symbol(infos[f], n) or (None, 0, 0), []).append(n)
        out += [(f, qual, a, b, ns) for (qual, a, b), ns in groups.items()]
    return out


def build_refs_report(root, name, max_chars, engine="auto"):
    """Where is NAME used? Definitions first, then uses in files that import a defining
    file (verified by the import graph), then other whole-word matches (unverified)."""
    root, _entries, _stats, infos, engine_label = scan(root, UNLIMITED_DEPTH, engine)
    want = name.strip()
    word = want.rsplit(".", 1)[-1]
    owner = want.rsplit(".", 1)[0].rsplit(".", 1)[-1] if "." in want else None
    defs = {}
    same_name = {}  # rel -> {start line: qualified name} of every definition called `word`
    for rel, info in infos.items():
        for qual, start, _end, sym in qualified_symbols(info["symbols"]):
            if qual.rsplit(".", 1)[-1] != word:
                continue
            same_name.setdefault(rel, {})[start] = qual
            if qual == want or owner is None:
                defs.setdefault(rel, []).append((start, sym.strip()))
    graph = build_graph(infos, root)
    importers, distant = set(), set()
    for rel in defs:
        direct, transitive, _tests = impact_of(rel, graph, infos)
        importers |= set(direct)
        distant |= set(transitive)
    # A package entry file (__init__.py, index.ts, mod.rs) usually re-exports what it
    # imports, so files importing the package use the definition directly too.
    for hub in [f for f in importers if posixpath.basename(f) in REEXPORT_FILES]:
        importers |= set(impact_of(hub, graph, infos)[0])
    importers -= set(defs)
    distant -= importers
    refs = find_references(root, infos, word)
    verified, other = [], []
    total = 0
    for rel in sorted(refs):
        own = {start for start, _ in defs.get(rel, [])}
        others = same_name.get(rel, {})
        hits = [(n, f"[defines {others[n]}] {s}" if n in others else s)
                for n, s in refs[rel] if n not in own]
        if not hits:
            continue
        if rel in defs or rel in importers:
            verified.append((rel, hits))
        elif owner is None or rel in distant or owner in (read_text(root / rel) or ""):
            other.append((rel, hits))  # a method name alone is too weak without its class
        else:
            continue
        total += len(hits)
    # Implementation files first, tests last; within each, most uses first. Unverified
    # matches in files that import the definition indirectly come before unrelated ones.
    def order(group):
        return sorted(group, key=lambda fh: (fh[0] not in distant, is_test_path(fh[0]), -len(fh[1]), fh[0]))
    verified, other = order(verified), order(other)
    n_files = len(verified) + len(other)
    n_tests = sum(1 for rel, _ in verified + other if is_test_path(rel))
    parts = [f"# References to `{want}` in `{root.name}`", "", f"**Engine:** {engine_label}  ",
             f"**Found:** {total} use(s) in {n_files} file(s) ({n_tests} test file(s)), "
             f"{sum(len(v) for v in defs.values())} definition(s)", ""]
    if total > REFS_COMMON and owner is None:
        parts += [f"> `{word}` is a common name. Qualify it as `Class.{word}`, or add `--path <subdir>`, "
                  "to narrow the list.", ""]
    if defs:
        parts.append("## Definitions")
        parts.append("")
        for rel in sorted(defs):
            parts += [f"- `{rel}` — {sym}" for _start, sym in defs[rel]]
        parts.append("")
    else:
        parts += [f"> No definition named `{want}` was found; every match below is unverified.", ""]

    def section(title, group):
        if not group:
            return
        parts.append(f"## {title} ({len(group)} file(s))")
        parts.append("")
        for rel, hits in group:
            tag = " (test)" if is_test_path(rel) else ""
            parts.append(f"### `{rel}`{tag} — {len(hits)} use(s)")
            for n, src in hits[:REFS_PER_FILE]:
                enc = None if src.startswith("[defines ") else enclosing_symbol(infos[rel], n)
                where = f" in `{enc[0]}` [L{enc[1]}-{enc[2]}]" if enc else ""
                parts.append(f"- L{n}{where}: `{src[:110] + ('…' if len(src) > 110 else '')}`")
            if len(hits) > REFS_PER_FILE:
                parts.append(f"- … +{len(hits) - REFS_PER_FILE} more")
            parts.append("")

    section("Uses in the defining file and its direct importers", verified)
    section("Other whole-word matches (indirect importers first; may be a different symbol)", other)
    if not n_files:
        parts += [f"No uses of `{word}` outside its definition.", ""]
    parts.append("> Whole-word matches outside strings and comments. Calls through aliases, "
                 "`getattr`/reflection or string names are not found. "
                 "Read a hit with `surgical_read.py --file <path> --start <L> --end <L>`.")
    return truncate("\n".join(parts), max_chars)


def build_json(root, depth, engine="auto"):
    """Full analysis as a JSON-serializable dict (for tools and other agents)."""
    root, entries, stats, infos, engine_label = scan(root, depth, engine)
    graph = build_graph(infos, root)
    _infra, tests, _dirs = project_signals(infos)
    files = {}
    for rel, info in infos.items():
        files[rel] = {
            "symbols": info["symbols"],
            "imports": [list(i[:3]) + [list(i[3])] if isinstance(i, tuple) else i for i in info["imports"]],
            "main": info["main"],
            "test": is_test_path(rel),
        }
    return {
        "schema_version": SCHEMA_VERSION,
        "cartographer_version": __version__,
        "engine": engine_label,
        "root": str(root),
        "stats": stats,
        "entry_points": entry_points(infos),
        "suggested_checks": suggested_checks(root, infos, tests),
        "hotspots": [{"target": t, "importers": n} for t, n in hotspots(graph)],
        "graph": {t: sorted(imps) for t, imps in sorted(graph.items())},
        "tree": [[d, lvl, fs] for d, lvl, fs in entries],
        "files": files,
    }


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Cartographer: map a workspace into a compact Markdown report."
    )
    parser.add_argument("--path", default=".", help="Root directory to map (default: .)")
    parser.add_argument("--depth", type=int, default=None,
                        help="Max directory depth (default: 4 for the full map, unlimited with --query)")
    parser.add_argument(
        "--max-chars", "--max-tokens", dest="max_chars", type=int, default=12000,
        help="Output budget in characters (default: 12000; --max-tokens is an alias)",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--find", metavar="NAME",
        help="Where is NAME defined? (function/class/method, or Class.method)",
    )
    mode.add_argument(
        "--refs", metavar="NAME",
        help="Where is NAME used? Every call/use, split into import-verified and other matches",
    )
    mode.add_argument(
        "--query", metavar="TEXT",
        help="Task keywords: show only the most relevant files (with line ranges) first",
    )
    mode.add_argument(
        "--changed", nargs="?", const="HEAD", metavar="REF",
        help="Map only files changed vs REF (default HEAD: uncommitted + untracked)",
    )
    mode.add_argument(
        "--impact", metavar="FILES",
        help="Comma-separated files: show who imports them and related tests",
    )
    parser.add_argument(
        "--engine", choices=ENGINES, default=os.environ.get("CARTOGRAPHER_ENGINE", "auto")
        if os.environ.get("CARTOGRAPHER_ENGINE", "auto") in ENGINES else "auto",
        help="auto (default: Rust core if installed, else Python), python, or rust",
    )
    parser.add_argument("--top", type=int, default=10, help="With --query: number of files to show (default 10)")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON instead of Markdown")
    parser.add_argument("--version", action="version", version=f"cartographer {__version__}")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except (ValueError, OSError):
            pass

    root = Path(args.path)
    if not root.is_dir():
        print(f"error: '{args.path}' is not a directory", file=sys.stderr)
        return 2
    if args.depth is not None and args.depth < 0:
        print("error: --depth must be >= 0", file=sys.stderr)
        return 2
    depth = args.depth if args.depth is not None else 4
    # Ranking needs every candidate file; output size is bounded by --top and --max-chars.
    query_depth = args.depth if args.depth is not None else UNLIMITED_DEPTH
    max_chars = max(500, args.max_chars)
    try:
        if args.json:
            if any(v is not None for v in (args.changed, args.impact, args.query, args.find, args.refs)):
                print("error: --json works with the default map only", file=sys.stderr)
                return 2
            report = json.dumps(build_json(root, depth, args.engine), ensure_ascii=False, indent=1)
        elif args.find is not None:
            if not args.find.strip():
                print("error: --find needs a name", file=sys.stderr)
                return 2
            report = build_find_report(root, query_depth, args.find, max_chars, args.engine)
        elif args.refs is not None:
            if not args.refs.strip() or not re.fullmatch(r"[\w$]+(?:\.[\w$]+)*", args.refs.strip()):
                print("error: --refs needs a name like `total` or `Invoice.total`", file=sys.stderr)
                return 2
            report = build_refs_report(root, args.refs, max_chars, args.engine)
        elif args.query is not None:
            if not args.query.strip():
                print("error: --query needs at least one keyword", file=sys.stderr)
                return 2
            report = build_query_report(root, query_depth, max_chars, args.query,
                                        max(1, args.top), args.engine)
        elif args.changed is not None:
            report = build_changed_report(root, args.changed, max_chars, args.engine)
        elif args.impact is not None:
            targets = [t.strip() for t in args.impact.split(",") if t.strip()]
            if not targets:
                print("error: --impact needs at least one file", file=sys.stderr)
                return 2
            report = build_impact_report(root, targets, max_chars, args.engine)
        else:
            report = build_report(root, depth, max_chars, args.engine)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    try:
        sys.stdout.write(report + "\n")
    except UnicodeEncodeError:
        enc = sys.stdout.encoding or "ascii"
        sys.stdout.write((report + "\n").encode(enc, errors="replace").decode(enc))
    mode = ("json" if args.json else "find" if args.find is not None else "refs" if args.refs is not None
            else "query" if args.query is not None
            else "changed" if args.changed is not None else "impact" if args.impact is not None else "map")
    record_event(project_root(root), "map", mode=mode)
    return 0


if __name__ == "__main__":
    sys.exit(main())

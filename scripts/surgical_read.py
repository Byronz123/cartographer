#!/usr/bin/env python3
"""Cartographer surgical reader: print only the lines you need, with line numbers.

Use the [L<start>-<end>] ranges from map_workspace.py instead of loading whole
files into the context window.

    python3 surgical_read.py --file src/app.py --start 120 --end 168
    python3 surgical_read.py --file src/app.py --symbol UserService.save
    python3 surgical_read.py --file src/app.py --start 120            # 80 lines from 120

Target lines are printed as `  45 | code`; context lines as `  40 : code`.
Standard library only. Works on Windows, macOS and Linux.
"""

import argparse
import ast
import builtins
import io
import keyword
import tokenize
import re
import sys
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import map_workspace  # noqa: E402  (same directory, stdlib only; shares the extractors)

BOM = chr(0xFEFF)  # UTF-8 byte order mark, stripped like CPython does

DEFAULT_CONTEXT = 5
DEFAULT_SPAN = 80
DEFAULT_MAX_LINES = 400
MAX_LINE_CHARS = 500
OUTLINE_LINES = 150  # --symbol on a bigger class prints its head and a member outline (--full: all)
CALLS_MAX = 8  # project definitions listed under a read ("Calls into project code")
CALLERS_MAX = 6  # callers listed under a --symbol read ("Called by")
CALL_SKIP = (set(keyword.kwlist) | set(dir(builtins)) |
             {"if", "for", "while", "switch", "catch", "return", "function", "typeof", "sizeof",
              "new", "super", "match", "require", "println", "printf", "fmt", "func", "fn"})
# obj.name(...) with one of these names is far more often a built-in type's method than ours
BUILTIN_METHODS = set().union(*(dir(t) for t in (str, bytes, list, dict, set, tuple, int, float))) | {
    "push", "pop", "map", "filter", "reduce", "forEach", "then", "catch", "length", "slice", "splice",
    "toString", "unwrap", "expect", "clone", "iter", "collect", "len", "get", "set", "has", "add"}
OUTLINE_HEAD = 40  # most lines of a class head (signature, docstring, attributes) in an outline
BRACE_EXTS = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".go", ".rs", ".java", ".c", ".h",
              ".cpp", ".hpp", ".cs", ".kt", ".swift", ".php", ".scala", ".dart"}
DECL_WORDS = r"(?:function|class|def|fn|func|struct|interface|type|enum|trait|impl|const|let|var|module|object)"


class ReadError(Exception):
    pass


APPROX = []  # notes about approximate symbol ranges, appended to the header line
MEMBERS = []  # direct members (qualified name, start, end) of the class --symbol found
_TYPE_DECL = re.compile(r"^\s*(?:@.*|(?:export\s+)?(?:default\s+)?(?:pub(?:\([^)]*\))?\s+)?(?:abstract\s+|final\s+|sealed\s+|data\s+)*"
                        r"(?:class|struct|impl|interface|trait|enum|module|object)\b.*)$")


def out(text):
    try:
        sys.stdout.write(text + "\n")
    except UnicodeEncodeError:
        enc = sys.stdout.encoding or "ascii"
        sys.stdout.write((text + "\n").encode(enc, errors="replace").decode(enc))


def load_lines(path):
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise ReadError(f"cannot read {path}: {exc.strerror or exc}")
    if b"\x00" in data[:8192]:
        raise ReadError(f"{path} looks like a binary file; refusing to print it")
    text = data.decode("utf-8", errors="replace")
    if text.startswith(BOM):
        text = text[1:]
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


# --------------------------------------------------------------------------- #
# Symbol lookup
# --------------------------------------------------------------------------- #
def _python_symbols(source):
    """Yield (qualified_name, start_line, end_line) for every class/def at any depth."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return
    stack = [(tree, "")]
    while stack:
        node, prefix = stack.pop()
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                qual = f"{prefix}{child.name}"
                start = min([child.lineno] + [d.lineno for d in child.decorator_list])
                yield qual, start, child.end_lineno or child.lineno
                stack.append((child, qual + "."))
            elif not isinstance(child, ast.expr):
                stack.append((child, prefix))


_PY_DECL = re.compile(r"^([ \t]*)(?:async[ \t]+)?(?:def|class)[ \t]+([A-Za-z_]\w*)")


def _python_symbols_by_indent(lines):
    """Fallback for files CPython cannot parse: locate defs/classes by indentation."""
    found = []
    stack = []  # (indent, name)
    for i, line in enumerate(lines):
        m = _PY_DECL.match(line)
        if not m:
            continue
        indent = len(m.group(1).expandtabs(8))
        while stack and stack[-1][0] >= indent:
            stack.pop()
        qual = ".".join([name for _, name in stack] + [m.group(2)])
        start = i
        while start > 0 and lines[start - 1].strip().startswith("@"):
            start -= 1
        end = i
        for j in range(i + 1, len(lines)):
            text = lines[j]
            if not text.strip():
                continue
            body_indent = len(text.expandtabs(8)) - len(text.expandtabs(8).lstrip())
            if body_indent <= indent and not text.lstrip().startswith((")", "]", "}")):
                break
            end = j
        found.append((qual, start + 1, end + 1))
        stack.append((indent, m.group(2)))
    return found


def _brace_end(lines, start_idx):
    """Line index where the brace block opened at/after start_idx closes (strings/comments aware)."""
    depth = 0
    opened = False
    in_block_comment = False
    for i in range(start_idx, len(lines)):
        line = lines[i]
        k = 0
        quote = None
        while k < len(line):
            c = line[k]
            if in_block_comment:
                if line.startswith("*/", k):
                    in_block_comment = False
                    k += 2
                    continue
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
            if line.startswith("//", k):
                break
            if line.startswith("/*", k):
                in_block_comment = True
                k += 2
                continue
            if c in "\"'`":
                quote = c
            elif c == "{":
                depth += 1
                opened = True
            elif c == "}":
                depth -= 1
                if opened and depth <= 0:
                    return i
            k += 1
        if not opened and i > start_idx and line.strip().endswith(";"):
            return i  # declaration without a body (e.g. `type X = Y;`)
    return start_idx if not opened else len(lines) - 1


def _note_members(qual, found):
    depth = qual.count(".") + 1
    MEMBERS[:] = [(q, a, b) for q, a, b in found if q.startswith(qual + ".") and q.count(".") == depth]


def is_type_decl(lines, start, end):
    """True when the symbol at start declares a class/struct/impl/... (decorators allowed above it)."""
    for n in range(start, min(end, start + 20) + 1):
        text = lines[n - 1].strip()
        if not text or text.startswith("@") or text.startswith("#["):
            continue
        return bool(_TYPE_DECL.match(text))
    return False


def outline(path, lines, qual, start, end, members):
    """Head of a big class plus one line per member, so the agent picks the member it needs."""
    first_member = min(a for _, a, _ in members)
    head_end = min(first_member - 1, start + OUTLINE_HEAD - 1)
    rows = render(path, lines, start, head_end, 0, OUTLINE_HEAD)
    rows[0] = (f"# {path} — `{qual}` is a big class: lines {start:,}-{end:,} of {len(lines):,}. "
               f"Head (L{start}-{head_end}) and its {len(members)} members:")
    rows = rows[:1] + rows[1:]
    width = len(str(end))
    for q, a, b in members:
        sig = lines[a - 1].strip()
        k = a
        while sig.startswith("@") and k < b:  # show the def line, not its decorator
            sig = lines[k].strip()
            k += 1
        if len(sig) > 120:
            sig = sig[:117] + "…"
        rows.append(f"{'':>{width}}   .{q.rsplit('.', 1)[-1]} [L{a}-{b}] {sig}")
    # Class-level code outside the head and the members (attributes, aliases between methods).
    covered = set(range(start, head_end + 1))
    for _, a, b in members:
        covered.update(range(a, b + 1))
    loose = [n for n in range(start, end + 1) if n not in covered
             and lines[n - 1].strip() and not lines[n - 1].strip().startswith(("#", "//"))]
    if loose and len(loose) <= 20:
        rows.append("# Other class-level lines:")
        rows += [f"{n:>{width}} | {lines[n - 1][:MAX_LINE_CHARS]}" for n in loose]
    elif loose:
        rows.append(f"# {len(loose)} other class-level lines (e.g. L{loose[0]}, L{loose[-1]}): "
                    "not shown; read them by range.")
    rows.append(f"# Read a member: --symbol {qual}.<name> (or --start/--end above). "
                f"Whole class: --full, or --start {start} --end {end}.")
    return rows, head_end


# --------------------------------------------------------------------------- #
# Calls into project code
# --------------------------------------------------------------------------- #
_CALL_RE = re.compile(r"(?:\b(self|cls|this)\s*\.\s*|([A-Za-z_$][\w$]*)?\s*(\.)\s*)?(?<![\w$])([A-Za-z_$][\w$]*)\s*\(")


def _python_calls(lines, start, end):
    """[(name, kind, receiver)] called in lines start..end; kind: 'self', 'attr' or 'plain'."""
    calls = []
    try:
        toks = [t for t in tokenize.generate_tokens(io.StringIO("\n".join(lines) + "\n").readline)
                if t.type not in (tokenize.NL, tokenize.NEWLINE, tokenize.COMMENT, tokenize.INDENT,
                                  tokenize.DEDENT)]
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return None
    for i, tok in enumerate(toks):
        if tok.start[0] > end:
            break
        if (tok.start[0] < start or tok.type != tokenize.NAME or i + 1 >= len(toks)
                or toks[i + 1].string != "("):
            continue
        kind, recv = "plain", ""
        if i and toks[i - 1].string == ".":
            recv = toks[i - 2].string if i > 1 and toks[i - 2].type == tokenize.NAME else ""
            kind = "self" if recv in ("self", "cls") else "attr"
            if kind == "attr" and i > 3 and toks[i - 3].string == "." and toks[i - 4].string in ("self", "cls"):
                recv = "self." + recv
        elif i and toks[i - 1].string in ("def", "class"):
            continue
        calls.append((tok.string, kind, recv))
    return calls


_DECL_BEFORE = re.compile(r"(?:\bfunc(?:\s*\([^)]*\))?|\bfunction\*?|\bfn|\bfun|\bdef|\bsub|\bvoid|"
                          r"\bnew\s+[\w.]+\s*\(.*\)\s*\{.*\bfunction)\s+$")
_METHOD_DECL = re.compile(r"^\s*(?:(?:async|static|get|set|public|private|protected|override|readonly|abstract)\s+)*"
                          r"\*?[A-Za-z_$][\w$]*\s*(?:<[^>]*>)?\s*\([^)]*\)\s*(?::\s*[^{=]+)?\{\s*$")
_CONTROL = re.compile(r"^\s*(?:if|for|while|switch|catch|with|return|else\s+if)\b")


def _code_calls(lines, start, end, lang):
    state = map_workspace.LexState()
    calls = []
    for n, line in enumerate(lines, 1):
        if n > end:
            break
        code = line.split("#", 1)[0] if lang == "rb" else "".join(map_workspace.code_chars(line, state, lang))
        if n < start:
            continue
        if _METHOD_DECL.match(code) and not _CONTROL.match(code):
            continue  # `find(id: string) {`: a method being declared, not called
        for m in _CALL_RE.finditer(code):
            if _DECL_BEFORE.search(code[:m.start()]):
                continue  # func Name( / function name( / fn name(: a declaration
            kind = "self" if m.group(1) else "attr" if m.group(3) else "plain"
            recv = m.group(2) or ""
            if recv and re.search(r"\b(self|this)\s*\.\s*$", code[:m.start(2)]):
                recv = "self." + recv
            calls.append((m.group(4), kind, recv))
    return calls


def shown_path(path):
    """A path the agent can pass straight back: relative to the working folder, else absolute."""
    try:
        return path.resolve().relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def posixpath_stem(rel):
    base = rel.rsplit("/", 1)[-1]
    if base in ("__init__.py", "index.ts", "index.js", "mod.rs"):
        base = rel.rsplit("/", 2)[-2] if "/" in rel else base
    return base.split(".", 1)[0]


_GO_RECEIVER = re.compile(r"^\s*func\s*\(\s*\w*\s+\*?([A-Za-z_]\w*)")
# (pattern, group of the variable, group of the type). A type is used only if the project
# defines a class/struct by that name, so a wrong capture can't produce a wrong answer.
_BINDINGS = [
    (re.compile(r"\b(?:(self|this)\s*\.\s*)?([A-Za-z_$][\w$]*)\s*(?::\s*[\w.<>\[\]| ]+?\s*)?:?=\s*"
                r"(?:new\s+|&|await\s+)?([A-Za-z_$][\w$.]*?)\s*[({]"), 2, 3),
    (re.compile(r"\b(?:(self|this)\s*\.\s*)?([A-Za-z_$][\w$]*)\s*:\s*(?:Optional\[|typing\.Optional\[|\?)?"
                r"([A-Z][\w$]*)"), 2, 3),
    (re.compile(r"\b(?:private|public|protected|readonly)\s+(?:readonly\s+)?()([A-Za-z_$][\w$]*)\s*:\s*"
                r"([A-Z][\w$]*)"), 2, 3),
    (re.compile(r"\b(?:val|var|let|const)\s+()([A-Za-z_]\w*)\s*=\s*([A-Z]\w*)\s*\("), 2, 3),
    (re.compile(r"[(,]\s*()([a-z_]\w*)\s+\*?([A-Za-z_]\w*)\s*(?=[,)])"), 2, 3),  # Go params: (s *Store, ...)
    (re.compile(r"\b([A-Z]\w*)(?:<[^>]*>)?\s+()([a-z_]\w*)\s*(?:=|;|,|\))"), 3, 1),  # Java/C#: Type name =
]
_ALIASES = [  # (pattern, alias group, target group)
    (re.compile(r"^\s*import\s+([\w.]+)\s+as\s+(\w+)", re.M), 2, 1),
    (re.compile(r"^\s*from\s+[\w.]+\s+import\s+(\w+)\s+as\s+(\w+)", re.M), 2, 1),
    (re.compile(r"\bimport\s+\*\s+as\s+(\w+)\s+from\s+['\"]([^'\"]+)['\"]"), 1, 2),
    (re.compile(r"\bimport\s+(\w+)\s+from\s+['\"]([^'\"]+)['\"]"), 1, 2),
    (re.compile(r"\b(?:const|let|var)\s+(\w+)\s*=\s*require\(\s*['\"]([^'\"]+)['\"]"), 1, 2),
    (re.compile(r"^\s*(\w+)\s+\"([^\"]+)\"", re.M), 1, 2),  # Go: alias "path/to/pkg"
]


def bindings(lines, start, end, ext):
    """{receiver: type name} for variables the code in start..end can see: parameters,
    assignments in the range, and self./this. attributes anywhere in the file."""
    found = {}
    for n, line in enumerate(lines, 1):
        in_range = start <= n <= end
        if not in_range and "self." not in line and "this." not in line:
            continue
        if ext == ".go" and in_range:
            m = _GO_RECEIVER.match(line)
            head = re.match(r"^\s*func\s*\(\s*(\w+)", line)
            if m and head:
                found[head.group(1)] = m.group(1)
        for k, (pat, var_g, type_g) in enumerate(_BINDINGS):
            for m in pat.finditer(line):
                if k == 0 and not _is_construction(m.group(0), m.group(type_g), ext):
                    continue
                owner = m.group(1) if var_g == 2 and m.lastindex and m.group(1) in ("self", "this") else ""
                if not in_range and not owner:
                    continue
                var, typ = m.group(var_g), m.group(type_g).rsplit(".", 1)[-1]
                if ext == ".go" and typ.startswith("New") and len(typ) > 3:
                    typ = typ[3:]
                found.setdefault(f"self.{var}" if owner else var, typ)
    return found


def _is_construction(text, typ, ext):
    """`x = Repo()` is a construction only where the language spells one that way: Go needs a
    composite literal or NewX(), brace languages need `new`; a method call never counts."""
    last = typ.rsplit(".", 1)[-1]
    if ext == ".go":
        return text.rstrip().endswith("{") or (last.startswith("New") and len(last) > 3)
    if ext in (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".java", ".cs", ".php"):
        return bool(re.search(r"\bnew\s", text))
    if ext == ".rs":
        return text.rstrip().endswith("{")
    return last[:1].isupper() and (typ == last or typ.split(".")[0].islower())


def import_aliases(text):
    """{alias: file stem} for `import a.b as x`, `import * as x from './y'`, Go aliases."""
    out = {}
    for pat, alias_g, target_g in _ALIASES:
        for m in pat.finditer(text):
            parts = m.group(target_g).replace("\\", "/").rstrip("/").split("/")
            target = parts[-2] if len(parts) > 1 and parts[-1].split(".")[0] in ("index", "mod") else parts[-1]
            out[m.group(alias_g)] = target.rsplit(".", 1)[-1] if "/" not in m.group(target_g) else \
                target.split(".", 1)[0]
    return out


_NAMED_IMPORT = [
    re.compile(r"^[ \t]*from[ \t]+([\w.]+)[ \t]+import[ \t]+(?:\(([^)]*)\)|([\w \t,]+))", re.M),
    re.compile(r"\bimport\s+(?:type\s+)?\{([^}]*)\}\s*from\s+['\"]([^'\"]+)['\"]"),
]


def named_imports(text):
    """{name: module stem} for `from a.b import x, y` and `import { x } from './b'`."""
    out = {}
    for m in _NAMED_IMPORT[0].finditer(text):
        stem = m.group(1).rsplit(".", 1)[-1]
        for part in (m.group(2) or m.group(3)).split(","):
            words = part.split()
            if words:
                out[words[-1]] = stem
    for m in _NAMED_IMPORT[1].finditer(text):
        parts = m.group(2).rstrip("/").split("/")
        stem = parts[-2] if len(parts) > 1 and parts[-1].split(".")[0] == "index" else parts[-1].split(".")[0]
        for part in m.group(1).split(","):
            words = part.split()
            if words:
                out[words[-1]] = stem
    return out


def imported_files(here, infos, root):
    graph = map_workspace.build_graph(infos, root)
    out = set()
    for target, importers in graph.items():
        if here in importers:
            if target.endswith("*.go"):
                d = target[:-len("*.go")].rstrip("/")
                out |= {r for r in infos if r.endswith(".go") and posixpath_dir(r) == d}
            else:
                out.add(target)
    return out


def posixpath_dir(rel):
    return rel.rsplit("/", 1)[0] if "/" in rel else ""


def method_owner(qual, sym):
    """The class/struct a method belongs to: `Cls.m` → Cls; Go `func (s *Store) m` → Store."""
    if "." in qual:
        return qual.rsplit(".", 2)[-2]
    m = _GO_RECEIVER.match(sym.strip())
    return m.group(1) if m else ""


_TYPE_SYMBOL = re.compile(r"(?:export\s+)?(?:default\s+)?(?:pub(?:\([^)]*\))?\s+)?(?:abstract\s+|data\s+|sealed\s+)*"
                          r"(?:class|struct|interface|record|trait|enum)\b|type\s+\w+\s+(?:struct|interface)\b")


def shadowed(name, lines, start, end):
    """True when `name` is a parameter or local variable of the code in start..end."""
    n = re.escape(name)
    head = []
    for line in lines[start - 1:end]:
        head.append(line)
        if re.search(r"[:{]\s*(#.*|//.*)?$", line):
            break
    if re.search(rf"[(,]\s*\*{{0,2}}(?:\w+\s+)?{n}\b(?!\s*\()", " ".join(head)):
        return True
    body = "\n".join(lines[start - 1:end])
    return bool(re.search(rf"^\s*{n}\s*(?::[^=\n]+)?=[^=]|\b{n}\s*:=|\b(?:const|let|var|val)\s+{n}\b|"
                          rf"\bfor\s+(?:\w+\s*,\s*)?{n}\s+in\b|\bas\s+{n}\b", body, re.M))


def _unique(cands):
    return cands if len(cands) == 1 else []


PROJECT_MARKERS = ("pyproject.toml", "setup.py", "setup.cfg", "package.json", "go.mod", "Cargo.toml",
                   "pom.xml", "build.gradle", "build.gradle.kts", "composer.json", "Gemfile", "tsconfig.json")


def code_root(path):
    """The folder whose files a read may call into: the git root holding the file, else the
    nearest folder with a project manifest, else the file's own folder."""
    resolved = path.resolve()
    root = map_workspace.project_root(path, fallback=Path.cwd())
    try:
        resolved.relative_to(root.resolve())
        return root.resolve()
    except ValueError:
        pass
    for cand in resolved.parents:
        if any((cand / m).exists() for m in PROJECT_MARKERS):
            return cand
    return resolved.parent


_PROJECT = {}


def project_of(path):
    """(project root, this file relative to it, the map's per-file analysis)."""
    if path in _PROJECT:
        return _PROJECT[path]
    root = code_root(path)
    resolved = path.resolve()
    try:
        here = resolved.relative_to(root).as_posix()
    except ValueError:
        root, here = resolved.parent, resolved.name
    _PROJECT[path] = root, here, map_workspace.scan(root, map_workspace.UNLIMITED_DEPTH)[3]
    return _PROJECT[path]


def project_callers(path, start, end, symbol):
    """Lines naming who calls the definition at start..end: uses in this file and in the
    files that import it, each with its enclosing definition and range."""
    if path.suffix.lower() not in (".py", ".pyw") and path.suffix.lower() not in map_workspace.REGEX_RULES:
        return []
    root, here, infos = project_of(path)
    if here not in infos:
        return []
    quals = [q for q, a, _b, _s in map_workspace.qualified_symbols(infos[here].get("symbols") or [])
             if a == start]
    name = quals[0] if quals else symbol
    graph = map_workspace.build_graph(infos, root)
    found = map_workspace.callers_of(root, infos, graph, here, name, start, end)
    rows, tests = [], {}
    for rel, qual, a, b, ns in found:
        if map_workspace.is_test_path(rel) and not map_workspace.is_test_path(here):
            tests[rel] = tests.get(rel, 0) + len(ns)
            continue
        where = "this file" if rel == here else shown_path(root / rel)
        who = f"{qual} [L{a}-{b}]" if qual else "outside any mapped definition"
        rows.append(f"#   {who} → {where} " + ",".join(f"L{n}" for n in ns[:4])
                    + (f" (+{len(ns) - 4})" if len(ns) > 4 else ""))
    more = len(rows) - CALLERS_MAX
    rows = rows[:CALLERS_MAX] + ([f"#   … +{more} more (`map_workspace.py --refs {name}`)"] if more > 0 else [])
    if tests:
        listed = ", ".join(shown_path(root / r) for r in sorted(tests)[:3])
        rows.append(f"#   tests: {listed}" + (f" +{len(tests) - 3} more" if len(tests) > 3 else ""))
    if not rows:
        return ["# Called by: nobody in this file or its importers (entry point, framework hook, "
                "or a dynamic call: `map_workspace.py --refs` to search everywhere)"]
    return ["# Called by (this file and its importers; check each before changing behaviour):"] + rows


def project_calls(path, lines, start, end, owner=None):
    """Lines naming the project definitions the code in start..end calls, so the agent knows
    what a helper does (signature, range, first docstring line) before it guesses.

    Each call is resolved on evidence only: this file, the receiver's known project type
    (`x = Repo()`, `x: Repo`, `self.repo = Repo()`, a Go method receiver), a module or
    package alias, the files this file imports, or a name defined once in the project."""
    ext = path.suffix.lower()
    if ext in (".py", ".pyw"):
        calls = _python_calls(lines, start, end)
    elif ext in map_workspace.REGEX_RULES:
        calls = None
    else:
        return []
    if calls is None:
        calls = _code_calls(lines, start, end, "py" if ext in (".py", ".pyw") else map_workspace.REGEX_RULES[ext])
    calls = [c for c in dict.fromkeys(calls)
             if c[0] not in CALL_SKIP and not c[0].startswith("__") and len(c[0]) >= 2]
    if not calls:
        return []
    root, here, infos = project_of(path)
    index, types = {}, set()
    for rel, info in infos.items():
        for qual, a, b, sym in map_workspace.qualified_symbols(info.get("symbols") or []):
            base = qual.rsplit(".", 1)[-1]
            index.setdefault(base, []).append((rel, qual, a, b, sym, method_owner(qual, sym)))
            if _TYPE_SYMBOL.match(sym.strip().lstrip(".")):
                types.add(base)
    bound = {v: ty for v, ty in bindings(lines, start, end, ext).items() if ty in types}
    if ext == ".go" and owner is None and 0 < start <= len(lines):
        m = _GO_RECEIVER.match(lines[start - 1])
        owner = m.group(1) if m else None
    text = "\n".join(lines)
    aliases, named = import_aliases(text), named_imports(text)
    here_dir = posixpath_dir(here)
    here_test = map_workspace.is_test_path(here)
    imports = None
    rows, seen, more = [], set(), 0
    for name, kind, recv in calls:
        typed = bound.get(recv) if kind == "attr" else None
        if kind == "attr" and name in BUILTIN_METHODS and not typed:
            continue  # out.append(...): a list method, never guessed
        cands = [c for c in index.get(name, []) if not (c[0] == here and start <= c[2] <= end)
                 and (here_test or not map_workspace.is_test_path(c[0]))]
        if not cands:
            continue
        local = [c for c in cands if c[0] == here]
        pick = []
        if kind == "self":
            if owner:
                local = [c for c in local if c[1].startswith(owner + ".") or c[5] == owner] or local
            pick = _unique(local) or _unique(cands)
        elif kind == "attr":
            if typed:
                pick = _unique([c for c in cands if c[5] == typed])
            elif recv:
                # module.name(...): the receiver names a file this file really imports
                # (`json.dumps` is the standard library unless json.py is imported)
                if imports is None:
                    imports = imported_files(here, infos, root)
                stem = aliases.get(recv.split(".")[-1], recv)
                pick = _unique([c for c in cands if c[0] in imports and (
                    posixpath_stem(c[0]) == stem
                    or (c[0].endswith(".go") and posixpath_dir(c[0]).rsplit("/", 1)[-1] == stem))])
                pick = pick or (_unique(local) if recv not in aliases and recv not in named else [])
            if not pick:
                continue  # obj.name(...) with an unknown type: no guess
        else:
            if shadowed(name, lines, start, end):
                continue  # a parameter or local variable holding a function, not a project def
            pick = _unique(local)
            if not pick and ext == ".go":
                pick = _unique([c for c in cands if c[0].endswith(".go") and posixpath_dir(c[0]) == here_dir])
            if not pick and name in named:
                pick = _unique([c for c in cands if posixpath_stem(c[0]) == named[name]])
            if not pick and len(cands) > 1:
                if imports is None:
                    imports = imported_files(here, infos, root)
                pick = _unique([c for c in cands if c[0] in imports])
            pick = pick or _unique(cands)
        if not pick:
            label = f"{name}: {len(cands)} definitions (`map_workspace.py --find {name}`)"
        else:
            rel, qual, a, b, sym, _ = pick[0]
            sig = map_workspace._RANGE.sub("", sym.strip().lstrip(".")).strip()
            label = f"{qual} → {'this file' if rel == here else shown_path(root / rel)} [L{a}-{b}] {sig}"
        if label in seen:
            continue
        seen.add(label)
        if len(rows) >= CALLS_MAX:
            more += 1
            continue
        rows.append("#   " + (label if len(label) <= 160 else label[:159] + "…"))
    if not rows:
        return []
    rows.insert(0, "# Calls into project code (read the range before assuming what one does):")
    if more:
        rows.append(f"#   … +{more} more")
    return rows


def find_symbol(path, lines, symbol):
    """Return (start_line, end_line) of a symbol, or raise ReadError with suggestions."""
    ext = path.suffix.lower()
    if ext in (".py", ".pyw"):
        found = list(_python_symbols("\n".join(lines) + "\n"))
        if not found:
            # The file does not parse (or has no defs): fall back to indentation.
            found = _python_symbols_by_indent(lines)
            if found:
                APPROX.append("file does not parse; range found by indentation, check its edges")
        exact = [s for s in found if s[0] == symbol]
        if not exact:
            exact = [s for s in found if s[0].split(".")[-1] == symbol]
        if len(exact) == 1:
            _note_members(exact[0][0], found)
            return exact[0][1], exact[0][2]
        if len(exact) > 1:
            names = ", ".join(f"{q} [L{a}-{b}]" for q, a, b in exact[:10])
            raise ReadError(f"symbol '{symbol}' is defined {len(exact)} times: {names}. "
                            "Use a qualified name if they differ, else --start/--end with one range.")
        names = [q for q, _, _ in found]
    elif ext in (".md", ".markdown"):
        pat = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
        for i, line in enumerate(lines):
            m = pat.match(line)
            if m and m.group(2).strip().lower() == symbol.strip().lower():
                level = len(m.group(1))
                end = len(lines)
                for j in range(i + 1, len(lines)):
                    m2 = pat.match(lines[j])
                    if m2 and len(m2.group(1)) <= level:
                        end = j
                        break
                return i + 1, end
        names = [pat.match(l).group(2) for l in lines if pat.match(l)]
    elif ext in map_workspace.REGEX_RULES:
        # Same extractor and ranges as the map, so `--symbol` and `[La-b]` always agree.
        syms = map_workspace.extract_regex("\n".join(lines) + "\n", map_workspace.REGEX_RULES[ext])
        found = map_workspace.qualified_symbols(syms)
        exact = [(q, a, b) for q, a, b, _ in found if q == symbol]
        if not exact:
            exact = [(q, a, b) for q, a, b, _ in found if q.rsplit(".", 1)[-1] == symbol.rsplit(".", 1)[-1]]
        if len(exact) == 1:
            _note_members(exact[0][0], [(q, a, b) for q, a, b, _ in found])
            return exact[0][1], exact[0][2]
        if len(exact) > 1:
            names = ", ".join(f"{q} [L{a}-{b}]" for q, a, b in exact[:10])
            raise ReadError(f"symbol '{symbol}' is defined {len(exact)} times: {names}. "
                            "Use a qualified name if they differ, else --start/--end with one range.")
        names = [q for q, _, _, _ in found]
    else:
        name = re.escape(symbol.split(".")[-1])
        pat = re.compile(rf"^\s*(?:export\s+)?(?:default\s+)?(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?"
                         rf"(?:abstract\s+)?{DECL_WORDS}\s+(?:\([^)]*\)\s*)?{name}\b")
        for i, line in enumerate(lines):
            if pat.match(line):
                end = _brace_end(lines, i) if ext in BRACE_EXTS else i
                return i + 1, end + 1
        names = []
    hint = ""
    if names:
        low = symbol.lower().split(".")[-1]
        close = [n for n in names if low in n.lower()][:8]
        if close:
            hint = f" Did you mean: {', '.join(close)}?"
    raise ReadError(f"symbol '{symbol}' not found in {path}.{hint}")


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #
def render(path, lines, start, end, context, max_lines):
    total = len(lines)
    if total == 0:
        return [f"# {path} — empty file (0 lines)"]
    if start > total:
        raise ReadError(f"--start {start} is past the end of {path} ({total:,} lines)")
    end = min(end, total)
    first = max(1, start - context)
    last = min(total, end + context)
    truncated = False
    if last - first + 1 > max_lines:
        last = first + max_lines - 1
        truncated = True
    width = len(str(last))
    header = (f"# {path} — Showing Lines {first:,}-{last:,} of {total:,} total lines "
              f"(target {start:,}-{end:,}")
    header += f", ±{context} context; ':' = context)" if context else ")"
    rows = [header]
    for n in range(first, last + 1):
        text = lines[n - 1]
        if len(text) > MAX_LINE_CHARS:
            text = text[:MAX_LINE_CHARS] + f" … [+{len(text) - MAX_LINE_CHARS} chars]"
        mark = "|" if start <= n <= end else ":"
        rows.append(f"{n:>{width}} {mark} {text}" if text else f"{n:>{width}} {mark}")
    if truncated:
        if last < end:
            rows.append(f"# … stopped at --max-lines {max_lines}. "
                        f"Continue with: --start {last + 1} --end {end}")
        else:
            rows.append(f"# … trailing context cut at --max-lines {max_lines}; target fully shown.")
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description="Print only the requested lines of a file, numbered.")
    parser.add_argument("--file", required=True, help="File to read")
    parser.add_argument("--start", type=int, help="First target line (1-based)")
    parser.add_argument("--end", type=int, help=f"Last target line (default: start + {DEFAULT_SPAN - 1})")
    parser.add_argument("--symbol", help="Read a class/function/heading by name (e.g. Repo.save)")
    parser.add_argument("--context", type=int, default=DEFAULT_CONTEXT,
                        help=f"Extra lines above/below the target (default {DEFAULT_CONTEXT})")
    parser.add_argument("--max-lines", type=int, default=DEFAULT_MAX_LINES,
                        help=f"Hard cap on printed lines (default {DEFAULT_MAX_LINES})")
    parser.add_argument("--no-calls", action="store_true",
                        help="Do not list the project definitions the shown code calls")
    parser.add_argument("--full", action="store_true",
                        help=f"With --symbol: print a class over {OUTLINE_LINES} lines whole, not as an outline")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except (ValueError, OSError):
            pass

    APPROX.clear()
    MEMBERS.clear()
    _PROJECT.clear()
    path = Path(args.file)
    if not path.is_file():
        out(f"error: '{args.file}' is not a file")
        return 2
    if args.symbol and (args.start is not None or args.end is not None):
        out("error: use either --symbol or --start/--end, not both")
        return 2
    if args.symbol is None and args.start is None:
        out("error: pass --start <line> (with optional --end) or --symbol <name>")
        return 2
    if args.context < 0 or args.max_lines < 1:
        out("error: --context must be >= 0 and --max-lines >= 1")
        return 2
    try:
        lines = load_lines(path)
        if args.symbol:
            start, end = find_symbol(path, lines, args.symbol)
        else:
            start = args.start
            end = args.end if args.end is not None else start + DEFAULT_SPAN - 1
            if start < 1:
                raise ReadError("--start must be >= 1")
            if end < start:
                raise ReadError(f"--end ({end}) must be >= --start ({start})")
        big_class = (args.symbol and not args.full and MEMBERS and end - start + 1 > OUTLINE_LINES
                     and is_type_decl(lines, start, end))
        if big_class:
            qual = MEMBERS[0][0].rsplit(".", 1)[0]
            rows, end = outline(path.as_posix(), lines, qual, start, end, MEMBERS)
        else:
            rows = render(path.as_posix(), lines, start, end, args.context, args.max_lines)
            if not args.no_calls:
                owner = args.symbol.rsplit(".", 1)[0] if args.symbol and "." in args.symbol else None
                rows += project_calls(path, lines, start, min(end, len(lines)), owner)
                if args.symbol and path.suffix.lower() not in (".md", ".markdown"):
                    rows += project_callers(path, start, min(end, len(lines)), args.symbol)
        if APPROX:
            rows[0] += f" ⚠ {APPROX[0]}"
        for row in rows:
            out(row)
        root = map_workspace.project_root(path, fallback=Path.cwd())
        try:
            rel = Path(path).resolve().relative_to(root).as_posix()
        except ValueError:
            rel = Path(path).name
        map_workspace.record_event(root, "read", file=rel, start=start, end=min(end, len(lines)),
                                   total=len(lines))
    except ReadError as exc:
        out(f"error: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

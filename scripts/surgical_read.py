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
        elif i and toks[i - 1].string in ("def", "class"):
            continue
        calls.append((tok.string, kind, recv))
    return calls


def _code_calls(lines, start, end, lang):
    state = map_workspace.LexState()
    calls = []
    for n, line in enumerate(lines, 1):
        if n > end:
            break
        code = line.split("#", 1)[0] if lang == "rb" else "".join(map_workspace.code_chars(line, state, lang))
        if n < start:
            continue
        for m in _CALL_RE.finditer(code):
            kind = "self" if m.group(1) else "attr" if m.group(3) else "plain"
            calls.append((m.group(4), kind, m.group(2) or ""))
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


def project_calls(path, lines, start, end, owner=None):
    """Lines naming the project definitions the code in start..end calls, so the agent knows
    what a helper does (signature, range, first docstring line) before it guesses."""
    ext = path.suffix.lower()
    if ext in (".py", ".pyw"):
        calls = _python_calls(lines, start, end)
    elif ext in map_workspace.REGEX_RULES:
        calls = None
    else:
        return []
    if calls is None:
        calls = _code_calls(lines, start, end, "py" if ext in (".py", ".pyw") else map_workspace.REGEX_RULES[ext])
    order, kinds, recvs = [], {}, {}
    for name, kind, recv in calls:
        if name in CALL_SKIP or name.startswith("__") or len(name) < 2:
            continue
        if kind == "attr" and name in BUILTIN_METHODS:
            continue
        if name not in kinds:
            order.append(name)
        if kinds.get(name) != "plain":
            kinds[name] = kind
        if kind == "attr" and recv:
            recvs.setdefault(name, set()).add(recv)
    if not order:
        return []
    root = map_workspace.project_root(path, fallback=Path.cwd())
    resolved = path.resolve()
    try:
        here = resolved.relative_to(root).as_posix()
    except ValueError:
        root, here = resolved.parent, resolved.name
    infos = map_workspace.scan(root, map_workspace.UNLIMITED_DEPTH)[3]
    index = {}
    for rel, info in infos.items():
        for qual, a, b, sym in map_workspace.qualified_symbols(info.get("symbols") or []):
            index.setdefault(qual.rsplit(".", 1)[-1], []).append((rel, qual, a, b, sym))
    rows, more = [], 0
    for name in order:
        cands = [c for c in index.get(name, []) if not (c[0] == here and start <= c[2] <= end)]
        if not cands:
            continue
        local = [c for c in cands if c[0] == here]
        if kinds[name] == "self" and owner:
            local = [c for c in local if c[1].startswith(owner + ".")] or local
        if kinds[name] == "attr":
            # obj.name(...): the object's type is unknown, so only a definition in this
            # file is shown, and only when it is the only one there. Never a guess.
            pick = local if len(local) == 1 else []
            if not pick:  # module.name(...): the receiver names the defining file
                stems = recvs.get(name, set())
                pick = [c for c in cands if posixpath_stem(c[0]) in stems]
                pick = pick if len(pick) == 1 else []
            if not pick:
                continue
        else:
            pick = local[:1] if len(local) == 1 else cands if len(cands) == 1 else []
        if not pick:
            label = f"{name}: {len(cands)} definitions (`map_workspace.py --find {name}`)"
        else:
            rel, qual, a, b, sym = pick[0]
            sig = map_workspace._RANGE.sub("", sym.strip().lstrip(".")).strip()
            label = f"{qual} → {'this file' if rel == here else shown_path(root / rel)} [L{a}-{b}] {sig}"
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

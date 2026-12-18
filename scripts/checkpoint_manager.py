#!/usr/bin/env python3
"""Cartographer checkpoint manager.

Keeps a durable `.cartographer_state.md` in the project root so an AI agent
never loses track of long tasks, and verifies modified files before finishing.
Uses only the Python standard library. Works on Windows, macOS and Linux.
"""

import argparse
import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import warnings
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import map_workspace  # noqa: E402  (same directory, stdlib only)
import review  # noqa: E402
from map_workspace import git_changed_files  # noqa: E402

try:
    import tomllib  # Python 3.11+
except ImportError:  # pragma: no cover - older Python
    tomllib = None

STATE_FILE = ".cartographer_state.md"
TEMPLATE = Path(__file__).resolve().parent.parent / "assets" / "STATE_TEMPLATE.md"
EMPTY_MARKERS = ("_None yet._", "_Not started._")
SECTIONS = [
    "Objective",
    "Architecture Notes",
    "Completed Steps",
    "Current Active Step",
    "Next Steps",
    "Modified Files",
]
MAX_VISIBLE_DONE = 12  # older completed steps move to "## Archive" (hidden from --status)
LONG_ENTRY = 160  # characters; longer entries trigger a telegraphic-style warning
FALLBACK_TEMPLATE = """# Cartographer State

> Telegraph style: 1 line/entry, no filler. Restore: `checkpoint_manager.py --status`.

- **Created:** {created}
- **Last Updated:** {updated}

## Objective

{objective}

## Architecture Notes

_None yet._

## Completed Steps

_None yet._

## Current Active Step

_Not started._

## Next Steps

_None yet._

## Modified Files

_None yet._
"""


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def out(text):
    try:
        sys.stdout.write(text + "\n")
    except UnicodeEncodeError:
        enc = sys.stdout.encoding or "ascii"
        sys.stdout.write((text + "\n").encode(enc, errors="replace").decode(enc))


def state_path(root):
    return Path(root).resolve() / STATE_FILE


def load_template():
    try:
        return TEMPLATE.read_text(encoding="utf-8")
    except OSError:
        return FALLBACK_TEMPLATE


# --------------------------------------------------------------------------- #
# State parsing
# --------------------------------------------------------------------------- #
def parse_state(text):
    """Split the state file into header text and an ordered dict of sections."""
    header_lines = []
    sections = {}
    current = None
    for line in text.splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m:
            current = m.group(1)
            sections[current] = []
            continue
        if current is None:
            header_lines.append(line)
        else:
            sections[current].append(line)
    for key in sections:
        sections[key] = "\n".join(sections[key]).strip()
    for key in SECTIONS:
        sections.setdefault(key, "")
    return "\n".join(header_lines).rstrip(), sections


def render_state(header, sections):
    header = re.sub(
        r"(- \*\*Last Updated:\*\*).*", lambda m: f"{m.group(1)} {now()}", header
    )
    parts = [header, ""]
    ordered = SECTIONS + [k for k in sections if k not in SECTIONS]
    for key in ordered:
        body = sections.get(key, "").strip() or (
            "_Not started._" if key == "Current Active Step" else "_None yet._"
        )
        parts += [f"## {key}", "", body, ""]
    return "\n".join(parts).rstrip() + "\n"


def items(body):
    """Return bullet items of a section, ignoring empty markers."""
    if not body or body.strip() in EMPTY_MARKERS:
        return []
    result = []
    for line in body.splitlines():
        line = line.strip()
        if line.startswith(("- ", "* ")):
            result.append(line[2:].strip())
        elif line and line not in EMPTY_MARKERS:
            result.append(line)
    return result


def bullets(values):
    return "\n".join(f"- {v}" for v in values)


def split_csv(value):
    return [v.strip() for v in (value or "").split(",") if v.strip()]


def read_state(root):
    path = state_path(root)
    if not path.is_file():
        return None, None, path
    header, sections = parse_state(path.read_text(encoding="utf-8-sig"))
    return header, sections, path


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #
def one_line(value):
    """Telegraph-safe entry: one line, collapsed whitespace, no leading '#' (no fake sections)."""
    if value is None:
        return None
    return re.sub(r"\s+", " ", value).strip().lstrip("#").strip()


def write_atomic(path, text):
    """Write via a temp file + os.replace so a crash never leaves a half-written state file."""
    fd, tmp = tempfile.mkstemp(prefix=".cartographer_state.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def cmd_init(root, objective, force):
    path = state_path(root)
    if path.exists() and not force:
        out(f"error: {path} already exists. Use --status to read it or --force to overwrite.")
        return 1
    ts = now()
    # str.replace, not str.format: objectives and customised templates may contain braces.
    text = (load_template().replace("{created}", ts).replace("{updated}", ts)
            .replace("{objective}", objective))
    write_atomic(path, text)
    out(f"✔ Initialized {path}")
    out(f"  Objective: {objective.strip()}")
    return 0


def cmd_update(root, done, nxt, files, note, active):
    header, sections, path = read_state(root)
    if header is None:
        out(f"error: {path} not found. Run --init \"<objective>\" first.")
        return 1
    ts = datetime.now().strftime("%H:%M")
    changed = []
    notices = []
    for label, value in (("--done", done), ("--next", nxt), ("--active", active), ("--note", note)):
        if value and len(value.strip()) > LONG_ENTRY:
            notices.append(f"⚠ {label} is {len(value.strip())} chars; keep entries telegraphic (≤{LONG_ENTRY}).")

    if done:
        completed = items(sections["Completed Steps"])
        completed.append(f"[{ts}] {done.strip()}")
        if len(completed) > MAX_VISIBLE_DONE:
            overflow = completed[: len(completed) - MAX_VISIBLE_DONE]
            completed = completed[len(completed) - MAX_VISIBLE_DONE:]
            sections["Archive"] = bullets(items(sections.get("Archive", "")) + overflow)
        sections["Completed Steps"] = bullets(completed)
        pending = [n for n in items(sections["Next Steps"]) if n.lower() != done.strip().lower()]
        sections["Next Steps"] = bullets(pending)
        if not active:
            sections["Current Active Step"] = pending[0] if pending else ""
        changed.append("done")

    if nxt:
        new_steps = [s.strip() for s in nxt.split(";") if s.strip()]
        pending = items(sections["Next Steps"])
        for s in new_steps:
            if s not in pending:
                pending.append(s)
        sections["Next Steps"] = bullets(pending)
        if not active and pending:
            sections["Current Active Step"] = pending[0]
        changed.append("next")

    if active:
        sections["Current Active Step"] = active.strip()
        changed.append("active")

    if files:
        current = items(sections["Modified Files"])
        for f in split_csv(files):
            f = f.replace("\\", "/")
            if f not in current:
                current.append(f)
        sections["Modified Files"] = bullets(current)
        changed.append("files")

    if note:
        notes = items(sections["Architecture Notes"])
        notes.append(note.strip())
        sections["Architecture Notes"] = bullets(notes)
        changed.append("note")

    if not changed:
        out("error: nothing to update. Pass --done, --next, --active, --files or --note.")
        return 1

    write_atomic(path, render_state(header, sections))
    out(f"✔ Updated {path.name} ({', '.join(changed)}) at {now()}")
    for w in notices:
        out(w)
    return 0


NOTES_MAX = 40
NOTES_HEAD = ("# Project notes\n\n> Facts an agent needs and the code can't show: flow, invariants, why. "
              "One line each. Edit with `checkpoint_manager.py --learn` / `--forget`.\n\n")


def notes_path(root):
    return Path(root).resolve() / map_workspace.NOTES_FILE


def write_notes(root, notes):
    path = notes_path(root)
    if not notes:
        if path.is_file():
            path.unlink()
        return
    write_atomic(path, NOTES_HEAD + "".join(f"- {n}\n" for n in notes))


def cmd_learn(root, fact):
    if not fact:
        out("error: the note must not be empty")
        return 2
    notes = map_workspace.read_notes(root)
    if any(n.lower() == fact.lower() for n in notes):
        out(f"Already noted: {fact}")
        return 0
    if len(notes) >= NOTES_MAX:
        out(f"error: {len(notes)} notes is the limit. `--forget` one that is outdated or merge two, then retry.")
        return 2
    write_notes(root, notes + [fact])
    out(f"✔ Noted ({len(notes) + 1}/{NOTES_MAX}) in {map_workspace.NOTES_FILE}: {fact}")
    if len(fact) > LONG_ENTRY:
        out(f"⚠ {len(fact)} chars: keep notes under {LONG_ENTRY} (telegraph style, `path:Symbol` over prose).")
    return 0


def cmd_forget(root, text):
    notes = map_workspace.read_notes(root)
    gone = [n for n in notes if text and text.lower() in n.lower()]
    if len(gone) != 1:
        out(f"error: {len(gone)} notes contain `{text}`; give text that matches exactly one."
            + "".join(f"\n  - {n}" for n in gone[:5]))
        return 2
    write_notes(root, [n for n in notes if n is not gone[0]])
    out(f"✔ Forgot: {gone[0]}")
    return 0


_NOTE_PATH = re.compile(r"(?<![\w/.])((?:[\w.-]+/)*[\w-]+\.[A-Za-z]{1,5})(?=[:\s,;)]|$)")


def print_notes(root):
    """Project notes, each one whose file no longer exists marked stale."""
    notes = map_workspace.read_notes(root)
    if not notes:
        return
    base = Path(root).resolve()
    lines = []
    for n in notes:
        gone = [p for p in _NOTE_PATH.findall(n) if "/" in p and not (base / p).exists()]
        lines.append(f"- {n}" + (f"  ⚠ stale? missing: {', '.join(gone)}" if gone else ""))
    out(f"## Project notes ({len(notes)})\n" + "\n".join(lines) + "\n")


def cmd_status(root, full=False):
    header, sections, path = read_state(root)
    print_notes(root)
    if header is None:
        out(f"No {STATE_FILE} found in {path.parent}. Nothing to restore.")
        return 1
    if full or "Archive" not in sections:
        out(path.read_text(encoding="utf-8-sig").rstrip())
        return 0
    archived = len(items(sections["Archive"]))
    visible = {k: v for k, v in sections.items() if k != "Archive"}
    text = render_state(header, visible).rstrip()
    # render_state refreshes the timestamp; show the stored one instead.
    stored = re.search(r"- \*\*Last Updated:\*\*.*", header)
    if stored:
        text = re.sub(r"- \*\*Last Updated:\*\*.*", lambda _m: stored.group(0), text, count=1)
    out(text)
    out(f"\n_(+{archived} older completed steps archived; `--status --full` to show)_")
    return 0


def _pointer(path, lineno, col):
    """Root-cause excerpt: the offending line plus a caret (2 lines max)."""
    if not lineno:
        return ""
    try:
        lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except OSError:
        return ""
    if lineno > len(lines) and lines:
        # "unexpected EOF" (Python <= 3.9) points one line past the end: show the
        # last non-blank line, where the unclosed construct actually is.
        lineno = len(lines)
        while lineno > 1 and not lines[lineno - 1].strip():
            lineno -= 1
        col = len(lines[lineno - 1].rstrip()) + 1  # caret just after the last character
    if not 1 <= lineno <= len(lines):
        return ""
    raw = lines[lineno - 1]
    code = raw.lstrip()
    shift = len(raw) - len(code)
    if len(code) > 120:
        code = code[:120] + "…"
    caret = ""
    if col and col - 1 - shift >= 0 and col - 1 - shift <= len(code):
        caret = "\n        " + " " * (col - 1 - shift) + "^"
    return f"\n        {code}{caret}"

# Syntax-only checkers for languages Python cannot parse itself. Each command only
# parses the file (never executes it) and is used only when the tool is installed.
EXTERNAL_CHECKS = {
    ".js": ("node", ["--check"]),
    ".mjs": ("node", ["--check"]),
    ".cjs": ("node", ["--check"]),
    ".php": ("php", ["-l"]),
    ".rb": ("ruby", ["-c"]),
    ".sh": ("bash", ["-n"]),
    ".bash": ("bash", ["-n"]),
    ".go": ("gofmt", ["-e", "-l"]),
}
EXTERNAL_TIMEOUT = 30
LAW3_FILE_THRESHOLD = 3
VERIFY_CODE_EXTS = {".py", ".pyw"} | set(map_workspace.REGEX_RULES)


def _tool(name):
    path = shutil.which(name)
    if not path:
        return None
    # On Windows, System32\bash.exe is the WSL launcher, not a shell for -n checks.
    if os.name == "nt" and name == "bash" and "system32" in path.lower():
        return None
    return path


def _external_line(output, path):
    for pattern in (re.escape(path.name) + r":(\d+)", r"\bon line (\d+)", r"\bline (\d+)"):
        m = re.search(pattern, output)
        if m:
            return int(m.group(1))
    return None


def _external_message(output, path):
    lines = [x.strip() for x in output.splitlines() if x.strip()]
    for x in lines:
        if x.startswith("SyntaxError:"):
            return x
    for x in lines:
        if "rror" in x:
            return x.replace(str(path), path.name)[:200]
    return (lines[0].replace(str(path), path.name)[:200] if lines else "syntax error")


def external_check(path, ext):
    """Return (status, message) from the language's own parser, or None if unsupported."""
    spec = EXTERNAL_CHECKS.get(ext)
    if spec is None:
        return None
    name, args = spec
    tool = _tool(name)
    if tool is None:
        return "skip", f"{name} not installed; syntax not checked (run the project's checks)"
    try:
        res = subprocess.run([tool] + args + [str(path)], stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, timeout=EXTERNAL_TIMEOUT)
    except subprocess.TimeoutExpired:
        return "skip", f"{name} timed out after {EXTERNAL_TIMEOUT}s"
    except OSError as exc:
        return "skip", f"{name} could not start: {exc}"
    output = (res.stderr + res.stdout).decode("utf-8", errors="replace")
    if res.returncode == 0:
        return "ok", f"{name} syntax OK"
    if ext in (".js", ".mjs", ".cjs") and "Unexpected token '<'" in output:
        return "skip", "looks like JSX; node cannot parse it (run the project's build/lint)"
    if name == "node" and "Cannot use import statement" in output:
        return "skip", "ES module syntax in a CommonJS context; run the project's build/lint"
    lineno = _external_line(output, path)
    col = None
    if name == "node":
        caret = next((x for x in output.splitlines() if x.strip() == "^" or x.rstrip().endswith("^")
                      and set(x.strip()) == {"^"}), None)
        if caret is not None:
            col = caret.index("^") + 1
    where = f" line {lineno}" if lineno else ""
    return "fail", (f"{name} syntax error{where}: {_external_message(output, path)}"
                    + (_pointer(path, lineno, col) if lineno else ""))


def project_checks(root):
    """The map's suggested checks, from root-level manifests only (fast)."""
    infos = {}
    try:
        names = [n for n in os.listdir(root) if (Path(root) / n).is_file()]
    except OSError:
        return []
    for n in names:
        infos[n] = map_workspace.analyze(Path(root) / n, n)
    checks = map_workspace.suggested_checks(Path(root), infos, [])
    return [c for c in checks if "checkpoint_manager.py" not in c]


SURGICAL_MIN_LINES = 120


def _line_count(path):
    try:
        if path.stat().st_size > 8 * 1024 * 1024:
            return 0
        data = path.read_bytes()
    except OSError:
        return 0
    return data.count(b"\n") + (0 if data.endswith(b"\n") or not data else 1)


def compliance_report(root, targets, has_state):
    """One-line summary of which Laws this task followed, plus concrete warnings.

    Built from the local event log (see map_workspace.record_event). Returns [] when
    logging is disabled, so the report never claims something it cannot know.
    """
    if not map_workspace.log_enabled():
        return []
    events = map_workspace.read_task_events(root)
    maps = [e for e in events if e.get("k") == "map"]
    reads = [e for e in events if e.get("k") == "read"]
    impacts = [e for e in maps if e.get("mode") in ("impact", "refs")]
    memory = [e for e in events if e.get("k") == "checkpoint" and e.get("action") in ("init", "update")]
    code = [t for t in targets if Path(t).suffix.lower() in VERIFY_CODE_EXTS]
    read_files = {e.get("file") for e in reads}
    big_unread = []
    for t in code:
        n = _line_count(Path(root) / t)
        if n > SURGICAL_MIN_LINES and t not in read_files:
            big_unread.append(f"{t} ({n:,} lines)")

    parts, warnings = [], []
    if maps:
        modes = {}
        for e in maps:
            modes[e.get("mode", "map")] = modes.get(e.get("mode", "map"), 0) + 1
        parts.append("✔ 1 survey (" + ", ".join(f"{k} ×{v}" for k, v in sorted(modes.items())) + ")")
    else:
        parts.append("✘ 1 survey")
        warnings.append("no map_workspace call this task: next time start with `--query` or `--find`")
    if big_unread:
        parts.append("⚠ 2 surgical")
        warnings.append("no surgical read recorded for: " + ", ".join(big_unread[:3])
                        + (f" (+{len(big_unread) - 3})" if len(big_unread) > 3 else "")
                        + "; files over 120 lines must be read with surgical_read.py")
    elif reads:
        parts.append(f"✔ 2 surgical ({len(reads)} read{'s' if len(reads) != 1 else ''})")
    else:
        parts.append("– 2 surgical (no large file read)")
    parts.append(f"✔ impact ({len(impacts)})" if impacts else "– impact (only for signature/export/name changes)")
    if has_state or memory:
        parts.append("✔ 3 memory")
    elif len(code) >= LAW3_FILE_THRESHOLD:
        parts.append("✘ 3 memory")
        warnings.append(f"{len(code)} code files changed without {STATE_FILE}: "
                        "for long or resumable work use --init / --update")
    else:
        parts.append("– 3 memory (small task)")
    parts.append("✔ 4 verify")
    return ["Laws this task: " + " · ".join(parts)] + [f"  ⚠ {w}" for w in warnings]


def verify_file(path):
    """Return (status, message). status in {'ok', 'fail', 'skip'}."""
    if not path.exists():
        return "skip", "missing (deleted or renamed?)"
    if path.is_dir():
        return "skip", "is a directory"
    ext = path.suffix.lower()
    try:
        if ext in (".py", ".pyw"):
            # Bytes, so CPython honours a UTF-8 BOM and PEP 263 coding cookies itself.
            source = path.read_bytes()
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                compile(ast.parse(source, filename=str(path)), str(path), "exec")
            return "ok", "python syntax OK"
        if ext in (".json", ".ipynb"):
            with path.open("r", encoding="utf-8-sig") as fh:
                json.load(fh)
            return "ok", "valid JSON"
        if ext == ".toml":
            if tomllib is None:
                return "skip", "TOML check needs Python 3.11+"
            with path.open("rb") as fh:
                tomllib.load(fh)
            return "ok", "valid TOML"
        if ext in (".md", ".txt"):
            path.read_text(encoding="utf-8")
            return "ok", "readable UTF-8"
    except SyntaxError as exc:
        return "fail", f"SyntaxError line {exc.lineno}: {exc.msg}" + _pointer(path, exc.lineno, exc.offset)
    except json.JSONDecodeError as exc:
        return "fail", (f"JSON error line {exc.lineno} col {exc.colno}: {exc.msg}"
                        + _pointer(path, exc.lineno, exc.colno))
    except UnicodeDecodeError:
        return "fail", "not valid UTF-8"
    except (OSError, ValueError) as exc:  # includes tomllib.TOMLDecodeError
        prefix = "TOML error: " if ext == ".toml" else ""
        return "fail", f"{prefix}{exc}"
    except RecursionError:
        return "fail", "file too deeply nested to parse"
    external = external_check(path, ext)
    if external is not None:
        return external
    return "skip", "no validator for this type"


# --------------------------------------------------------------------------- #
# Self-review of the diff: what to fix or mention before answering
# --------------------------------------------------------------------------- #
REVIEW_MAX = 10


def added_lines(root, targets):
    """({rel: {line: text}}, new files): lines added or changed vs HEAD; new files count whole."""
    out, new = {}, set()
    tracked = [t for t in targets if (root / t).is_file()]
    diff = map_workspace.run_git(root, ["diff", "-U0", "--no-color", "--no-ext-diff", "--relative",
                                        "HEAD", "--"] + tracked) if tracked else ""
    if diff is None:
        diff = ""
    cur, n = None, 0
    seen = set()
    for line in diff.splitlines():
        if line.startswith("+++ "):
            path = line[4:].strip()
            cur = path[2:] if path.startswith("b/") else None
            if cur:
                seen.add(cur)
                out.setdefault(cur, {})
        elif line.startswith("@@") and cur:
            m = re.search(r"\+(\d+)(?:,(\d+))?", line)
            n = int(m.group(1)) if m else 0
        elif cur and line.startswith("+") and not line.startswith("+++"):
            out[cur][n] = line[1:]
            n += 1
    for t in tracked:  # untracked or no HEAD yet: every line is new
        if t not in seen and map_workspace.run_git(root, ["ls-files", "--error-unmatch", "--", t]) is None:
            text = map_workspace.read_text(root / t) or ""
            out[t] = {i: l for i, l in enumerate(text.splitlines(), 1)}
            new.add(t)
    return out, new


def review_report(root, targets):
    """Red flags in the added lines, callers a signature change left behind, and suggestions
    grounded in the diff. Every line names a file and line, so it can be checked."""
    added, new_files = added_lines(root, targets)
    hits = []
    for rel, rows in added.items():
        if not rows:
            continue
        lines_now = (map_workspace.read_text(root / rel) or "").splitlines()
        is_test = map_workspace.is_test_path(rel)
        for n, text in sorted(rows.items()):
            found = review.check_line(rel, n, text, lines_now, is_test)
            if found:
                hits.append((review.ORDER.index(found[0]), rel, n, text, *found))
    hits.sort(key=lambda h: h[:3])
    flags = [review.format_hit(rel, n, text, cat, msg) for _, rel, n, text, cat, msg in hits]
    counts = {c: sum(h[4] == c for h in hits) for c in review.ORDER}
    todo_count = sum(h[5] == review.TODO_MESSAGE for h in hits)
    code = [t for t in added if Path(t).suffix.lower() in VERIFY_CODE_EXTS and (root / t).is_file()]
    notes, suggestions = [], []
    if code:
        _, _, _, infos, _ = map_workspace.scan(root, map_workspace.UNLIMITED_DEPTH)
        graph = map_workspace.build_graph(infos, root)
        changed = set(targets)
        for rel in code:
            if rel not in infos:
                continue
            syms = map_workspace.qualified_symbols(infos[rel].get("symbols") or [])
            rows = added[rel]
            touched = []
            for qual, a, b, sym in syms:
                hit = [n for n in rows if a <= n <= b]
                if hit and not any(q != qual and q.startswith(qual + ".") and qa <= min(hit) and max(hit) <= qb
                                   for q, qa, qb, _ in syms):
                    touched.append((qual, a, b, sym, a in rows))
            old = None if rel in new_files else map_workspace.run_git(root, ["show", f"HEAD:./{rel}"])
            lines_now = (map_workspace.read_text(root / rel) or "").splitlines()
            for qual, a, b, sym, _ in touched:
                if not old:
                    continue
                name = qual.rsplit(".", 1)[-1]
                decl = re.compile(rf"\b(def|class|function|func|fn|fun|sub|interface|struct|trait|enum|type)"
                                  rf"\s+{re.escape(name)}\b")
                # the declaration line itself, not a decorator above it
                at = next((k for k in range(a, min(b, a + 20) + 1)
                           if k <= len(lines_now) and decl.search(lines_now[k - 1])), a)
                if at not in rows:
                    continue
                head = lines_now[at - 1].strip() if at <= len(lines_now) else ""
                if not decl.search(old) or head in old:
                    continue  # a new symbol, or a def line that only moved: no contract changed
                refs = map_workspace.find_references(root, infos, name)
                users = [(f, ln) for f, hits in refs.items() if f not in changed for ln, _ in hits]
                if not users:
                    continue
                files = sorted({f for f, _ in users})
                where = (", ".join(f"{f}:L{ln}" for f, ln in users[:4]) +
                         (f" (+{len(users) - 4})" if len(users) > 4 else ""))
                if len(files) > 20:
                    where = f"{len(files)} files (`map_workspace.py --refs {qual}`)"
                notes.append(f"  ⚠ `{qual}` [L{at}] signature line changed; uses in unchanged files: {where}. "
                             "Confirm each still matches.")
            if map_workspace.is_test_path(rel):
                continue
            tests = map_workspace.impact_of(rel, graph, infos)[2]
            names = ", ".join(f"`{q}`" for q, *_ in touched[:3]) or f"`{rel}`"
            if not tests:
                suggestions.append(f"  - No test imports `{rel}`: offer a test for {names}.")
            elif not any(t in changed for t in tests):
                suggestions.append(f"  - Tests for `{rel}` unchanged ({map_workspace.short_list(tests, 3)}): "
                                   f"offer a case for the new behaviour of {names}.")
    if todo_count:
        suggestions.append(f"  - {todo_count} new TODO/FIXME: finish them or list them for the user.")
    total = sum(len(r) for r in added.values())
    lines = []
    problems = flags + notes
    if problems:
        found = ", ".join(f"{counts[c]} {c}" for c in review.ORDER if counts[c])
        found += (", " if found else "") + (f"{len(notes)} signature" if notes else "")
        lines.append(f"Review of your diff ({total} added line(s); {found}): fix each ⚠, "
                     "or say in your answer why it stays.")
        lines += problems[:REVIEW_MAX]
        if len(problems) > REVIEW_MAX:
            lines.append(f"  … +{len(problems) - REVIEW_MAX} more")
    else:
        lines.append(f"Review of your diff ({total} added line(s)): no red flags.")
    if suggestions:
        lines.append("Suggestions to offer the user (from this diff; don't do them unasked):")
        lines += suggestions[:3]
    return lines


def cmd_verify(root, extra_files, use_git=True, review=True):
    root_path = Path(root).resolve()
    _, sections, path = read_state(root)
    sources = {}

    def add(target, source):
        target = target.replace("\\", "/")
        if target.startswith("./"):
            target = target[2:]
        if target and target != STATE_FILE:
            sources.setdefault(target, source)

    if sections is not None:
        for t in items(sections["Modified Files"]):
            add(t, "state")
    for t in split_csv(extra_files):
        add(t, "arg")
    git_note = ""
    if use_git:
        try:
            changed = git_changed_files(root_path)
        except ValueError:
            changed = None
        if changed is None:
            git_note = " (git not available: only state/--files checked)"
        else:
            before = len(sources)
            for t in changed:
                add(t, "git")
            git_note = f" (+{len(sources) - before} auto-detected from git)"

    targets = list(sources)
    if not targets:
        out("No files to verify." + git_note)
        out("Record files with --update --files, pass --files, or work inside a git repo.")
        return 0

    counts = {"ok": 0, "fail": 0, "skip": 0}
    icons = {"ok": "✔", "fail": "✘", "skip": "•"}
    out(f"Cartographer verify — {len(targets)} file(s){git_note}")
    for t in targets:
        p = Path(t)
        if not p.is_absolute():
            p = root_path / p
        status, msg = verify_file(p)
        counts[status] += 1
        tag = " [git]" if sources[t] == "git" else ""
        out(f"  {icons[status]} {t}{tag}: {msg}")
    out(f"\nResult: {counts['ok']} ok, {counts['fail']} failed, {counts['skip']} skipped")
    log_root = map_workspace.project_root(root_path, fallback=root_path)
    if counts["fail"]:
        out("✘ Verification FAILED. Fix the first error above first (root cause), then re-run.")
        map_workspace.record_event(log_root, "verify_failed", failed=counts["fail"])
        return 1
    out("✔ Verification passed.")
    if review and use_git and git_note.startswith(" (+"):
        try:
            for line in review_report(root_path, targets):
                out(line)
        except (OSError, ValueError, RecursionError) as exc:  # never let the review break verify
            out(f"Review skipped: {exc}")
    checks = project_checks(root_path)
    if checks:
        out("Next: run the project checks too → " + "; ".join(f"`{c}`" for c in checks))
    has_state = path is not None and path.is_file()
    report = compliance_report(log_root, targets, has_state)
    if report:
        for line in report:
            out(line)
    else:
        code_changed = [t for t in targets if Path(t).suffix.lower() in VERIFY_CODE_EXTS]
        if not has_state and len(code_changed) >= LAW3_FILE_THRESHOLD:
            out(f"Note: {len(code_changed)} code files changed without {STATE_FILE}. "
                "For long or resumable work, record progress (Law 3: --init / --update).")
    map_workspace.record_event(log_root, "verify_passed")  # task boundary for the report
    if has_state:
        out(f"\nAsk the user: keep {STATE_FILE} for future sessions, or delete it (--clean)?")
    return 0


def cmd_clean(root):
    path = state_path(root)
    if not path.is_file():
        out(f"No {STATE_FILE} to remove.")
        return 0
    path.unlink()
    out(f"✔ Removed {path}")
    return 0


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Cartographer: durable task checkpoints and file verification."
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--init", metavar="OBJECTIVE", help="Create .cartographer_state.md")
    mode.add_argument("--update", action="store_true", help="Update progress")
    mode.add_argument("--status", action="store_true", help="Print current state")
    mode.add_argument("--verify", action="store_true", help="Validate modified files")
    mode.add_argument("--clean", action="store_true", help="Delete the state file")
    mode.add_argument("--learn", metavar="FACT",
                      help=f"Add a durable project note to {map_workspace.NOTES_FILE} (flow, invariant, why)")
    mode.add_argument("--forget", metavar="TEXT", help="Remove the one project note containing TEXT")
    parser.add_argument("--full", action="store_true", help="With --status: include archived steps")

    parser.add_argument("--done", help="Step just completed")
    parser.add_argument("--next", help="Next step(s); separate several with ';'")
    parser.add_argument("--active", help="Set the current active step explicitly")
    parser.add_argument("--files", help="Comma-separated file paths")
    parser.add_argument("--no-review", action="store_true",
                        help="With --verify: skip the review of the diff (red flags, callers, suggestions)")
    parser.add_argument("--note", help="Architecture / technical decision note")
    parser.add_argument("--path", default=".", help="Project root (default: .)")
    parser.add_argument("--force", action="store_true", help="Overwrite on --init")
    parser.add_argument(
        "--no-git", action="store_true",
        help="With --verify: do not auto-add files from git status",
    )
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except (ValueError, OSError):
            pass

    root = Path(args.path)
    if not root.is_dir():
        out(f"error: '{args.path}' is not a directory")
        return 2

    for name in ("init", "done", "next", "active", "note", "learn", "forget"):
        setattr(args, name, one_line(getattr(args, name)))
    log_root = map_workspace.project_root(root, fallback=root)
    for action in ("init", "update", "status", "clean"):
        if (args.init is not None) if action == "init" else getattr(args, action):
            map_workspace.record_event(log_root, "checkpoint", action=action)
    if args.init is not None:
        if not args.init:
            out("error: objective must not be empty")
            return 2
        return cmd_init(root, args.init, args.force)
    if args.learn is not None:
        return cmd_learn(root, args.learn)
    if args.forget is not None:
        return cmd_forget(root, args.forget)
    if args.update:
        return cmd_update(root, args.done, args.next, args.files, args.note, args.active)
    if args.status:
        return cmd_status(root, args.full)
    if args.verify:
        return cmd_verify(root, args.files, use_git=not args.no_git, review=not args.no_review)
    if args.clean:
        return cmd_clean(root)
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())

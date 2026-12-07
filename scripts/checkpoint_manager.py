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


def cmd_status(root, full=False):
    header, sections, path = read_state(root)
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


def cmd_verify(root, extra_files, use_git=True):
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
    parser.add_argument("--full", action="store_true", help="With --status: include archived steps")

    parser.add_argument("--done", help="Step just completed")
    parser.add_argument("--next", help="Next step(s); separate several with ';'")
    parser.add_argument("--active", help="Set the current active step explicitly")
    parser.add_argument("--files", help="Comma-separated file paths")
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

    for name in ("init", "done", "next", "active", "note"):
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
    if args.update:
        return cmd_update(root, args.done, args.next, args.files, args.note, args.active)
    if args.status:
        return cmd_status(root, args.full)
    if args.verify:
        return cmd_verify(root, args.files, use_git=not args.no_git)
    if args.clean:
        return cmd_clean(root)
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())

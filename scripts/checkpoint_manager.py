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
import sys
import tempfile
import warnings
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from map_workspace import git_changed_files  # noqa: E402  (same directory, stdlib only)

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
    if counts["fail"]:
        out("✘ Verification FAILED. Fix the first error above first (root cause), then re-run.")
        return 1
    out("✔ Verification passed.")
    if path is not None and path.is_file():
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

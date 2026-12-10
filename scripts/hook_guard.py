#!/usr/bin/env python3
"""Claude Code hook that enforces the Cartographer Laws (installed by
`install_agents.py --enforce`). Reads the hook event JSON on stdin.

PreToolUse (Read | Bash | Edit | Write | MultiEdit | NotebookEdit):
  - Law 2: blocks a whole-file Read (no offset/limit) of a source file over 120 lines,
    and `cat` / `type` / `Get-Content` of one.
  - Law 1: blocks recursive listings (`ls -R`, `find .` without -maxdepth, `tree`,
    `dir /s`, `Get-ChildItem -Recurse`) until map_workspace.py has run in this task.
  - Records the session start so Stop can tell this session's edits from older ones.
Stop:
  - Law 4: if files changed during this session after the last passing
    `checkpoint_manager.py --verify`, asks Claude to verify before finishing.
    Never repeats itself (stop_hook_active) and stays silent outside git repos.

Blocking = exit code 2 with the reason on stderr (Claude Code hooks contract).
Fail-open: any unexpected error exits 0, so a guard bug never blocks real work.
"""

import json
import os
import re
import sys
import time
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS.parent
sys.path.insert(0, str(SCRIPTS))

SURGICAL_LIMIT = 120
SOURCE_EXTS = {
    ".py", ".pyw", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".go", ".rs", ".java", ".kt", ".kts",
    ".cs", ".swift", ".php", ".rb", ".c", ".h", ".cc", ".cpp", ".hpp", ".m", ".scala", ".dart", ".lua",
    ".vue", ".svelte", ".html", ".css", ".scss", ".sql", ".sh",
}
_RECURSIVE_LISTING = [
    (re.compile(r"(^|[;&|]\s*)ls\s+(-\w*R\w*|--recursive)\b"), "ls -R"),
    (re.compile(r"(^|[;&|]\s*)tree(\s|$)"), "tree"),
    (re.compile(r"(^|[;&|]\s*)dir\s+.*?/s\b", re.I), "dir /s"),
    # PowerShell only: in bash `ls -r` means reverse sort, not recursive.
    (re.compile(r"(^|[;&|]\s*)(get-childitem|gci|dir)\b[^|;&]*\s-r(ecurse)?\b", re.I), "Get-ChildItem -Recurse"),
    (re.compile(r"(^|[;&|]\s*)find\s+(\.|/|\.\/\S*|[A-Za-z]:\S*)?(\s|$)(?![^|;&]*-maxdepth\s+[01]\b)"), "find"),
]
_CAT = re.compile(r"""^\s*(cat|type|get-content|gc)\s+(?:-\w+\s+)*(["']?)([^"'|&;<>]+?)\2\s*$""", re.I)


def py():
    return "python" if os.name == "nt" else "python3"


def tool(name):
    return f'{py()} "{(SCRIPTS / name).as_posix()}"'


def block(message):
    sys.stderr.write(message.strip() + "\n")
    sys.exit(2)


def line_count(path):
    try:
        if path.stat().st_size > 16 * 1024 * 1024:
            return 0
        data = path.read_bytes()
    except OSError:
        return 0
    if b"\x00" in data[:8192]:
        return 0  # binary
    return data.count(b"\n") + (0 if data.endswith(b"\n") or not data else 1)


def is_cartographer_file(path):
    try:
        return SKILL_DIR in path.resolve().parents
    except OSError:
        return False


def large_source(path_str, cwd):
    """Return (path, lines) when path is a source file over the surgical limit."""
    p = Path(path_str)
    if not p.is_absolute():
        p = Path(cwd) / p
    if p.suffix.lower() not in SOURCE_EXTS or not p.is_file() or is_cartographer_file(p):
        return None
    n = line_count(p)
    return (p, n) if n > SURGICAL_LIMIT else None


def law2_message(p, n):
    return (f"Cartographer Law 2: {p.name} has {n:,} lines; do not read it whole.\n"
            f"Read only the block you need:\n"
            f"  {tool('map_workspace.py')} --find <Name>   (gives the [La-b] range)\n"
            f"  {tool('surgical_read.py')} --file \"{p.as_posix()}\" --start <A> --end <B>\n"
            f"  {tool('surgical_read.py')} --file \"{p.as_posix()}\" --symbol <Class.method>\n"
            f"or use the Read tool with offset/limit. If the user asked for the whole file,\n"
            f"Read it with offset=1, limit={n} and say so.")


def surveyed(mw, root):
    return any(e.get("k") == "map" for e in mw.read_task_events(root))


def on_pre_tool_use(event, mw):
    cwd = event.get("cwd") or os.getcwd()
    root = mw.project_root(cwd, fallback=cwd)
    sid = event.get("session_id")
    if sid and not any(e.get("k") == "session" and e.get("sid") == sid for e in recent_events(mw, root)):
        mw.record_event(root, "session", sid=sid)
    name = event.get("tool_name")
    inp = event.get("tool_input") or {}
    if name == "Read":
        if inp.get("offset") is not None or inp.get("limit") is not None:
            return
        hit = large_source(inp.get("file_path") or "", cwd)
        if hit:
            block(law2_message(*hit))
    elif name == "Bash":
        command = inp.get("command") or ""
        m = _CAT.match(command)
        if m:
            hit = large_source(m.group(3).strip(), cwd)
            if hit:
                block(law2_message(*hit))
        if not surveyed(mw, root):
            for pattern, label in _RECURSIVE_LISTING:
                if pattern.search(command):
                    block(f"Cartographer Law 1: no recursive listing ({label}) before surveying.\n"
                          f"Start with:\n  {tool('map_workspace.py')} --query \"<task keywords>\"\n"
                          f"  {tool('map_workspace.py')}                      (whole-repo overview)\n"
                          f"After a map exists in this task, targeted find/ls/grep are fine. If the user\n"
                          f"asked for this listing, run the map first, then the listing.")


def recent_events(mw, root):
    """All recent events (not just the current task), for session bookkeeping."""
    try:
        raw = mw._log_file(root).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    cutoff = time.time() - mw.LOG_MAX_AGE_S
    out = []
    for line in raw:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict) and isinstance(e.get("t"), (int, float)) and e["t"] >= cutoff:
            out.append(e)
    return out


def on_stop(event, mw):
    if event.get("stop_hook_active"):
        return  # already continuing because of a stop hook: never loop
    cwd = event.get("cwd") or os.getcwd()
    root = mw.project_root(cwd, fallback=cwd)
    events = recent_events(mw, root)
    sid = event.get("session_id")
    starts = [e["t"] for e in events if e.get("k") == "session" and (not sid or e.get("sid") == sid)]
    if not starts:
        return  # no tool use recorded for this session: nothing this session changed
    since = max([min(starts)] + [e["t"] for e in events if e.get("k") == "verify_passed"])
    try:
        changed = mw.git_changed_files(root)
    except ValueError:
        changed = None
    if not changed:
        return
    fresh = []
    for rel in changed:
        if rel == ".cartographer_state.md":
            continue
        try:
            if (Path(root) / rel).stat().st_mtime > since:
                fresh.append(rel)
        except OSError:
            continue  # deleted files cannot be syntax-checked
    if fresh:
        shown = ", ".join(fresh[:5]) + (f" (+{len(fresh) - 5})" if len(fresh) > 5 else "")
        block(f"Cartographer Law 4: this session changed {len(fresh)} file(s) ({shown}) "
              f"and `--verify` has not passed since.\nRun:\n  {tool('checkpoint_manager.py')} --verify\n"
              f"then the commands it prints after `Next:`. If verification is impossible, say why.")


def main():
    try:
        event = json.loads(sys.stdin.read() or "{}")
        import map_workspace as mw  # deferred: keeps the no-op path fast
    except Exception:
        return 0
    try:
        kind = event.get("hook_event_name")
        if kind == "PreToolUse":
            on_pre_tool_use(event, mw)
        elif kind == "Stop":
            on_stop(event, mw)
    except SystemExit:
        raise
    except Exception:
        return 0  # fail open
    return 0


if __name__ == "__main__":
    sys.exit(main())

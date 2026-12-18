#!/usr/bin/env python3
"""Make every AI coding agent in a project follow Cartographer.

Claude Code reads SKILL.md by itself; other agents only read their own instruction
files. This script writes a short Cartographer rule block into them:

    python3 install_agents.py                    # AGENTS.md + agents this project already uses
    python3 install_agents.py --agents all       # every supported agent
    python3 install_agents.py --agents cursor,copilot
    python3 install_agents.py --dry-run          # show what would change
    python3 install_agents.py --remove           # take it all out again

Safe by design:
- In shared files (AGENTS.md, CLAUDE.md, ...) only the block between
  `<!-- cartographer:start -->` and `<!-- cartographer:end -->` is ever touched.
- Dedicated rule files (Cursor .mdc, Windsurf, Cline) are only overwritten or
  removed when they carry the Cartographer marker; anything else needs --force.
- Re-running is idempotent; BOM and CRLF line endings of existing files are kept.

Standard library only. Works on Windows, macOS and Linux.
"""

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
START = "<!-- cartographer:start -->"
END = "<!-- cartographer:end -->"
OWN_MARK = "managed by cartographer install_agents.py"
BOM = b"\xef\xbb\xbf"

RULES = """## Cartographer: token-saving code navigation

Run `python3 "{skill}/scripts/<tool>.py"` from the project root (Windows: `python`). MUST: a rule
yields only to the user's explicit request (say which). Full rules: `{skill}/SKILL.md`.

1. **Survey first.** NEVER start with `ls -R`, `find`, globs or whole-file reads: run
   `map_workspace.py --query "<task words>"` or `--find Name`. Not in the map ≠ not in the code:
   `--find`/`--refs` before calling anything missing.
2. **Surgical reads.** Files over 120 lines only by range: `surgical_read.py --file F --start A
   --end B` or `--symbol C.m`. Read the full range you edit and its `# Called by` callers.
3. **Impact.** Before changing a signature, export or name: `map_workspace.py --impact F` or
   `--refs Name`; fix EVERY caller.
4. **Plan** before the first edit, ≤3 lines from code you read: where `path:La-b`, why (root
   cause traced to its source), what breaks (callers, tests, edge cases). Unsure: read or run, never guess.
5. **Memory** (more than 5 steps or 3+ files, or after compaction): `checkpoint_manager.py --status`
   first, else `--init`; after each step `--update --done X --next Y`, one telegraphic line.
   Facts a later session needs (flow, invariant, why): `--learn "<1 line>"`, never unasked docs.
6. **Done only after** `checkpoint_manager.py --verify` passes; fix or explain each `⚠` (security,
   slop); run its `Next:` checks. Errors: first root-cause lines only.
7. **Clean, secure code.** Clear names, simplest working code. NEVER comments that repeat the code,
   narrate the change, stand in for code or comment it out. Backend: query parameters, never SQL or
   shell from strings; validate input; authorize every endpoint; secrets from env; bcrypt/argon2.
   Cleanup or hardening: `review.py [path]` first.
8. **Answer short, not shallow:** result, `path:La-b`, root cause and why the fix works, checks,
   failures, risks; drop only padding (recap, pasted code, full logs). End with ≤3 code-grounded suggestions; offer, never do unasked."""

# name -> (relative path, kind, detection paths). kind: "block" = managed block inside a
# shared file; "own" = a dedicated rule file.
AGENTS = {
    "agents": ("AGENTS.md", "block", ()),  # Codex, Cursor, Copilot agent, Aider, Zed, ... (open standard)
    "claude": ("CLAUDE.md", "block", ("CLAUDE.md", ".claude")),
    "cursor": (".cursor/rules/cartographer.mdc", "own", (".cursor", ".cursorrules")),
    "windsurf": (".windsurf/rules/cartographer.md", "own", (".windsurf", ".windsurfrules")),
    "copilot": (".github/copilot-instructions.md", "block", (".github/copilot-instructions.md",)),
    "gemini": ("GEMINI.md", "block", ("GEMINI.md", ".gemini")),
    "cline": (".clinerules/cartographer.md", "own", (".clinerules",)),
}
DEFAULT_ALWAYS = ("agents",)


class InstallError(Exception):
    pass


def say(msg):
    try:
        sys.stdout.write(msg + "\n")
    except UnicodeEncodeError:
        enc = sys.stdout.encoding or "ascii"
        sys.stdout.write((msg + "\n").encode(enc, errors="replace").decode(enc))


def skill_ref(project):
    """Path to the skill as written into rule files: relative when inside the project."""
    try:
        return SKILL_DIR.resolve().relative_to(Path(project).resolve()).as_posix()
    except ValueError:
        return SKILL_DIR.resolve().as_posix()


def rules_text(project):
    return RULES.format(skill=skill_ref(project))


def own_file_text(agent, project):
    body = rules_text(project)
    if agent == "cursor":
        head = ("---\ndescription: Cartographer token-saving code navigation rules\n"
                "globs:\nalwaysApply: true\n---\n")
    elif agent == "windsurf":
        head = "---\ntrigger: always_on\n---\n"
    else:
        head = ""
    return f"{head}<!-- {OWN_MARK} -->\n\n{body}\n"


def read_file(path):
    """Return (text, had_bom, newline) for an existing file."""
    data = path.read_bytes()
    had_bom = data.startswith(BOM)
    if had_bom:
        data = data[len(BOM):]
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise InstallError(f"{path} is not UTF-8; refusing to edit it")
    newline = "\r\n" if "\r\n" in text else "\n"
    return text.replace("\r\n", "\n"), had_bom, newline


def write_file(path, text, had_bom=False, newline="\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    data = text.replace("\n", newline).encode("utf-8")
    if had_bom:
        data = BOM + data
    fd, tmp = tempfile.mkstemp(prefix=".cartographer-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _block_span(text, path):
    s, e = text.find(START), text.find(END)
    if s < 0 and e < 0:
        return None
    if s < 0 or e < 0 or e < s or text.count(START) > 1 or text.count(END) > 1:
        raise InstallError(f"{path} has damaged Cartographer markers; fix or remove them by hand")
    return s, e + len(END)


def plan_block(path, block, remove):
    """Return (action, new_text, bom, newline) for a managed block in a shared file."""
    if not path.exists():
        if remove:
            return "absent", None, False, "\n"
        return "create", block + "\n", False, "\n"
    text, bom, nl = read_file(path)
    span = _block_span(text, path)
    if remove:
        if span is None:
            return "absent", None, bom, nl
        before, after = text[:span[0]].rstrip("\n"), text[span[1]:].lstrip("\n")
        if before and after:
            new = before + "\n\n" + after
        elif before:
            new = before + "\n"
        else:
            new = after
        return ("delete" if not new.strip() else "update"), new, bom, nl
    if span is None:
        # Exactly one blank line between existing content and the block.
        new = (text.rstrip("\n") + "\n\n" if text.strip() else "") + block + "\n"
        return "update", new, bom, nl
    new = text[:span[0]] + block + text[span[1]:]
    return ("unchanged" if new == text else "update"), new, bom, nl


def plan_own(path, text, remove, force):
    if not path.exists():
        return ("absent", None) if remove else ("create", text)
    current, _bom, _nl = read_file(path)
    ours = OWN_MARK in current
    if remove:
        return ("delete", None) if ours else ("skip", "not created by Cartographer")
    if not ours and not force:
        raise InstallError(f"{path} exists and was not created by Cartographer; use --force to replace it")
    return ("unchanged", None) if current == text else ("update", text)


def _prune_empty_dirs(directory, project):
    """Remove now-empty folders (e.g. .cursor/rules, .cursor) up to, not including, the project."""
    d = Path(directory)
    while d != project and project in d.parents:
        try:
            d.rmdir()  # only succeeds when empty
        except OSError:
            return
        d = d.parent


# --------------------------------------------------------------------------- #
# --enforce: Claude Code hooks (scripts/hook_guard.py)
# --------------------------------------------------------------------------- #
SETTINGS_FILE = ".claude/settings.local.json"  # personal: holds this machine's paths
HOOK_SCRIPT = (SKILL_DIR / "scripts" / "hook_guard.py").resolve()
PRE_TOOL_MATCHER = "Read|Bash|Edit|Write|MultiEdit|NotebookEdit"


def _hook_entry(timeout):
    # Exec form (command + args): no shell quoting issues on Windows/PowerShell/bash.
    return {"type": "command", "command": sys.executable, "args": [str(HOOK_SCRIPT)], "timeout": timeout}


def _is_ours(hook):
    text = json.dumps(hook)
    return isinstance(hook, dict) and "hook_guard.py" in text


def _strip_ours(settings):
    """Remove every Cartographer hook; drop groups/events that become empty."""
    hooks = settings.get("hooks")
    if not isinstance(hooks, dict):
        return settings
    for event in list(hooks):
        groups = hooks[event]
        if not isinstance(groups, list):
            continue
        kept = []
        for group in groups:
            if isinstance(group, dict) and isinstance(group.get("hooks"), list):
                inner = [h for h in group["hooks"] if not _is_ours(h)]
                if inner:
                    kept.append({**group, "hooks": inner})
                elif not group["hooks"]:
                    kept.append(group)
            else:
                kept.append(group)
        if kept:
            hooks[event] = kept
        else:
            del hooks[event]
    if not hooks:
        del settings["hooks"]
    return settings


def plan_enforce(project, remove):
    """Return (action, new_text) for .claude/settings.local.json."""
    path = Path(project) / SETTINGS_FILE
    if path.exists():
        try:
            text, _bom, _nl = read_file(path)
            current = json.loads(text) if text.strip() else {}
        except ValueError:
            raise InstallError(f"{path} is not valid JSON; fix it first (Cartographer will not overwrite it)")
        if not isinstance(current, dict):
            raise InstallError(f"{path} does not contain a JSON object")
    else:
        if remove:
            return "absent", None
        text, current = "", {}
    before = json.dumps(current, sort_keys=True)
    settings = _strip_ours(json.loads(json.dumps(current)))
    if not remove:
        hooks = settings.setdefault("hooks", {})
        hooks.setdefault("PreToolUse", []).append({"matcher": PRE_TOOL_MATCHER, "hooks": [_hook_entry(15)]})
        hooks.setdefault("Stop", []).append({"hooks": [_hook_entry(30)]})
    if json.dumps(settings, sort_keys=True) == before:
        return "unchanged", None
    if remove and not settings and path.exists():
        return "delete", None
    return ("update" if path.exists() else "create"), json.dumps(settings, indent=2) + "\n"


def run_enforce(project, remove=False, dry_run=False):
    project = Path(project).resolve()
    path = project / SETTINGS_FILE
    action, new = plan_enforce(project, remove)
    if not dry_run:
        if action in ("create", "update"):
            bom, nl = False, "\n"
            if path.exists():
                _t, bom, nl = read_file(path)
            write_file(path, new, bom, nl)
        elif action == "delete":
            path.unlink()
            _prune_empty_dirs(path.parent, project)
    return ("claude hooks", path, action)


def detect(project):
    found = list(DEFAULT_ALWAYS)
    for name, (_rel, _kind, markers) in AGENTS.items():
        if name not in found and any((project / m).exists() for m in markers):
            found.append(name)
    return found


def parse_agents(value, project):
    if value in (None, "", "auto"):
        return detect(project)
    if value == "all":
        return list(AGENTS)
    names = [v.strip().lower() for v in value.split(",") if v.strip()]
    unknown = [n for n in names if n not in AGENTS]
    if unknown:
        raise InstallError(f"unknown agent(s): {', '.join(unknown)}; choose from {', '.join(AGENTS)}, all")
    return names


def run(project, agents, remove=False, dry_run=False, force=False):
    """Apply (or preview) the changes. Returns list of (agent, path, action)."""
    project = Path(project).resolve()
    block = f"{START}\n{rules_text(project)}\n{END}"
    planned = []
    for name in agents:
        rel, kind, _ = AGENTS[name]
        path = project / rel
        if kind == "block":
            action, new, bom, nl = plan_block(path, block, remove)
            planned.append((name, path, action, new, bom, nl, kind))
        else:
            action, new = plan_own(path, own_file_text(name, project), remove, force)
            planned.append((name, path, action, new, False, "\n", kind))
    results = []
    for name, path, action, new, bom, nl, kind in planned:
        if not dry_run:
            if action in ("create", "update") and new is not None:
                write_file(path, new, bom, nl)
            elif action == "delete":
                path.unlink()
                _prune_empty_dirs(path.parent, project)
        results.append((name, path, action if action != "skip" else f"skipped ({new})"))
    return results


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except (ValueError, OSError):
            pass
    parser = argparse.ArgumentParser(description="Write Cartographer rules for every AI agent in a project.")
    parser.add_argument("--project", default=".", help="Project root (default: current directory)")
    parser.add_argument("--agents", default="auto",
                        help="auto (default), all, or a comma list of: " + ", ".join(AGENTS))
    parser.add_argument("--remove", action="store_true", help="Remove the Cartographer rules again")
    parser.add_argument("--dry-run", action="store_true", help="Show what would change, write nothing")
    parser.add_argument("--force", action="store_true", help="Replace a foreign dedicated rule file")
    parser.add_argument("--enforce", action="store_true",
                        help="Also install Claude Code hooks that block skipped Laws (.claude/settings.local.json)")
    args = parser.parse_args(argv)
    project = Path(args.project)
    if not project.is_dir():
        say(f"error: '{args.project}' is not a directory")
        return 2
    try:
        agents = parse_agents(args.agents, project.resolve())
        if args.enforce:
            plan_enforce(project.resolve(), args.remove)  # validate first: all-or-nothing
        results = run(project, agents, remove=args.remove, dry_run=args.dry_run, force=args.force)
        if args.enforce:
            results.append(run_enforce(project, remove=args.remove, dry_run=args.dry_run))
    except InstallError as exc:
        say(f"error: {exc}")
        say("Nothing was changed.")
        return 1
    except OSError as exc:
        say(f"error: {exc}")
        return 1
    verb = "Would change" if args.dry_run else "Done"
    root = project.resolve()
    for name, path, action in results:
        say(f"  {action:<10} {path.relative_to(root).as_posix():<38} ({name})")
    say(f"{verb}: {sum(1 for r in results if r[2] in ('create', 'update', 'delete'))} file(s).")
    if not args.remove and not args.dry_run:
        ref = skill_ref(root)
        if Path(ref).is_absolute():
            say(f"Rules point to {ref} on this machine. For a team, install the skill inside the "
                "project (e.g. .agents/skills/cartographer) and re-run, so the path is portable.")
        else:
            say(f"Rules point to {ref} (relative): commit these files so teammates' agents follow them too.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

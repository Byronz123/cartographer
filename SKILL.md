---
name: cartographer
description: >-
  Token-saving code navigation for coding agents. Use BEFORE exploring any codebase (new workspace,
  "how does X work", "where is Y", any fix/refactor/feature in unfamiliar code), BEFORE opening a
  source file over 120 lines, BEFORE editing code others import, at the START of any task with more
  than 3 steps or more than one file, AFTER context compaction or when resuming, and BEFORE saying a
  coding task is done. Gives a ranked skeleton map with exact line ranges, line-exact reads,
  telegraphic task memory, and syntax verification.
version: 1.5.0
triggers:
  - new workspace
  - explore project
  - understand codebase
  - where is
  - how does this work
  - read file
  - large file
  - fix bug
  - add feature
  - refactor
  - rename
  - review my changes
  - what depends on
  - long task
  - resume task
  - context compacted
  - save tokens
  - verify changes
---

# Cartographer

Spend context only on code that matters: irrelevant code costs tokens **and** accuracy.
`S=<skill_dir>` = folder of this file. Run `python3 "$S/scripts/<tool>.py"` from the project root
(Windows: `python` or `py -3`; Python 3.9+, nothing to install). The **4 Laws** are mandatory.

## Law 1 — Skeleton Survey First

- **Never** start with `ls -R`, `find`, `tree`, `dir /s`, `Get-ChildItem -Recurse`, `**/*` globs, or
  whole-file reads. Allowed: one non-recursive `ls`, or a file the user named.
- Task known → `map_workspace.py --query "<3-6 identifiers / domain words>"`
  → top 10 files (`--top N`), each with imports/imported-by and only the matching symbols:
  `.def save(db: "Session", retries: int = 3) -> None [L13-18]`.
- Know the name → `map_workspace.py --find <Name|Class.method>` → file + `[La-b]` of each definition.
- Big picture → `map_workspace.py` (entry points, suggested checks, deps, hotspots, tree, skeleton).
- Before changing a shared file, public signature or name → `map_workspace.py --impact <file>`:
  fix every direct importer; note its related tests for Law 4.
- Resuming or reviewing work in progress → `map_workspace.py --changed` (`--changed main` for a branch).
- Repeat calls are fast (incremental cache). `⚠ syntax error` in a skeleton = already broken; report it.

## Law 2 — Surgical Reading Only

- File over **120 lines** → **never** read it whole (no normal read tool, `cat`, `type`, `Get-Content`).
- Read only the block you need, by the map's range or by name:
  `surgical_read.py --file <path> --start <A> --end <B>` · `surgical_read.py --file <path> --symbol Class.method`
- Output: `Showing Lines 115-173 of 1,450 total lines`; target lines `120 | …`, ±5 context `115 : …`.
  Line numbers are exact; edit by them. Need a caller? Map it and read *that* range.

## Law 3 — Telegraphic Breadcrumbs

- Task with more than 3 steps, more than one file, or "continue/resume":
  1. `checkpoint_manager.py --status` first. Resume if it matches; unrelated → ask before `--init --force`.
  2. None → `--init "<objective; done-criteria>"` then `--update --next "A;B;C"`.
  3. After each step: `--update --done "<what>" --next "<next>" --files "a.py,b.ts" [--note "<decision>"]`.
- **Telegraph style:** one line ≤160 chars, no filler, keep identifiers/paths/numbers/decisions.
  `invoice calc → Invoice.total()` · `VAT: Decimal not float (rounding)`
- After compaction or interruption: `--status` **before anything else**; trust it over memory.

## Law 4 — Zero-Error Verification

1. `checkpoint_manager.py --verify` must end `✔ Verification passed`. It checks recorded files, `--files`,
   and git-modified files: Python, JSON/ipynb, TOML, UTF-8 text. On `✘`, fix the **first** error
   (a caret marks the line), then re-run.
2. Run the map's **Suggested checks** and `--impact`'s related tests (tests, linter, `tsc --noEmit`,
   `go build ./...`, `cargo check`). If one cannot run, say so.
3. Terminal errors: use only the **≤5 root-cause lines** (first error, its file:line, the failing
   code). Never paste or re-read full logs; `surgical_read.py` the frame in your code, fix, re-run.
4. `✘` on a git file you never touched → pre-existing; tell the user, do not silently fix it.
5. Ask once: "Keep `.cartographer_state.md` or delete it?" → `--clean` only on a clear yes.

## Quick Reference

| Need | Command |
|---|---|
| Relevant files + line ranges | `map_workspace.py --query "jwt refresh expiry"` |
| Where is X defined | `map_workspace.py --find Invoice.total` |
| Whole-repo overview | `map_workspace.py` (`--path sub/`, `--depth 2`, `--max-chars 25000`) |
| Read lines / a symbol | `surgical_read.py --file F --start A --end B` / `--symbol Name` |
| Who depends on a file | `map_workspace.py --impact F` |
| Work in progress | `map_workspace.py --changed [REF]` |
| Memory | `checkpoint_manager.py --status / --init / --update / --clean` |
| Done? | `checkpoint_manager.py --verify` |

Error messages, worked examples, map tuning and the optional Rust engine (ask the user before
installing it) are in `references/REFERENCE.md`. Read it only when you need it.

Before ending a task: mapped first? No whole reads of files over 120 lines? State updated
telegraphically? `--verify` ✔ plus checks run? Asked about the state file?

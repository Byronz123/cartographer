---
name: cartographer
description: >-
  Token-saving code navigation for coding agents. Use BEFORE exploring any codebase (new workspace,
  "how does X work", "where is Y", any fix/refactor/feature in unfamiliar code), BEFORE opening a
  source file over 120 lines, BEFORE editing code others import, at the START of any long task (more
  than 5 steps or 3+ files), AFTER context compaction or when resuming, and BEFORE saying a
  coding task is done. Gives a ranked skeleton map with exact line ranges, line-exact reads,
  telegraphic task memory, and syntax verification.
version: 1.8.1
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
(Windows: `python` or `py -3`; Python 3.9+, nothing to install). The **4 Laws** are mandatory;
each is scaled to the task, so none is optional "ceremony".

## Law 1 — Skeleton Survey First

- **Never** start with `ls -R`, `find`, `tree`, `dir /s`, `Get-ChildItem -Recurse`, `**/*` globs, or
  whole-file reads. Allowed: one non-recursive `ls`, or a file the user named.
- Task known → `map_workspace.py --query "<3-6 identifiers / domain words>"`
  → top 10 files (`--top N`), each with imports/imported-by and only the matching symbols:
  `.def save(db: "Session", retries: int = 3) -> None [L13-18]`.
- Know the name → `map_workspace.py --find <Name|Class.method>` → file + `[La-b]` of each definition.
  Prefer it over grep for definitions.
- Grep **is** fine *after* the map, for exact strings that are not definitions (error messages,
  config keys, CSS classes, call sites).
- Big picture → `map_workspace.py` (entry points, suggested checks, deps, hotspots, tree, skeleton).
- Resuming or reviewing work in progress → `map_workspace.py --changed` (`--changed main` for a branch).
- `⚠ syntax error` in a skeleton = already broken before you; report it.

**Impact check** — run `map_workspace.py --impact <file>` *before* you change anything other code
relies on: a function/method **signature**, an **exported** name, a **rename/move/delete**, a return
type or shape. Then fix every direct importer it lists. For one function or method, `--refs Name`
(or `--refs Class.method`) lists every line that uses it. Not needed for changes inside a function
body that keep its contract (e.g. a constant, a condition, a message).

## Law 2 — Surgical Reading Only

- File over **120 lines** → **never** read it whole (no normal read tool, `cat`, `type`, `Get-Content`).
- Read only the block you need, by the map's range or by name:
  `surgical_read.py --file <path> --start <A> --end <B>` · `surgical_read.py --file <path> --symbol Class.method`
- Output: `Showing Lines 115-173 of 1,450 total lines`; target lines `120 | …`, ±5 context `115 : …`.
- Under the code: `# Calls into project code` = the project functions it calls, with `[La-b]` and
  signature. Read one before you assume what it does (`--no-calls` to skip).
- A class over 150 lines by `--symbol` → its head, class-level lines and a member list with `[La-b]`;
  then read the member you need (`--symbol Class.method`), or `--full` when you need all of it.
  Line numbers are exact; edit by them. Need a caller? `--find` it and read *that* range.
- Several reads may go in one shell call.
- **Saving tokens never lowers correctness.** The map is a filter, not proof: read the full range
  of anything you edit, and the callers `--impact`/`--refs` list. Not in the map ≠ not in the code:
  `--find`/`--refs`/grep before you conclude something is missing or unused. Unsure → read more.
- **Plan before the first edit** (in your reasoning, ≤3 lines, from code you read, not from memory):
  `where: path:La-b` · `why: root cause` · `breaks: callers/tests to check`. Can't fill one → read more.

## Law 3 — Telegraphic Breadcrumbs (long or resumable work)

- **Required** when the task has **more than 5 steps**, touches **3 or more files**, the user says
  "continue/resume", or the context was compacted. Small edits (1-2 files, few steps) skip it.
  1. `checkpoint_manager.py --status` first. Resume if it matches; unrelated → ask before `--init --force`.
  2. None → `--init "<objective; done-criteria>"` then `--update --next "A;B;C"`.
  3. After each step: `--update --done "<what>" --next "<next>" --files "a.py,b.ts" [--note "<decision>"]`.
- **Telegraph style:** one line ≤160 chars, no filler, keep identifiers/paths/numbers/decisions.
  `invoice calc → Invoice.total()` · `VAT: Decimal not float (rounding)`
- After compaction or interruption: `--status` **before anything else**; trust it over memory.

## Law 4 — Zero-Error Verification (every task that edited files)

1. Run `checkpoint_manager.py --verify` **after every editing task, even if tests already passed**.
   No state file needed: it checks git-modified files (plus `--files` / recorded files) with the
   language's own parser: Python, JSON/ipynb, TOML, JS (`node --check`), PHP (`php -l`),
   Ruby (`ruby -c`), shell (`bash -n`), Go (`gofmt -e`); a missing tool is reported, never faked.
2. It must end `✔ Verification passed`. On `✘`, fix the **first** error (a caret marks the line),
   then re-run. `✘` on a git file you never touched → pre-existing; tell the user, don't silently fix.
   It also prints `Laws this task: ✔ 1 survey · ✔ 2 surgical · – impact · – 3 memory · ✔ 4 verify`
   from a local log of this task's Cartographer calls. Every `✘`/`⚠` line names what was missed;
   fix it now when you can (e.g. re-read a changed file surgically), and mention the rest.
   Its `Review of your diff` lines scan what you added: debugger/console leftovers, swallowed
   errors, focused tests, conflict markers, hard-coded secrets, new TODOs, and changed signatures
   whose callers you did not touch. Fix each `⚠`, or say in your answer why it stays.
3. Then run the commands it prints after `Next:` (the project's tests/lint/build) and any related
   tests from `--impact`. If one cannot run, say so in your answer.
4. Terminal errors: use only the **≤5 root-cause lines** (first error, its file:line, the failing
   code). Never paste or re-read full logs; `surgical_read.py` the frame in your code, fix, re-run.
5. If `.cartographer_state.md` exists, ask once: "Keep it or delete it?" → `--clean` only on a clear yes.

## Reporting — the answer costs tokens too

The answer must hold everything it would hold without this skill; only the padding goes.
Short means no padding, never shallow: the reasoning that makes the answer right stays.
- **Keep:** the direct answer, what changed (`path:La-b`), the root cause and why the change fixes
  it (1-2 lines), decisions and why, `--verify` and check results, anything failed, skipped or
  unverified, risks, and the one question the user must decide.
- **Drop:** restating the task, narrating your steps, pasting code you just edited (cite
  `path:La-b`; a diff only when asked or under ~10 lines), whole logs (≤5 root-cause lines), filler.
- Names, paths, numbers and error text stay exact. Never claim what you did not run or read.
- **Suggest next steps** (≤3, last): from `--verify`'s `Suggestions` lines and what you saw (an
  untested change, callers to check, a TODO, a risky spot). Each names the file/symbol and the
  command or change. Offer them; never do them unasked, never invent ones the code does not show.

## Quick Reference

| Need | Command |
|---|---|
| Relevant files + line ranges | `map_workspace.py --query "jwt refresh expiry"` |
| Where is X defined | `map_workspace.py --find Invoice.total` |
| Whole-repo overview | `map_workspace.py` (`--path sub/`, `--depth 2`, `--max-chars 25000`) |
| Read lines / a symbol | `surgical_read.py --file F --start A --end B` / `--symbol Name` |
| Who depends on a file | `map_workspace.py --impact F` |
| Every use of a function | `map_workspace.py --refs Invoice.total` |
| Work in progress | `map_workspace.py --changed [REF]` |
| Memory (long tasks) | `checkpoint_manager.py --status / --init / --update / --clean` |
| Done? | `checkpoint_manager.py --verify` → then its `Next:` commands |

Error messages, worked examples, map tuning and the optional Rust engine (ask the user before
installing it) are in `references/REFERENCE.md`. Read it only when you need it.

**Final check before you say "done"** — answer each in your head:
1. Did I start with `--query`/`--find` (not `ls -R`/full reads)?
2. Did I read files over 120 lines only surgically?
3. Did I run `--impact` / `--refs` if I changed a signature, export or name?
4. Long task (>5 steps or 3+ files)? Then is the state file up to date?
5. Did `--verify` pass, and did I run its `Next:` checks (or say why not)?
6. If a state file exists, did I ask whether to keep it?
7. Did I write the where/why/breaks plan before editing, from code I actually read?
8. Did I fix or explain every `⚠` in `--verify`'s review?
9. Does my answer keep every fact and the root cause, drop only padding, and end with grounded suggestions?

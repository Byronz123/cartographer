---
name: cartographer
description: >-
  Token-saving code navigation, clean and secure edits. Use BEFORE exploring a codebase or answering
  "where is X" / "how does X work", BEFORE reading a source file over 120 lines, BEFORE writing or
  changing code, for long tasks (more than 5 steps or 3+ files), after compaction or resume, and
  BEFORE saying a coding task is done.
version: 1.9.0
---

# Cartographer

`S` = this folder. From the project root run `python3 "$S/scripts/<tool>.py"` (Windows: `python`).
The 4 Laws are MUST: skip one only as written here, or when the user asks (say which). `--verify`
flags any skipped Law. Details: `$S/references/REFERENCE.md`. Rust engine: ask first.

## 1. Survey first
- NEVER start with `ls -R`, `find`, globs or whole-file reads (one `ls`/named file OK).
  Task → `map_workspace.py --query "<3-6 words>"`; a name → `--find Name`; overview → no flag;
  resume/review → `--changed [main]`. Grep only after the map. `⚠ syntax error` there → report it.
- Not in the map ≠ not in the code: `--find`/`--refs`/grep BEFORE calling anything missing or unused.
- BEFORE changing a signature, export or name: `--impact <file>` or `--refs Name`; fix EVERY caller.

## 2. Surgical reads
- File over **120 lines**: NEVER read whole. `surgical_read.py --file F --start A --end B` or
  `--symbol C.m`; edit by exact line numbers.
- Read the FULL range you edit, plus the `# Calls`/`# Called by` you rely on. Plan first, ≤3
  lines: where `path:La-b` · why (root cause traced to its source) · breaks (callers, tests, edge
  cases: empty, error, races). Gap → read or run more, NEVER guess.

## 3. Memory: **more than 5 steps**, **3 or more files**, resume or compaction
`checkpoint_manager.py --status` FIRST; trust it (unrelated → ask before `--init --force`); else
`--init "<goal; done when>"`. Each step: `--update --done X --next Y --files a,b`.
Facts a later session needs (flow, invariant, why) → `--learn "<1 line>"`, NEVER unasked docs.

## 4. Verify: no "done" without it
`checkpoint_manager.py --verify` after every edit, even if tests already passed. Fix the first `✘`,
re-run; `✘` in a file you never touched → tell the user. Fix or explain EVERY `⚠` (security, slop).
Run its `Next:` checks or say why not.

## Code you write
- Clear names, small functions, simplest working code. Comment only a hidden why: NEVER one that
  repeats code, narrates the change, is a placeholder or dead code.
- Backend: query parameters, NEVER SQL or shell from strings; validate input at the edge; authorize
  every endpoint; secrets from env; TLS on; bcrypt/argon2; `secrets` RNG.
- Cleanup or hardening → `review.py [path]` first.

## Answer: short, not shallow
Keep: the answer, `path:La-b` per change, root cause + why the fix works, check results, anything
failed or unverified, risks, the user's one decision. Drop padding: recap, narration, pasted code,
logs. NEVER claim what you did not run or read. End with ≤3 code-grounded suggestions; offer,
never do unasked.

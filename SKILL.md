---
name: cartographer
description: >-
  Token-saving code navigation. Use BEFORE exploring a codebase or answering "where is X" / "how
  does X work", BEFORE reading a source file over 120 lines, BEFORE changing code others import,
  for long tasks (more than 5 steps or 3+ files), after compaction or resume, and BEFORE saying a
  coding task is done. Ranked map with line ranges, line-exact reads, task memory, verification.
version: 1.8.1
---

# Cartographer

`S` = this folder. From the project root run `python3 "$S/scripts/<tool>.py"` (Windows: `python`).
The 4 Laws are MUST; only the skips written here are allowed. `--verify` flags any skipped Law.
Details: `$S/references/REFERENCE.md`. Ask before installing the Rust engine.

## 1. Survey first
- NEVER start with `ls -R`, `find`, globs or whole-file reads (one `ls` or a named file is OK).
  Task → `map_workspace.py --query "<3-6 words>"`; a name → `--find Name`; overview → no flag;
  resume/review → `--changed [main]`. Grep only after the map. `⚠ syntax error` there → report it.
- Not in the map ≠ not in the code: `--find`/`--refs`/grep BEFORE calling anything missing or unused.
- BEFORE changing a signature, export or name: `--impact <file>` or `--refs Name`; fix EVERY caller.

## 2. Surgical reads
- File over **120 lines**: NEVER read whole. `surgical_read.py --file F --start A --end B` or
  `--symbol C.m`; batch reads; edit by its exact line numbers. Big class → outline, then member.
- Read the FULL range you edit and the `# Calls into project code` you rely on. Plan first, ≤3
  lines: where `path:La-b` · why (root cause) · breaks (callers, tests). Can't fill one → read more.

## 3. Memory: **more than 5 steps**, **3 or more files**, resume or compaction
`checkpoint_manager.py --status` FIRST; trust it over memory (unrelated → ask before `--init
--force`); else `--init "<goal; done when>"`. After EACH step: `--update --done X --next Y --files
a,b [--note why]`, one line ≤160 chars.

## 4. Verify: no "done" without it
`checkpoint_manager.py --verify` after every edit, even if tests already passed. Not done until it
passes: fix the first `✘`, re-run; `✘` in a file you never touched → tell the user. Fix or explain
EVERY `⚠`. Run its `Next:` checks or say why not. Errors: ≤5 root-cause lines. State file left →
ask: keep or `--clean`?

## Answer: short, not shallow
Keep: the answer, `path:La-b` per change, root cause + why the fix works, check results, anything
failed or unverified, risks, the user's one decision. Drop only padding: recap, narration,
pasted code, full logs. Exact names, numbers, errors. NEVER claim what you did not run or read.
End with ≤3 code-grounded suggestions; offer, never do unasked.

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
4 Laws, mandatory, scaled to the task. Details: `$S/references/REFERENCE.md`, only when needed.
Ask the user before installing the optional Rust engine.

## 1. Survey first
- Never start with `ls -R`, `find`, globs or whole-file reads (one plain `ls` or a file the user named is fine). Task → `map_workspace.py --query "<3-6 words>"`;
  a name → `--find Name`; overview → no flag; resume/review → `--changed [main]`. Grep after the map.
  `⚠ syntax error` in the map = broken before you: report it.
- Not in the map ≠ not in the code: `--find`/`--refs`/grep before calling anything missing or unused.
- Before changing a signature, export or name: `--impact <file>` or `--refs Name`; fix every caller.

## 2. Surgical reads
- File over **120 lines** → never whole: `surgical_read.py --file F --start A --end B` or `--symbol C.m`.
  Edit by its exact line numbers; batch reads in one call. Big class → outline; read the member.
- Read the full range you edit and the `# Calls into project code` you rely on. Plan first, ≤3
  lines from code you read: where `path:La-b` · why (root cause) · breaks (callers, tests).

## 3. Memory: **more than 5 steps**, **3 or more files**, resume or compaction
`checkpoint_manager.py --status` first and trust it over memory (unrelated → ask before `--init
--force`); else `--init "<goal; done when>"`. After each step: `--update --done X --next Y --files
a,b [--note why]`. One telegraphic line, ≤160 chars.

## 4. Verify
`checkpoint_manager.py --verify` after every edit, even if tests already passed. It must pass: fix
the first `✘`; `✘` in a file you never touched → tell the user. Fix or explain each `⚠`. Run its
`Next:` checks or say why not. Errors: ≤5 root-cause lines. State file left → ask: keep or `--clean`?

## Answer: short, not shallow
Keep the answer, `path:La-b` per change, root cause and why the fix works, check results, anything
failed or unverified, risks, the one decision the user must make. Drop only padding: recap,
narration, pasted code, full logs. Exact names, numbers, errors; never claim what you did not run.
End with ≤3 suggestions grounded in the code; offer, never do unasked.

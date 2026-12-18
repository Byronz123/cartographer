# Changelog

## Unreleased

### Clean, secure code

- **`--verify` reviews security and AI slop** on the lines you added; **`review.py [path]`** audits existing code with the same rules (tests skipped unless `--tests`; exit 1 on a security hit). Each hit names the file and line.
  - **Security:** SQL built by interpolation or concatenation (Python, JS/TS, Go `Sprintf`, Ruby, PHP); shell commands from strings; `eval`/`exec`/`new Function`; `pickle`, `yaml.load` without SafeLoader, `unserialize`; TLS checks off; JWT signature not checked; passwords with fast hashes; `random`/`Math.random` for secrets; CORS `*`; debug on; unescaped HTML; file paths and URLs from request input; `chmod 777`; `tempfile.mktemp`; secrets in logs; hard-coded keys, tokens, private keys and passwords in URLs (masked).
  - **Slop:** comments that repeat the next line or narrate the change, placeholders ("rest of the code unchanged"), commented-out code, emoji in comments, docstrings that repeat the function name.
  - **Leftovers** as before, plus Go's empty `if err != nil {}`.
  - Precision checked on flask, express, gin, fastapi-template and more-itertools: doc-comment examples, markdown headings and test fixtures no longer raise alarms; this repository audits clean.
- **Project notes for later sessions.** `checkpoint_manager.py --learn "<fact>"` keeps one-line facts the code can't show (request flow, invariants, why) in `.cartographer_notes.md`, at most 40. `--status` prints them and marks a note whose file is gone; `--query` shows the matching ones; `--forget` removes one.
- **Rules.** `SKILL.md` (3,000 characters) and the rules for other agents add: clear names and the simplest working code; never a comment that repeats the code, narrates the change, stands in for code or comments code out; backend basics (query parameters, input validation, authorization on every endpoint, secrets from env, TLS, bcrypt/argon2); `--learn` instead of docs nobody asked for. The plan before an edit names the root cause traced to its source and the edge cases (empty, error, races); unsure → read or run, never guess.

### Sharper context

- **Calls resolved by evidence.** The `# Calls into project code` list follows receiver types (`x = Repo()`, `x: Repo`, `self.repo = Repo()`, `new Repo()`, Go receivers and parameters), real imports and aliases. Declarations, shadowing parameters and test files are never listed. On 540 functions in five projects: ambiguous labels 40 → 7, links into test files 11 → 1.
- **Who calls it, in the same read.** `surgical_read.py --symbol` ends with `# Called by`: each caller in the file and its importers as `function [La-b] → file Lx`, tests folded into one line. `--refs` labels every use with its enclosing function. `--impact` lists only the tests near the file (importing it or one of its importers) and counts the rest.
- **TypeScript generics and ES5 methods map correctly.** A `{}` inside generics (`class Hono<S = {}>`, `Wrap<{ a: string; }>`) no longer ends the block, so the class keeps its range and its methods. `Reply.prototype.send = function` and `res.json = function json` are definitions (`--find Reply.send`). Both engines changed together; Python and Rust agree on fastify, hono and gin.
- **`import json` is the standard library**, not a project's `pkg/json`: the import graph (and `--impact`) only matches standard-library names exactly.
- **Ranking in JavaScript, TypeScript and Go.** The file's own name weighs double, `index.ts`/`__init__.py`/`mod.rs` take their folder's name, `reg-exp` matches `regexp`, `.d.ts`/`.pyi` rank below code, new synonyms (timeout, panic/recover). New eval corpora fastify, hono and gin (69 queries, 17 holdout, CI-gated): top-1 63.8% → 68.1%, top-5 87.0% → 91.3% (holdout top-5 70.6% → 76.5%). Python unchanged at 86.1% / 96.4%.

### Install

- **One command:** `curl -fsSL …/install.sh | sh` (or `install.ps1` on Windows) installs the latest release into `~/.claude/skills`; `--project .` installs into the project and writes its agents' rules. Re-running updates; a folder that is not a Cartographer clone is never overwritten.

## 1.9.0 — Fewer tokens, sharper context, a self-check before every answer

Highlights: all four edit tasks in `benchmarks/token_benchmark.py` now save **88%** together; `SKILL.md` is **71% smaller**; the right symbol shows up in **12 of 12** test queries (was 8 of 12); file ranking is unchanged (top-1 86.1%, top-5 96.4%).

### Smaller maps, same answers

- **`--query` maps cost 25–45% fewer tokens.** In `benchmarks/token_benchmark.py`: 1,708 instead of 2,395 for argparse, 508 instead of 900 for the cookie task. On a 12-query check in `more-itertools` and `tomli`, the symbol you need is listed under its file in 12 of 12 queries, up from 8.
  - Symbols are ranked inside each file. A query word in the symbol's name counts 3× a mention in its signature or docstring; a word that matches most symbols of the file (`iterable` in an iterator library) counts little. Up to 8 symbols per file, in source order; weaker matches become one `… +N weaker match(es)` line.
  - A file scoring under 25% of the best one shows its 3 best symbols. It is never cut to a bare name: on the eval, a right file can score as low as 12% of the top.
  - Data files with no symbols (fixtures, JSON, TOML) that match only on their path share one line instead of taking a code file's slot.
  - No layout or entry points in query output (the full map has them); no `Root:` line when the root is the current folder.
  - The footer says symbol lists are filtered: a name missing there may still exist (`--find`, `--refs`).

### Sharper reads

- **Calls into project code.** Every `surgical_read.py` read ends with the project functions and classes the shown code calls: file, `[La-b]`, signature, first docstring line. The agent sees what a helper does instead of guessing.
  - Calls in strings and comments never count (Python tokenizer; shared lexer elsewhere).
  - `self.x()` resolves inside the class, `module.x()` only to the file named `module`, `obj.x()` only to a single definition in the same file. Built-in type methods (`append`, `map`, …) are never listed. An ambiguous name shows how many definitions exist.
  - Up to 8 lines (about 50–250 tokens), 0.2–0.4 s with the scan cache. `--no-calls` turns it off.
- **Big classes by outline.** `--symbol` on a class over 150 lines prints its head, any class-level code between members, and one line per member with `[La-b]`. Read the member with `--symbol Class.method`, or all of it with `--full`. In the email scenario the reads drop from 4,305 to 2,566 tokens.
- **`--refs` follows package re-exports.** Files importing a package whose `__init__.py`, `index.ts` or `mod.rs` imports the definition count as verified callers.

### A self-check before every answer

- **`--verify` reviews your diff.** After the syntax checks pass, it scans only the lines you added (vs `HEAD`; new files whole).
  - Red flags: debugger and `console.log` leftovers, swallowed errors (bare `except`, empty `catch`), focused tests (`.only`), conflict markers, hard-coded secrets (masked) and new TODO/FIXME comments. Code flags ignore string literals.
  - Changed signatures: a declaration that existed in `HEAD` and changed (decorators skipped) lists its uses in files you did not touch.
  - Up to 3 suggestions grounded in the diff (no test imports a changed file, its tests were not updated, new TODOs), for the agent to offer, never to do unasked.
  - `--no-review` turns it off. It found all 5 problems planted in a test diff and raised no false alarm on this repository's own 300-line diff.

### Shorter, stricter rules

- **`SKILL.md` 9,447 → 2,743 characters (−71%, about 700 tokens per load), every rule kept**, as hard MUST/NEVER/EVERY. Output formats, the quick reference, the `--verify` language list, review details and the final checklist moved to `references/REFERENCE.md`, read only when needed. The non-standard `triggers:` list was dropped (the `description` carries the same triggers). A test keeps `SKILL.md` under 3,000 characters.
- **Rules for other agents 1,697 → 1,452 characters**, the same 7 rules. This is the block `install_agents.py` writes to `AGENTS.md`, `CLAUDE.md`, `GEMINI.md` and the Cursor, Windsurf, Copilot and Cline rules.
- **New rules:**
  - Plan before the first edit, in ≤3 lines from code actually read: where (`path:La-b`), why (root cause), what breaks.
  - The map is a filter, not proof: check a missing name with `--find`/`--refs` before calling it missing or unused; read the full range you edit.
  - Fix or explain every `⚠` from `--verify`.
  - Answers are short, not shallow. Keep the answer, `path:La-b` per change, the root cause and why the fix works, check results, failures, risks. Drop only padding (recap, narration, pasted code, full logs). End with ≤3 suggestions grounded in the code.
- **Strict, never a dead end.** A Law yields only to the user's explicit request, and the agent says which one, so a rule never makes it refuse the user. The enforce hooks name the allowed path: a whole file the user asked for is read with `offset=1, limit=<lines>`; a listing runs after the map.

### Benchmarks

- **Agent benchmark** (`benchmarks/agent_bench/`): measures the agent, not the tools. Claude Code runs headless on 9 real tasks in pinned `more-itertools` and `tomli` checkouts (7 planted bugs, 1 feature, 1 cross-file rename) under `baseline`, `skill`, `rules` and `enforce`.
  - Each run gets a fresh copy and an empty Claude Code config folder, so the user's own skills, plugins and hooks never take part. A hidden test plus the project's whole suite decide whether the task was solved.
  - It records cost, context tokens summed over every API call, turns, whole reads of large files and whether Cartographer was used.
  - `--validate` proves every task offline; `--dry-run` shows the plan; `--report` prints the comparison. Runs need an `ANTHROPIC_API_KEY` (or `--use-login`); no results are published yet.
- **`token_benchmark.py`** has a total row; the email scenario reads `Header`'s outline, then `Header.encode`.

## 1.8.1 — Every caller, better plain-language search

- **`--refs NAME`: every use of a function, class or method.** `--find` says where a name is defined and `--impact` which files depend on a file; `--refs Invoice.total` lists the exact lines that call or use it, before you change its signature.
  - Definitions first, then uses in the defining file and its direct importers (verified by the import graph), then other whole-word matches, indirect importers first.
  - Python uses the tokenizer: names in strings and comments never count. Other languages use the shared lexer, so strings and comments are skipped there too.
  - Other definitions with the same name (overrides, other classes) are labelled `[defines Session.send]`.
  - `Class.method` drops unrelated files that never mention the class, so `sock.send(...)` in an unrelated file does not show up for `HTTPAdapter.send`.
  - Counts as an impact check in the `Laws this task` line.
- **Ranking for plain-language queries.** On a larger eval (137 queries, holdout grown from 9 to 33), top-1 rose from 81.0% to 86.1% and top-5 from 92.7% to 96.4%. Holdout top-1 rose from 54.5% to 66.7%.
  - Word forms count as full matches: `producers` = `producer`, `parsing` = `parser` = `parse`. The stemmer only removes suffixes, so the fast substring pre-filter stays exact.
  - Built-in programming synonyms (`fifo` ↔ `queue`, `compare` ↔ `diff`/`cmp`, `comma separated` → `csv`). A synonym match scores 0.6 of the user's own word and never counts twice.
  - Cost: about 0.1 s more per warm `--query` on a 2,300-file repository.
- **Pinned eval corpus.** `ranking_eval.py --stdlib <CPython Lib/>` uses CPython v3.12.8 in CI, so scores no longer change with the runner's Python (Python 3.15's own stdlib scored 4 points lower). `--verbose` hides holdout misses so tuning cannot see them; `--show-holdout` prints them.
- **Fix:** `requirements.txt` parsing printed a `DeprecationWarning` to stderr on Python 3.13+ (`re.split` got `maxsplit` positionally).
- **Fix:** the `--impact` footnote now lists every language the import graph covers (Java/Kotlin, C#, PHP and Ruby were missing).
- **Docs:** README has a 60-second Quick Start on `psf/requests`, a capability table, a comparison with Aider, Serena and Repomix, and collapsed reference sections. `assets/demo.tape` records the demo GIF with VHS.

## 1.8.0 — Depth, accuracy and enforcement

Every stage was measured on real code: the Python stdlib, 704 JDK 21 files, npm's sources, and a 50,000-file synthetic repository.

- **Ranking:** BM25F with a module-docstring field. On the new 97-query eval set (with a never-tuned holdout), top-1 rose from 80.4% to 90.7%, top-5 from 91.8% to 97.9% and MRR from .859 to .937. Holdout top-5 went from 56% to 100%. CI-gated at top-1 ≥ 85% and top-5 ≥ 95%.
- **JS/TS depth:** class methods (get/set, `#private`, constructors, multi-line headers in class bodies) and arrow functions (exported, nested, single-param), each with signature and range.
- **One shared lexer** for block ends and comment detection.
  - It handles JS regex literals; `</li>` in JSX is not a regex.
  - Braces inside `(...)` no longer end a block. This fixed destructured params, Go `struct{}` params and Java lambdas.
  - No-semicolon JS expressions end where the expression ends.
  - Trailing comment lines are trimmed from ranges.
  - Code samples in Javadoc/comments are no longer reported as declarations (13 false symbols removed on the JDK).
- **Import graph:**
  - Java/Kotlin: FQCN, static and wildcard imports.
  - C#: namespaces.
  - PHP: PSR-4 `use` and `require`.
  - Ruby: `require_relative` and `require`.
  - TS/JS: `tsconfig`/`jsconfig` `paths` + `baseUrl`, nearest config wins, comment-tolerant.
  - Workspace packages are resolved.
  - Output is deterministic across hash seeds (a set-order bug was found and fixed).
- **Enforcement:** `install_agents.py --enforce` installs Claude Code hooks (`hook_guard.py`).
  - Blocked: whole-file reads of large source files, and recursive listings before a map.
  - Stop: finishing without `--verify` after this session's edits is blocked.
  - Loop-safe via `stop_hook_active`; fails open on any internal error.
- **Robustness:**
  - Windows junctions are no longer followed (a loop was mapped 30+ times).
  - Hostile inputs map without crash or stderr: a 400 KB minified line, UTF-16, NUL bytes, 3,000 unclosed braces, 70-deep directories.
  - 50k files: Python 10.7 s, Rust 7.6 s, warm cache 5.8 s, under 210 MB.
- 200 tests, plus parity of both engines on JDK, npm, stdlib and fixtures.

## 1.7.0 — Self-check and every-agent release

- **`Laws this task` line in `--verify`.** It reports, for example, `✔ 1 survey (query ×1) · ✔ 2 surgical (3 reads) · – impact · – 3 memory (small task) · ✔ 4 verify`, with concrete warnings such as "no surgical read recorded for: index.html (1,950 lines)".
  - **Source:** a local per-project event log written by all three tools. Only command kinds, relative paths, line numbers and timestamps are logged; never contents or absolute paths.
  - **Location:** the user cache folder, never the project. Disable it with `CARTOGRAPHER_NO_LOG=1`.
  - **Task scope:** everything since the last passed `--verify` (at most 12 h); failed verifies don't reset it.
  - **Robustness:** a missing, corrupt or unwritable log never breaks a command. The log rotates at 256 KB.
- **`install_agents.py`.** One command writes the Cartographer rules for Codex/Cursor/Copilot/Aider/Zed (`AGENTS.md`), Claude Code (`CLAUDE.md`), Cursor (`.mdc`), Windsurf, GitHub Copilot, Gemini CLI and Cline.
  - **Defaults:** `AGENTS.md` plus only the agents a project already uses; `--agents all` writes every one.
  - **Preview and undo:** `--dry-run` previews; `--remove` restores files byte for byte, keeping BOM and CRLF.
  - **Safety:** only a marked block is touched in shared files, and foreign rule files need `--force`.
  - **All or nothing:** every file is planned before anything is written, so one problem means nothing changes.
  - **Paths:** relative when the skill lives inside the project, and the output says when they are machine-specific.
- 22 new tests (162 total).

## 1.6.0 — Compliance release (from a real agent session)

A real Claude Code session followed Laws 1-2 but skipped Law 3, `--verify` and `--impact`. Every rule is now proportional and every tool earns its call:

- **`--verify` checks more languages with their own parsers:** JS (`node --check`), PHP (`php -l`), Ruby (`ruby -c`), shell (`bash -n`) and Go (`gofmt -e`), each only when installed.
  - These commands parse; they never execute the file.
  - Errors show file, line and a caret.
  - JSX and CommonJS/ESM mismatches are reported as "not checkable", not as false failures.
  - On Windows, the WSL `bash.exe` launcher is ignored.
- **`--verify` prints `Next:`** with the project's own test/lint/build commands (from `package.json`, `pyproject.toml`, `go.mod`, `Cargo.toml`, Makefile, Maven/Gradle/dotnet/…).
  - It also reminds about Law 3 when 3+ code files changed without a state file.
  - It asks about the state file only if one exists.
- **SKILL.md rules are now proportional and explicit:**
  - Law 3 applies to more than 5 steps, 3+ files, resume, or after compaction; small edits skip it.
  - Law 4 runs after every editing task, even if tests already passed.
  - `--impact` is required only for signature/export/name/shape changes.
  - Grep is explicitly fine after the map for non-definition strings.
  - A 6-question final check closes the file.
- **`references/REFERENCE.md`** has a "When each Law applies" table and new error messages.

## 1.5.0 — Language coverage release

- **New languages:** Java, Kotlin, C#, Swift, PHP and Ruby skeletons in both engines.
  - Types, methods/functions with parameters, and constructors.
  - Calls, control flow and abstract/native one-liners are filtered out.
- **Block-end ranges for every regex language.** JS/TS, Go and Rust symbols used to get only `[Lstart]`; now every language gets `[Lstart-end]`.
  - Brace matching skips strings, char literals (and Rust lifetimes), `//`/`/* */`/PHP `#` comments, and multi-line `` ` `` / `"""` strings.
  - Ruby blocks end at the matching `end`.
  - A block can never run into the next declaration at the same or a shallower indentation, which guards against unbalanced code.
- **`--find NAME`** (also `Class.method`) lists every definition, with file and range. Falls back to case-insensitive matching, then suggests similar names.
- **`surgical_read.py --symbol`** now uses the map's own extractor for all languages, so its range always equals the map's.
- **Entry points** for Java/C# `main`, Kotlin `fun main` and Swift `@main`.
- **Test-file detection:** `*Test.java/kt/cs/swift/php` and `*_spec.rb` / `*_test.rb`.
- **Suggested checks** for Maven, Gradle, dotnet, Composer, Bundler and SwiftPM.
- **Fixed:** Rust `impl Parser<'a>` names were cut at the lifetime.
- **Verified:**
  - 19,178 symbols from 704 JDK 21 source files: every range starts on its declaration line.
  - Python and Rust engines are byte-identical on the JDK tree (10,227 lines) and a large Python tree (30,945 lines).

## 1.4.0 — Performance and token-efficiency release

Faster:

- **Incremental scan cache.** Repeat calls (`--query`, `--impact`, `--changed`, map) re-parse only changed files: about 0.8 s instead of 12 s on ~2,500 files.
  - The cache is keyed by size and modification time and stored in the user cache folder, never in the project.
  - Files modified within 2 s before a scan *started* are never cached, so edits made during a scan cannot be cached stale.
  - Corrupt, foreign or outdated caches are ignored, and shallow scans keep deeper entries.
- **Parallel parsing** for cold Python scans: 12.9 s → 3.2 s. Worker processes are used only when `map_workspace.py` itself is the running program, so importing scripts are never re-executed by spawned workers.
- **`os.scandir` walk** collects file signatures from the directory listing. Output is identical to the old `os.walk` (verified by a test).
- **`--query` ranking is 6× faster** thanks to precomputed token bags and a lossless substring pre-filter. Results are identical (verified to top 50).

Fewer tokens:

- **Budget degradation.** When the full map exceeds `--max-chars`, per-file symbols shrink (25 → 12 → 6 → 4 → 3), then the tree compacts. Truncation is the last resort.
  - Same 12k budget: `email` 10 → 28 files covered, `asyncio` 16 → 33, a whole stdlib tree 0 → 40.
- **Test files collapse to one line each** in the full survey map, e.g. `tests/test_api.py — 12 tests: TestApi`. `--query` still shows their symbols.
- Docstrings are trimmed to 60 chars in the survey map; `--query` keeps 80.
- **`SKILL.md` shrank from 12.5k to 5.1k chars** (~1.9k fewer tokens per activation). Rarely needed details moved to `references/REFERENCE.md` (progressive disclosure).

## 1.3.1 — Bug-fix and hardening release

Fixed:

- **UTF-8 BOM files** (common on Windows) were reported as syntax errors by the map and by `--verify`. The BOM is now dropped exactly as CPython does, in both engines and in `surgical_read.py`.
- **`SyntaxWarning` noise** (e.g. invalid escape sequences in scanned files) leaked to stderr. It is now suppressed in the map, `--verify` and `--symbol` lookups.
- **Pathologically nested sources** crashed the whole map with `MemoryError`. Now:
  - Python reports the file as `⚠ too deeply nested to parse`.
  - Rust hands such files to CPython instead of overflowing its stack, and runs with 64 MB worker stacks.
- **`--query` ignored files deeper than 4 directories.** Query mode now searches the whole tree unless `--depth` is given.
- **Newlines in `--note`, `--done` and other entries could inject fake `##` sections** into `.cartographer_state.md`. Entries are now collapsed to one telegraphic line.
- **`--verify` rejected valid Python with a PEP 263 coding cookie.** Sources are now compiled from bytes.
- **`surgical_read.py --max-lines` could print an impossible continue command** (`--start 3 --end 2`).
- **`surgical_read.py --symbol` said "not found" for files with a syntax error.** It now falls back to an indentation-based lookup and marks the result as approximate.
- **Duplicate definitions** (property getter + setter) now get a clear message listing every range.
- **The install tests created `<repo>/bin`.** They now use a temporary directory.

Hardened:

- The state file is written atomically (temp file + `os.replace`) and is read BOM-tolerant.
- Objectives and templates may contain `{braces}`.
- `--depth` must be ≥ 0.
- 14 new regression tests, and the parity fixture now covers BOM, deep-nesting, long-line and warning-emitting files.
- Stress-tested on 2,775 real Python files (37,715 symbols): every reported line range starts at its `def`/`class`/decorator line and matches `surgical_read.py --symbol`.

## 1.3.0

- 4 Laws, plus `--query` relevance ranking.
- Full signatures with `[L…]` line ranges.
- New `surgical_read.py`.
- Telegraphic state with archive.
- Root-cause verify output.
- Token benchmark.

## 1.2.0

- Optional Rust engine with byte-identical output and automatic fallback.
- `--json` output.
- SHA-256-verified installer.
- Release pipeline.

## 1.1.0

- `--impact` and `--changed`.
- Entry points, suggested checks and import hotspots.
- Git-aware `--verify`.
- Test suite and CI.

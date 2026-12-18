# Cartographer Reference

Load this file only when SKILL.md is not enough: an unfamiliar error, map tuning, or the Rust engine.

## Quick reference

| Need | Command |
|---|---|
| Relevant files + line ranges | `map_workspace.py --query "jwt refresh expiry"` (`--top N`, default 10) |
| Where is X defined | `map_workspace.py --find Invoice.total` |
| Whole-repo overview | `map_workspace.py` (`--path sub/`, `--depth 2`, `--max-chars 25000`) |
| Read lines / a symbol | `surgical_read.py --file F --start A --end B` / `--symbol Name` |
| Who depends on a file | `map_workspace.py --impact F` |
| Every use of a function, with its caller | `map_workspace.py --refs Invoice.total` |
| Work in progress | `map_workspace.py --changed [REF]` |
| Memory (long tasks) | `checkpoint_manager.py --status / --init / --update / --clean` |
| Project notes (kept) | `checkpoint_manager.py --learn "<fact>"` / `--forget "<text>"` |
| Audit existing code | `review.py [path] [--only security\|slop\|leftover] [--tests]` |
| Done? | `checkpoint_manager.py --verify` → then its `Next:` commands |

## Reading code: `surgical_read.py`

- Output: `Showing Lines 115-173 of 1,450 total lines`; target lines `120 | …`, ±5 context `115 : …` (`--context N`).
  A read that hits `--max-lines` (default 400) says where to continue. Several reads may go in one shell call.
- **Calls into project code.** Every read ends with the project functions and classes the shown code calls: file, `[La-b]`, signature, first docstring line.
  - Resolved on evidence only: `self.x()` inside the class; `obj.x()` when `obj` has a known project type (`obj = Repo()`, `obj: Repo`, `self.repo = Repo()`, `new Repo()`, a Go receiver or parameter); `module.x()` when that module is really imported (`json.dumps` stays the standard library); a plain `x()` from this file, its Go package, a named import, the files it imports, or a single definition.
  - Never listed: built-in type methods (`append`, `map`, …) on unknown objects, parameters and local variables that hold functions, declarations, and test files (from non-test code). An ambiguous name shows how many definitions exist; `--find` it.
- **Called by** (`--symbol` reads). The callers of what you read: each use in this file and in the files that import it (Go: its package), as the enclosing function with `[La-b]` and the line numbers. Import lines are not calls; test files are folded into one `tests:` line. "Nobody" means an entry point, a framework hook or a dynamic call: `--refs` searches everywhere.
  - `--no-calls` turns both lists off.
- **Big classes.** `--symbol` on a class over 150 lines prints its head, class-level lines and one line per member with `[La-b]`. Read the member with `--symbol Class.method`, or everything with `--full`.

## `--verify` in detail

- **Syntax**, with the language's own parser: Python, JSON/ipynb, TOML, JS (`node --check`), PHP (`php -l`), Ruby (`ruby -c`), shell (`bash -n`), Go (`gofmt -e`). A missing tool is reported, never faked.
- **Review of your diff** (added lines vs `HEAD`; new files whole). `--no-review` turns it off.
  - Same rules as `review.py` (below), on the added lines only, security first.
  - Changed signatures: a declaration that existed in `HEAD` and changed lists its uses in files you did not touch.
  - Suggestions (≤3) grounded in the diff, for the agent to offer: untested file, tests not updated, new TODOs.
- **Laws line**: see below. **Next:** the project's own test, lint and build commands.

## Clean, secure code: `review.py`

One line of evidence per hit; a hit is a lead to read, not a verdict. `review.py [path]` audits existing code (tests skipped unless `--tests`; exit 1 on a security hit). `--verify` runs the same rules on your diff.

- **security:** SQL built by interpolation or concatenation (Python, JS/TS, Go `Sprintf`, Ruby `#{}`, PHP `$var`); shell commands from strings (`shell=True`, `os.system`, `exec` with `${}`, `sh -c`); `eval`/`exec`/`new Function`; `pickle`/`marshal`, `yaml.load` without SafeLoader, PHP `unserialize`; TLS checks off; JWT signature not checked; passwords with fast hashes; `random`/`Math.random` for secrets; CORS `*`; debug on; unescaped HTML; file paths and URLs from request input (path traversal, SSRF); `chmod 777`; `tempfile.mktemp`; secrets in logs; hard-coded keys, tokens, private keys, passwords in URLs (all masked). Code rules skip test files; secret rules never do.
- **slop:** comments that repeat the next line or narrate the change ("Added:", "Now we…"), placeholders ("rest of the code unchanged"), commented-out code, emoji in comments, docstrings that repeat the function name. Indented examples in doc comments and comments next to prose are left alone.
- **leftover:** debuggers, `console.log`, `dbg!`, swallowed errors (bare `except`, empty `catch`, empty `if err != nil {}`), `.only` tests, conflict markers, new TODO/FIXME.

What the rules can't see, the agent checks by reading: authorization on every route, input validation at the edge, error messages that leak internals, rate limits on login and reset.

## Project notes: `--learn`

`.cartographer_notes.md` keeps facts a later session needs and the code can't show: the request flow (`api/routes.py:create_order → services/orders.py:place`), invariants (prices in integer cents), why a strange choice stays. One line each, at most 40; commit it.

- `--status` prints them first and marks a note whose file is gone as `⚠ stale?`.
- `--query` prints the notes that share a word with the query; the full map prints all of them.
- `--forget "<text>"` removes the one note containing the text. Prefer a note to a new doc file or a long comment.

## Before saying "done"

1. Started with `--query`/`--find`, not `ls -R` or whole reads?
2. Files over 120 lines read only surgically?
3. `--impact`/`--refs` run if a signature, export or name changed?
4. Long task: state file up to date?
5. `--verify` passed, every `⚠` fixed or explained (security and slop first), `Next:` checks run (or why not)?
6. Plan written from code actually read; answer keeps the root cause and every failure, ends with grounded suggestions?
7. State file present: asked whether to keep it? Lasting facts saved with `--learn`?

## Map output, section by section

| Section | Use it to |
|---|---|
| **Engine / Budget** | Which engine ran and whether detail was reduced to fit `--max-chars` |
| **Entry Points** | Find where execution starts (`__main__`, `func main`, `bin`, console scripts) |
| **Project Signals** | Find test dirs, config files, and the **Suggested checks** for Law 4 |
| **Dependencies** | Infer framework conventions before opening code |
| **Hotspots** | See the most-imported files; changing them has the widest impact |
| **Tree / Skeleton** | Get symbols with `[L<start>-<end>]` ranges (Python includes decorators) |
| **Test Files** | One line per test file in the full map; `--query` shows their symbols |

The full map degrades gracefully when it does not fit the character budget:

1. First the number of symbols per file goes down: 25 → 12 → 6 → 4 → 3.
2. Next the tree is compacted.
3. Only as a last resort is the output truncated.

A `**Budget:**` line says when this happened. Use `--query` or `--path <subdir>` for full detail.

## Tuning

| Situation | Command |
|---|---|
| Output mentions Budget or truncated | `--query "..."`, `--path ./src/api`, `--depth 2`, or `--max-chars 25000` |
| Monorepo | `--depth 2` first, then one package with `--path` |
| `--query` finds nothing | Use identifiers seen in the full map; English/Indonesian filler words are ignored |
| Force engine (debugging) | `--engine python` or `--engine rust` (both skip the cache) |
| Disable cache | Set `CARTOGRAPHER_NO_CACHE=1` |
| Disable the task log / `Laws this task` line | Set `CARTOGRAPHER_NO_LOG=1` |
| Rules for other agents | `install_agents.py` (`--agents all`, `--dry-run`, `--remove`) |
| Enforce the Laws in Claude Code | `install_agents.py --agents claude --enforce` (hooks; `--remove` to undo) |
| Machine-readable output | `--json` |

**Cache.**

- Analyses are cached per file, keyed by size and modification time.
- Location: `%LOCALAPPDATA%\cartographer\cache` on Windows, `~/.cache/cartographer` elsewhere, or `$CARTOGRAPHER_CACHE_DIR`. Nothing is written into the project.
- Files changed less than 2 s before a scan started are never cached.

## Telegraph style

| Bloated | Telegraphic |
|---|---|
| `I have now successfully finished refactoring the invoice calculation logic` | `invoice calc refactored → Invoice.total()` |
| `We decided that it would be better to use Decimal instead of float` | `VAT: Decimal not float (rounding)` |
| `The next thing to do is to write some tests for the new function` | `test Invoice.total 0%/21% VAT` |

Entries over 160 characters trigger a warning. Only the newest 12 completed steps stay visible. Older steps move to `## Archive`; see them with `--status --full`.

## Worked examples

**A — "Why does login fail with an expired token?"**

1. `map_workspace.py --query "login token expired jwt"` → #1 `auth/jwt.py`: `def decode_token(token: str) -> Claims [L40-71]`.
2. `surgical_read.py --file auth/jwt.py --start 40 --end 71` reads 32 lines instead of 600.
3. Answer. Nothing was edited, so no state file and no verify.

**B — "Rename `get_user` to `fetch_user`"**

1. `--query "get user"` → `app/users.py` (a Hotspot).
2. `--impact app/users.py` → 6 importers, tests in `tests/test_users.py`. `--refs get_user` → the 9 exact call lines.
3. `--init "rename get_user→fetch_user; tests pass"`, then `--update --next "rename def;fix 6 importers;run tests"`.
4. For each importer: `surgical_read.py --symbol <caller>`, edit, then `--update --done ... --files ...`.
5. `--verify` ✔, then `pytest tests/test_users.py`, then the full suite.
6. Ask about the state file.

**C — Resume after compaction:** `--status`, then `map_workspace.py --changed`, then continue at the Current Active Step.

**D — "Review my changes":** `--changed` (or `--changed main`), then surgical reads of the changed symbols, then `--verify` and the suggested checks.

## The `Laws this task` line

`--verify` summarises which Laws the current task followed. It is built from a local event log.

- **What is logged:** one JSON line per Cartographer call: the command kind, relative file paths, line numbers and timestamps. File contents and absolute paths are never logged.
- **Where:** the user cache folder (`…/cartographer/sessions/`), never inside the project.
- **What counts as a task:** everything since the last passed `--verify`, at most 12 hours back.

| Mark | Meaning |
|---|---|
| `✔` | Done this task |
| `⚠ 2 surgical` | A changed file over 120 lines was never read with `surgical_read.py` (maybe read whole) |
| `✘ 1 survey` | No `map_workspace.py` call this task |
| `✘ 3 memory` | 3+ code files changed and no state file |
| `–` | Not needed for this task (impact only for signature/export/name changes) |

## When each Law applies

| Law | Applies to | Skip when |
|---|---|---|
| 1 Survey | Every task that touches unfamiliar code | The user named the exact file and lines |
| Impact check | Changing a signature, export, name, return shape; moving/deleting | Edits inside a function body that keep its contract |
| 2 Surgical | Reading any file over 120 lines | File is 120 lines or shorter |
| 3 Breadcrumbs | More than 5 steps, 3+ files, resume, or after compaction | Small edits (1-2 files, few steps) |
| 4 Verify | Every task that edited files, even if tests already passed | Read-only questions |

## Error messages

| Message | Action |
|---|---|
| `No file matched query` | Rephrase with identifiers from the full map shown below the note |
| `**Budget:** symbols capped ...` | Use `--query` or `--path` for full detail |
| `Output truncated at N chars` | Narrow `--path`, lower `--depth`, or raise `--max-chars` |
| `symbol 'X' not found ... Did you mean` | Use a suggested or qualified name (`Class.method`), or `--start/--end` |
| `symbol 'X' is defined N times` | Use `--start/--end` with one of the listed ranges |
| `range found by indentation` | File has a syntax error; check the edges of the shown block |
| `--start N is past the end` | The file changed; re-run the map |
| `stopped at --max-lines` | Run the printed continue command only if you really need more |
| `... already exists. Use --status` | Run `--status`; resume, or `--force` only with user approval |
| `nothing to update` | Add `--done`, `--next`, `--active`, `--files` or `--note` |
| `⚠ ... keep entries telegraphic` | Shorten future entries |
| `not a git repository ... --changed needs git` | Use `--query` or the full map |
| `**Engine:** python (... rust engine skipped: ...)` | Nothing; output is complete |
| `node not installed; syntax not checked` (or php/ruby/bash/gofmt) | Run the project's own checks; say the syntax check could not run |
| `looks like JSX; node cannot parse it` | Normal for React files; rely on the project's build/lint |
| `Note: N code files changed without .cartographer_state.md` | Long task? Start Law 3 (`--init`); otherwise ignore |
| `Cartographer Law 1/2/4: ...` (blocked by a hook) | Do exactly what the message says, e.g. `--query` first, `surgical_read.py`, or `--verify` |
| `python3: command not found` | Use `python` or `py -3` |

## Optional Rust engine

- `cartographer-core` is about 10× faster on cold scans of very large repositories. Its output is identical to the Python engine.
- It is used automatically when found in `<skill_dir>/bin/`, on `PATH`, or at `$CARTOGRAPHER_CORE`. On any problem, the Python engine takes over.
- Installing it downloads or builds a binary, so **ask the user first**. Suggest it only when maps are slow.

```bash
python3 "<skill_dir>/scripts/install_core.py"                 # prebuilt, SHA-256 verified
python3 "<skill_dir>/scripts/install_core.py" --from-source   # needs cargo
python3 "<skill_dir>/scripts/install_core.py" --check
```

# 🗺️ Cartographer

**Cut AI Agent token usage by 70%+ without sacrificing accuracy.**

[![CI](https://github.com/Byronz123/cartographer/actions/workflows/ci.yml/badge.svg)](https://github.com/Byronz123/cartographer/actions/workflows/ci.yml)
![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue)
![Dependencies: 0](https://img.shields.io/badge/dependencies-0-brightgreen)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

Cartographer is a zero-dependency **Agent Skill** for Claude Code, Cursor, Windsurf, OpenClaw and any CLI agent. Instead of dumping whole files into the context window, your agent:

1. **Skeleton Survey First.** `map_workspace.py --query "invoice vat"` ranks the 10 most relevant files and shows only the matching classes and functions, with full signatures and exact `[L18-23]` line ranges.
2. **Surgical Reading Only.** `surgical_read.py --file app/billing.py --start 18 --end 23` loads those 6 lines, not the whole file.
3. **Telegraphic Breadcrumbs.** A compact `.cartographer_state.md` keeps progress and decisions safe across context compaction, in a few dozen tokens.
4. **Zero-Error Verification.** `checkpoint_manager.py --verify` syntax-checks every changed file with the language's own parser (Python, JSON, TOML, JS, PHP, Ruby, shell, Go), points at the root-cause line, reviews the diff (debugger leftovers, swallowed errors, secrets, new TODOs, changed signatures with untouched callers), suggests next steps grounded in the diff, then lists the project's own test/lint commands to run next.

A clean context window is also a more accurate one: the agent sees the code it needs and no unrelated code to misread.

Pure Python standard library: no `pip install`. CI-tested on Windows, macOS and Linux (Python 3.9, 3.11 and 3.13). An **optional Rust engine** speeds up very large repositories with byte-identical output.

<!-- Demo GIF goes here once recorded: `vhs assets/demo.tape` writes assets/demo.gif -->

---

## 🚀 Quick Start: your first result in 60 seconds

Try it on a real project before wiring it into an agent. This example uses [`requests`](https://github.com/psf/requests); any repository of yours works the same way.

```bash
git clone https://github.com/Byronz123/cartographer ~/.claude/skills/cartographer
git clone --depth 1 https://github.com/psf/requests && cd requests
S=~/.claude/skills/cartographer
```

**1. Ask where a task lives.** Plain words, no file names needed:

```bash
python3 $S/scripts/map_workspace.py --query "retry timeout adapter" --top 3
```

```markdown
### 1. `src/requests/adapters.py` (score 134.2; matched: retry, timeout, adapter)
- imported by: `src/requests/models.py`, `src/requests/sessions.py`, `tests/test_adapters.py`, …
- class HTTPAdapter(BaseAdapter) [L158-748] — The built-in HTTP Adapter for urllib3.
-   .def __init__(pool_connections: int = DEFAULT_POOLSIZE, …, max_retries: int | Retry = DEFAULT_RETRIES, …) [L201-221]
-   .def send(request: PreparedRequest, stream: bool = False, timeout: _t.TimeoutType = None, …) [L634-748]
### 2. `src/requests/exceptions.py` (score 70.9; matched: retry, timeout)
- class Timeout(RequestException) [L82-88] — The request timed out.
- class RetryError(RequestException) [L142-143] — Custom retries logic failed
```

**2. Read only the code you need:**

```bash
python3 $S/scripts/surgical_read.py --file src/requests/adapters.py --symbol HTTPAdapter.__init__
```

**3. Edit something, then verify before you call it done.** It syntax-checks every changed file and prints the project's own test command to run next:

```bash
python3 $S/scripts/checkpoint_manager.py --verify
```

Result: the agent saw the right 21 lines of a 748-line file plus a ranked map. That is **≈1,370 tokens instead of ≈7,000** for the whole file (80% saved), and it also learned which files import the adapter before touching it.

Once it works for you, [install it for your agent](#-install) so the agent does this by itself.

---

## ✨ What You Get

| Capability | What it does | Why it matters |
|---|---|---|
| **Ranked skeleton map** (`--query`) | BM25F search over paths, symbol names, docstrings and imports, with word forms and programming synonyms; shows signatures with exact `[L18-23]` ranges | The agent finds the right file on the first try (86.1% top-1, 96.4% top-5 on a 137-query eval with a 33-query holdout) instead of `ls -R` and guessing |
| **Surgical reads** (`--symbol`, `--start/--end`) | Prints one function, class or Markdown section by name | 80–92% fewer tokens when editing inside medium and large files |
| **Impact check** (`--impact`, `--changed`) | Lists direct and transitive importers, related tests and a risk level | Fewer broken callers the agent never looked at |
| **Every use of a function** (`--refs Invoice.total`) | Lists each line that calls or uses it, split into import-verified and other matches; strings and comments never count | The agent fixes every caller before it changes a signature |
| **Telegraphic memory** (`.cartographer_state.md`) | Objective, progress and decisions in a few dozen tokens | Long tasks survive context compaction and resumes |
| **Zero-error verification** (`--verify`) | Syntax-checks every changed file with the language's own parser, then lists the project's test/lint commands | No more "Done!" with a hidden syntax error |
| **Works in every agent** (`install_agents.py`) | Writes the rules for Claude Code, Cursor, Windsurf, Copilot, Codex, Gemini CLI, Cline | One skill, same behaviour everywhere |
| **Enforcement** (`--enforce`, optional) | Claude Code hooks block whole-file reads of large source files and unverified finishes | Rules can be skipped; hooks cannot |

Languages: Python, JS/TS/JSX/TSX, Go, Rust, Java, Kotlin, C#, Swift, PHP, Ruby, plus Markdown sections.

## 🆚 How It Compares

Cartographer is not the only way to give an agent less, better context. It is the one that is a plain skill: no server, no index to build, no dependencies, and it works inside the agent you already use.

| | Cartographer | Aider repo map | Serena | Repomix |
|---|---|---|---|---|
| Approach | Ranked skeleton + line-exact reads, on demand | Repo map built into Aider's prompt | MCP server with language-server symbol tools | Packs the repository into one file |
| Works in | Any agent that can run a command | Aider only | MCP-capable agents | Any chat (you paste or attach the file) |
| Setup | `git clone`; Python standard library only | Part of Aider | MCP server + language servers | npm package |
| Context cost | Only the ranked files and the lines you read | Map sized to a token budget | Per symbol query | Whole repository (optionally compressed) |
| Task memory and `--verify` | ✅ | — | — | — |
| Best for | Day-to-day agent coding in big repositories | Aider users | Deep, IDE-like symbol navigation and edits | One-shot questions about a whole small repository |

Use Serena if you want full language-server precision and can run a server. Use Repomix to hand a small repository to a chat model in one go. Use Cartographer when an agent works in your codebase every day and you want it to read less and break less.

---

## ⚡ Install

### One-prompt install

Copy this into your AI agent:

```text
Install the cartographer skill from https://github.com/Byronz123/cartographer.
Clone it into my agent skills folder (Claude Code: ~/.claude/skills/cartographer,
Cursor/Windsurf/others: <project>/.agents/skills/cartographer or your agent's skills
directory). Then read SKILL.md and follow the 4 Laws of Cartographer from now on.
```

### One-command install

Installs the latest release; run it again to update. Needs git and Python 3.8+, never sudo.

```bash
# Claude Code (global): ~/.claude/skills/cartographer
curl -fsSL https://raw.githubusercontent.com/Byronz123/cartographer/main/install.sh | sh

# This project, every agent it uses (writes AGENTS.md, .cursor/rules, … as below)
curl -fsSL https://raw.githubusercontent.com/Byronz123/cartographer/main/install.sh | sh -s -- --project .
```

Windows PowerShell:

```powershell
irm https://raw.githubusercontent.com/Byronz123/cartographer/main/install.ps1 | iex
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/Byronz123/cartographer/main/install.ps1))) -Project .
```

Options: `--dir DIR`, `--agents all`, `--enforce`, `--ref v1.10.0` (PowerShell: `-Dir`, `-Agents`, `-Enforce`, `-Ref`). Read the script first if you prefer: [install.sh](install.sh), [install.ps1](install.ps1).

Or with git:

```bash
git clone https://github.com/Byronz123/cartographer ~/.claude/skills/cartographer   # Claude Code (global)
git clone https://github.com/Byronz123/cartographer .agents/skills/cartographer     # any agent (per project)
```

### Other agents (Cursor, Windsurf, Copilot, Codex, Gemini CLI, Cline)

Claude Code reads `SKILL.md` by itself. Other agents only read their own instruction files. One command writes the Cartographer rules into all of them:

```bash
python3 .agents/skills/cartographer/scripts/install_agents.py              # AGENTS.md + agents this project uses
python3 .agents/skills/cartographer/scripts/install_agents.py --agents all # every supported agent
python3 .agents/skills/cartographer/scripts/install_agents.py --dry-run    # preview, write nothing
python3 .agents/skills/cartographer/scripts/install_agents.py --remove     # undo, byte-exact
```

| Agent | File written |
|---|---|
| Codex, Cursor, Copilot agent, Aider, Zed, … (open standard) | `AGENTS.md` |
| Claude Code | `CLAUDE.md` |
| Cursor | `.cursor/rules/cartographer.mdc` (`alwaysApply: true`) |
| Windsurf | `.windsurf/rules/cartographer.md` (`trigger: always_on`) |
| GitHub Copilot | `.github/copilot-instructions.md` |
| Gemini CLI | `GEMINI.md` |
| Cline | `.clinerules/cartographer.md` |

How it keeps your files safe:

- In shared files, only a marked `<!-- cartographer:start/end -->` block is touched.
- Your own rule files are never overwritten without `--force`.
- Reruns are idempotent; BOM and CRLF line endings are kept.
- If any file can't be handled safely, nothing is changed.
- Install the skill inside the project (`.agents/skills/cartographer`) so the paths in these files are relative and can be committed for the whole team.

### Enforce the Laws in Claude Code (optional)

Rules can be skipped; hooks cannot. `--enforce` adds [Claude Code hooks](https://code.claude.com/docs/en/hooks) to `.claude/settings.local.json`. That file is personal and uncommitted, because it contains this machine's Python path.

```bash
python3 .agents/skills/cartographer/scripts/install_agents.py --agents claude --enforce
python3 .agents/skills/cartographer/scripts/install_agents.py --agents claude --enforce --remove
```

| Blocked | Message points the agent to | Never blocked |
|---|---|---|
| Whole-file `Read` / `cat` of a **source** file over 120 lines | `--find` + `surgical_read.py` | Reads with offset/limit, docs, data, the skill's own files |
| `ls -R`, `find .`, `tree`, `dir /s`, `Get-ChildItem -Recurse` **before any map this task** | `--query` / full map | Anything after a map exists; `ls -r`, `find src -name x`, piped commands |
| Finishing after this session's edits without a passing `--verify` | `checkpoint_manager.py --verify` | Pre-existing changes, non-git projects, repeated stops |

How the hooks stay safe:

- Any internal error lets the tool run (fail-open).
- Your other settings and hooks are kept.
- `--remove` restores the previous settings.

---

## 📊 Token Usage & Accuracy: Before vs After

Measured with [`benchmarks/token_benchmark.py`](benchmarks/token_benchmark.py) on real code (the Python 3.12 standard library and this repository). The task is the same on both sides:

- **Before:** the agent opens only the file(s) containing the target, in full. This assumes no wasted exploration, which flatters the baseline.
- **After:** one `--query` map plus one `surgical_read.py --symbol` per target (for the big `Header` class: its outline, then `Header.encode`).

Tokens ≈ characters ÷ 4 on both sides.

| Scenario | Before: whole files | After: Cartographer | Saved | Target in top 10 |
|---|---|---|---|---|
| Edit HTTP cookie expiry parsing (`http/cookiejar.py`) | 19,575 | 1,242 | **94%** | ✅ |
| Fix argparse help formatting (`argparse.py`) | 28,576 | 2,872 | **90%** | ✅ |
| Edit email header folding (2 files in `email/`) | 35,052 | 4,191 | **88%** | ✅ |
| Fix JSON decoding of NaN (small `json/decoder.py`) | 3,396 | 1,666 | **51%** | ✅ |
| **All 4 edit tasks together** | 86,601 | 9,971 | **88%** | |
| First look at the `email` package (all source vs map) | 98,522 | 2,441 | **98%** | n/a |
| First look at this repository (all source vs map) | 123,556 | 2,484 | **98%** | n/a |

**Take-aways.**

- Savings grow with file size: 88–94% when editing inside medium and large files, 88% over all four edit tasks, and 98% for first-look exploration. Reads include the `# Calls into project code` list.
- The small JSON file saves 51%: the function that has to change is a quarter of the file, and it is read whole. Cartographer never trims code the agent needs to see.
- Small files save less; SKILL.md allows reading files of 120 lines or fewer normally.
- Accuracy: in every scenario the file that had to change was ranked in the top 10. In a stress test on 2,775 real Python files (37,715 symbols), every reported `[L…]` range started on its `def`/`class`/decorator line.
- The exploration rows compare against reading every source file. The map is a capped overview (`--max-chars 12000`), not a full copy. When a repository is too big for the budget, the map reduces per-file detail (25 → 3 symbols) instead of dropping files.
- The skill itself is cheap to load: `SKILL.md` is under 3,000 characters (about 700 tokens; a test keeps it there). Details live in `references/REFERENCE.md`, which the agent reads only when needed.

**Ranking accuracy.** [`benchmarks/ranking_eval.py`](benchmarks/ranking_eval.py) checks 137 queries: "named" ones mention a module, "concept" ones only describe the task, and "holdout" ones were never used for tuning (their misses are hidden from `--verbose`). The corpus is pinned to CPython v3.12.8's `Lib/` (`--stdlib`), so scores do not drift with your Python version. CI fails if top-1 drops below 85% or top-5 below 95%.

| Query kind | top-1 | top-5 |
|---|---|---|
| Named (72) | 98.6% | 100% |
| Concept (32) | 78.1% | 93.8% |
| Holdout (33) | 66.7% | 90.9% |
| **All (137)** | **86.1%** | **96.4%** |

Version 1.8.0 scored 81.0% top-1 and 92.7% top-5 on the same 137 queries (holdout: 54.5% / 84.8%). Word forms (`producers` = `producer`) now count as full matches, and a small built-in table of programming synonyms (`fifo` ↔ `queue`, `comma separated` → `csv`) bridges plain-language queries to code names.

**Other languages.** 69 more queries run on three backend projects at pinned tags: fastify v5.12.10 (JavaScript), hono v5.0.3 (TypeScript) and gin v1.12.0 (Go). They were written before the first measurement; 17 are holdout. CI fails below 65% top-1 or 85% top-5.

| Project | top-1 | top-5 |
|---|---|---|
| fastify (21) | 57.1% | 81.0% |
| hono (24) | 70.8% | 91.7% |
| gin (24) | 75.0% | 100% |
| **All (69)** | **68.1%** | **91.3%** |

Before the 1.10 changes these were 63.8% / 87.0% (holdout 35.3% / 70.6%, now 35.3% / 76.5%). They came from path terms (file names weigh double, `index.ts` takes its folder's name, `reg-exp` matches `regexp`, `.d.ts` ranks below its code) and from symbols the map used to miss: TypeScript classes with `{}` in their generics, and ES5 methods like `Reply.prototype.send = function`. Those symbols cost one fastify query its first place and gained two top-5 hits. Plain-language queries in these languages remain the weakest spot.

**Speed** (≈2,500 Python files, Windows, `--depth 3`):

| | Cold, first call | Repeat calls (`--query`, `--impact`, `--changed`, map) |
|---|---|---|
| Python engine | ~3.2 s (parallel parsing) | **~0.8 s** (incremental cache: only changed files are re-parsed) |
| With the optional Rust engine | ~2.5 s | **~0.8 s** |

At scale (synthetic 50,000-file repository): the Python engine takes 10.7 s cold and Rust 7.6 s; a warm cache takes 5.8 s. Peak memory stays under 210 MB.

The cache lives in your user cache folder, never in the project. Files edited less than 2 s before a scan are never cached. Set `CARTOGRAPHER_NO_CACHE=1` to disable it.

| Behaviour | Without Cartographer | With Cartographer |
|---|---|---|
| Finding the right file | `ls -R`, `find`, opening files to guess | `--query` ranking (BM25F over paths, symbols, docstrings, imports, with word forms and synonyms) |
| Reading code | Whole file into context | Exact lines `[L18-23]` ± 5 context |
| Editing a shared file | Breaks callers it never saw | `--impact` lists importers, related tests and a risk level; `--refs` lists every call line |
| Long tasks | Forgets decisions after compaction | `--status` restores objective, progress and next steps in a few lines |
| Finishing | "Done!" with a hidden syntax error | `--verify` (state + `git status`) with caret at the failing line |

---

## 🔍 Sample Output

### `map_workspace.py --query "invoice total vat discount" --top 3`

```markdown
# Workspace Map: `acme-api` — query: `invoice total vat discount`

**Root:** `/home/dev/acme-api`
**Engine:** rust (cartographer-core 1.9.0)
**Stats:** 11 files scanned; showing top 2 relevant (terms: invoice, total, vat, discount)

## Relevant Files (most relevant first)

### 1. `app/billing.py` (score 81.9; matched: invoice, total, vat, discount)
- imports: `app/models.py`
- imported by: `tests/test_billing.py`
- module — Invoice and tax calculation.
- class Invoice [L7-23] — A customer invoice.
-   .def __init__(user: User, lines: list[tuple[str, Decimal]], vat_rate: Decimal = Decimal("0.21")) [L10-13]
-   .def total(discount: Decimal = Decimal("0")) -> Decimal [L18-23] — Subtotal minus discount, plus VAT.
- def apply_coupon(invoice: Invoice, code: str) -> Decimal [L26-28] — Return the discount for a coupon code.
- … 1 other symbol(s) not shown

### 2. `tests/test_billing.py` (score 16.8; matched: invoice, total)
- imports: `app/billing.py`
- def test_total() [L3-4]

## Entry Points

- console script `acme` → app.cli:main (from `pyproject.toml`)
- `app/main.py` (main guard, conventional name)

## Suggested Checks

- `ruff check .`; `python -m pytest`; `python3 <skill_dir>/scripts/checkpoint_manager.py --verify`
```

### `surgical_read.py --file app/billing.py --symbol Invoice.total --context 2`

```text
# app/billing.py — Showing Lines 16-25 of 28 total lines (target 18-23, ±2 context; ':' = context)
16 :         return sum((amount for _, amount in self.lines), Decimal("0"))
17 :
18 |     def total(self, discount: Decimal = Decimal("0")) -> Decimal:
19 |         """Subtotal minus discount, plus VAT."""
20 |         base = self.subtotal() - discount
21 |         if base < 0:
22 |             raise ValueError("discount larger than subtotal")
23 |         return (base * (1 + self.vat_rate)).quantize(Decimal("0.01"))
24 :
25 :
```

### `map_workspace.py --impact app/models.py`

```markdown
## `app/models.py`

- Direct importers (4): `app/auth.py`, `app/billing.py`, `app/routes/users.py`, `tests/test_models.py`
- Transitive importers (2): `app/main.py`, `tests/test_billing.py`
- Related tests: `tests/test_billing.py`, `tests/test_models.py`
- Risk: **MEDIUM** — review every importer above before changing public signatures
```

---

## 🧭 The 4 Laws

1. **Skeleton Survey First.** No `ls -R` / `find` / whole-file reads at the start; run `map_workspace.py --query "<task keywords>"`.
2. **Surgical Reading Only.** For files over 120 lines, read only the target block with `surgical_read.py --start/--end` or `--symbol`.
3. **Telegraphic Breadcrumbs.** Long or resumable tasks (more than 5 steps or 3+ files) keep `.cartographer_state.md` up to date in terse one-line entries; small edits skip it.
4. **Zero-Error Verification.** After every editing task, `checkpoint_manager.py --verify` must pass and its `Next:` checks must run; on terminal errors, focus on the ≤ 5 root-cause lines.

Full agent instructions live in [`SKILL.md`](SKILL.md).

## 🛠️ CLI Reference

<details>
<summary>All commands</summary>

```bash
# Map
python3 scripts/map_workspace.py --query "jwt refresh token" --top 10   # ranked, with line ranges
python3 scripts/map_workspace.py --path . --depth 4 --max-chars 12000   # full compact map
python3 scripts/map_workspace.py --find Invoice.total                    # where is it defined (any language)
python3 scripts/map_workspace.py --impact "app/models.py,src/api.ts"    # who depends on these files
python3 scripts/map_workspace.py --refs Invoice.total                    # every line that uses it, and in which function
python3 scripts/map_workspace.py --changed                              # uncommitted + untracked vs HEAD
python3 scripts/map_workspace.py --changed main                         # everything that differs from main
python3 scripts/map_workspace.py --json                                 # machine-readable analysis

# Surgical reading
python3 scripts/surgical_read.py --file app/billing.py --start 18 --end 23   # ±5 context by default
python3 scripts/surgical_read.py --file app/billing.py --symbol Invoice.total
python3 scripts/surgical_read.py --file app/billing.py --symbol Invoice    # class over 150 lines: outline (--full: whole)
# every read ends with the project functions the code calls, with [La-b] and signature,
# resolved by receiver type, imports and aliases (never a guess); --symbol reads also list
# who calls it ("Called by": enclosing function, [La-b], lines). --no-calls: both off
python3 scripts/surgical_read.py --file web/app.ts --symbol render --context 0
python3 scripts/surgical_read.py --file docs/guide.md --symbol "Installation"

# Checkpoints (telegraphic)
python3 scripts/checkpoint_manager.py --init "VAT fix; tests pass"
python3 scripts/checkpoint_manager.py --update --next "fix rounding;add 0% test"
python3 scripts/checkpoint_manager.py --update --done "fix rounding" --files "app/billing.py" --note "Decimal not float"
python3 scripts/checkpoint_manager.py --status            # --full also shows archived steps
python3 scripts/checkpoint_manager.py --verify            # syntax + review of your diff (security, slop); next checks
python3 scripts/checkpoint_manager.py --clean
python3 scripts/checkpoint_manager.py --learn "orders: api/routes.py:create → services/orders.py:place"  # kept for later sessions
python3 scripts/checkpoint_manager.py --forget "orders:"

# Audit existing code: security holes, AI slop, leftovers (tests skipped unless --tests)
python3 scripts/review.py src/ --only security
```

</details>

On Windows use `python` or `py -3` instead of `python3`.

### What gets analyzed

<details>
<summary>Languages, ranking, dependencies, entry points, checks, import graph, verification</summary>

| Feature | Coverage |
|---|---|
| Skeletons + line ranges | **Python** (`ast`: full signatures with type hints and defaults, decorators included). **JS/TS/JSX/TSX** (functions, classes, class methods incl. get/set/#private/constructors, arrow functions, ES5 `Type.prototype.m = function`). **Go, Rust, Java, Kotlin, C#, Swift, PHP**. Block ends come from one shared lexer that skips strings, char literals, JS regex literals, comments and multi-line strings, and ignores braces inside `(...)` and inside generics before the body (`class A<S = {}>`). Code samples inside comments are not reported. **Ruby** (`end` matching). Every symbol gets `[Lstart-end]`. Markdown headings get `[Lline]`. |
| Relevance ranking | BM25F over file path, definition names, member names, module docstring and other symbol/import text (textbook k1=1.2, b=0.75); camelCase/snake_case aware; prefix and plural matching; the file's own name weighs double (`index.ts` takes its folder's); English + Indonesian stopwords; quality-gated in CI on Python (CPython stdlib) and on JavaScript, TypeScript and Go (fastify, hono, gin) |
| Review (`--verify`, `review.py`) | **Security:** SQL and shell built from strings, `eval`, unsafe deserialization, TLS or JWT checks off, fast password hashes, predictable random for secrets, CORS `*`, SSRF, path traversal, secrets in code or logs (masked). **Slop:** comments that repeat the code or narrate the change, placeholders, commented-out code, emoji, name-repeating docstrings. **Leftovers:** debuggers, swallowed errors, `.only`, conflict markers, TODOs |
| Dependencies | `package.json`, `pyproject.toml` (PEP 621 + Poetry), `Cargo.toml`, `go.mod`, `requirements.txt` |
| Entry points | `__main__` guards, `func main`, `fn main`, Java/C# `static void main`/`Main`, Kotlin `fun main`, Swift `@main`, `bin` / `main` fields, console scripts, conventional names |
| Suggested checks | pytest/unittest, ruff, mypy, npm/pnpm/yarn/bun scripts, `tsc`, go, cargo, make, Maven, Gradle, dotnet, Composer, Bundler, SwiftPM |
| Import graph | Python (absolute + relative). JS/TS (relative, `require`, dynamic `import()`, `tsconfig`/`jsconfig` `paths` + `baseUrl`, npm/pnpm/yarn workspace packages). Go module packages. Java/Kotlin (FQCN, static, wildcard). C# (`using` namespaces). PHP (`use` via PSR-4 path, `require`). Ruby (`require_relative`, `require`). |
| Surgical `--symbol` / `--find` | Every supported language, qualified `Class.method`; uses the map's own ranges, so the two always agree. Markdown sections too |
| Verification | Python, JSON, `.ipynb`, TOML (Python 3.11+), Markdown/text UTF-8 built in; JS (`node --check`), PHP (`php -l`), Ruby (`ruby -c`), shell (`bash -n`), Go (`gofmt -e`) when installed; JSX is reported as not checkable instead of failing. Caret at the failing line, then the project's own checks to run |
| Ignored | `.git`, `node_modules`, `__pycache__`, `.venv`, `venv`, `dist`, `build`, `.next`, `target`, `vendor`, … plus the root `.gitignore` |

</details>

---

## 🦀 Optional Rust Engine (Python + Rust hybrid)

```text
python3 scripts/map_workspace.py ...        ← same command, same output
   ├─ cartographer-core installed? ── yes → Rust: walk + parse in parallel → JSON (schema 1)
   │                                          → Python: validate, rank, build graph, render Markdown
   └─ missing / failed / wrong version ──→ pure Python engine (automatic fallback)
```

| | Python engine | Rust engine |
|---|---|---|
| Install | none | `python3 scripts/install_core.py` |
| Raw scan, ~2,500 Python files (sequential Python / parallel Python / Rust) | 12.9 s / 3.2 s | **~1.0 s** |
| Output | reference | **byte-identical** (parity tests in CI) |

*Measured on one Windows machine; your numbers will differ. With the incremental cache, repeat calls cost about the same with either engine, so the Rust engine mainly helps the first scan of very large repositories.*

Safety guarantees:

- The skill never downloads anything by itself.
- Downloads are SHA-256 verified, HTTPS only, and the binary's version and schema are probed before it is installed.
- The engine's JSON is validated strictly. A wrong schema, unsafe paths or malformed data trigger the Python fallback.
- Fallback also works per file: any Python file the Rust parser cannot handle is re-analyzed by CPython's own `ast`.

```bash
python3 scripts/install_core.py                 # prebuilt binary for your OS/CPU
python3 scripts/install_core.py --from-source   # build with cargo
python3 scripts/install_core.py --check
python3 scripts/install_core.py --uninstall
```

Prebuilt targets: Windows x64, Linux x64/ARM64 (static musl), macOS Intel/Apple Silicon.

---

## 📁 Repository Layout

<details>
<summary>Files and folders</summary>

```text
cartographer/
- SKILL.md                        # Agent instructions (4 Laws), ~700 tokens
- references/REFERENCE.md         # Errors, tuning, examples, Rust engine (loaded on demand)
- CHANGELOG.md
- scripts/map_workspace.py        # Skeleton map, --query ranking, --impact, --changed, --json
- scripts/surgical_read.py        # Line-exact reader (--start/--end or --symbol)
- scripts/checkpoint_manager.py   # Telegraphic state, project notes (--learn), verifier + diff review
- scripts/review.py               # Security / slop / leftover rules; audits existing code
- install.sh, install.ps1         # One-command install and update
- scripts/install_agents.py       # Writes the rules for Cursor/Windsurf/Copilot/Codex/Gemini/Cline
- scripts/hook_guard.py           # Claude Code hooks that enforce the Laws (--enforce)
- scripts/install_core.py         # Optional Rust engine installer (SHA-256 verified)
- assets/STATE_TEMPLATE.md        # Template for .cartographer_state.md
- assets/demo.tape                # VHS script that records the README demo GIF
- core/                           # Rust engine source (cartographer-core)
- benchmarks/token_benchmark.py   # Reproduces the token table above
- benchmarks/ranking_eval.py      # Ranking accuracy (top-1/top-5/MRR), CI-gated
- tests/                          # unittest suite incl. Rust/Python parity tests
- .github/workflows/ci.yml        # Python matrix + Rust build/clippy/parity
- .github/workflows/release.yml   # Tag v* → binaries for 5 targets + SHA256SUMS
- README.md
- LICENSE
```

</details>

## 🤝 Contributing

1. Fork the repo and create a branch: `git checkout -b feat/my-idea`.
2. Keep the Python scripts **standard-library only** and cross-platform. The Python engine is the reference implementation.
3. If you change extraction, ignore rules or the JSON contract, change **both** engines (`scripts/map_workspace.py` and `core/src/`). Bump `SCHEMA_VERSION` in both if the JSON shape changes.
4. Run the tests:
   - `python -m unittest discover -s tests -v` (parity tests run automatically once `core` is built)
   - `cargo test --manifest-path core/Cargo.toml`
   - `cargo clippy --manifest-path core/Cargo.toml -- -D warnings`
5. Open a pull request with a clear description and sample output.

**Releasing:**

1. Keep the version identical in `core/Cargo.toml`, `scripts/map_workspace.py` (`__version__`) and `SKILL.md`.
2. Add the release's section to `CHANGELOG.md`.
3. Push tag `vX.Y.Z`; the release workflow builds the binaries.
4. Paste the `CHANGELOG.md` section into the GitHub release notes.

## 📄 License

[MIT](LICENSE) © 2026 Cartographer Contributors

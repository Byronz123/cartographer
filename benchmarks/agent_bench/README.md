# Agent benchmark

The token table in the main README measures Cartographer's tools. This benchmark measures the agent: on the same real task, does Claude Code solve it as often, with fewer tokens, when Cartographer is installed?

## What one run does

1. Copies a pinned open-source repository into a fresh temporary folder.
2. Plants a bug (or, for feature and refactor tasks, changes nothing) and commits that as the starting point.
3. Installs Cartographer for the chosen condition.
4. Runs `claude -p "<issue text>"` headless with an **empty Claude Code config folder**, so your own skills, plugins, hooks, memory and `CLAUDE.md` take no part.
5. Copies in a **hidden test** the agent never saw, then runs it and the project's whole test suite.
6. Records cost, tokens, turns, tool calls and how the agent read code (`results.jsonl` plus every transcript).

| Condition | Setup |
|---|---|
| `baseline` | Nothing |
| `skill` | Skill in `.claude/skills/cartographer`; the agent decides whether to use it |
| `rules` | Skill plus the `CLAUDE.md` block from `install_agents.py --agents claude` |
| `enforce` | `rules` plus the Claude Code hooks from `--enforce` |

The prompts never mention Cartographer. The 9 tasks in [`tasks.json`](tasks.json) are 7 bug fixes, 1 feature and 1 rename across files, in `more-itertools` (a 4,980-line module) and `tomli`. Each prompt reads like an issue report and names no file.

## Requirements

- The Claude Code CLI (`claude`) on `PATH`, Python 3.9+ and `git`. Nothing to `pip install`: both repositories test with `unittest`.
- **`ANTHROPIC_API_KEY`** in the environment. Runs use an empty config folder, so the key is the only login they can see.
  - `--use-login` uses your normal Claude Code login instead. It is **less isolated**: your user-level skills can still load. If you have Cartographer installed globally (`~/.claude/skills/cartographer`), the baseline is then no longer a baseline. Prefer the API key.

## Safety

- The agent runs with `--permission-mode dontAsk` and may use `Bash`, so it can run any command as your user. It works in a temporary copy, but nothing stops a command from reaching outside it. Run the benchmark in a container or VM if that matters to you.
- `--validate` and every run execute the two repositories' own test suites.
- Each run is capped by `--max-budget-usd` (default $2) and `--timeout` (default 20 minutes).

## Steps

```bash
# 1. Prove every task is sound: the planted bug fails the hidden test, the reference fix passes it
#    and the whole suite. No API calls.
python3 benchmarks/agent_bench/run.py --validate

# 2. See what would run, without running it.
python3 benchmarks/agent_bench/run.py --dry-run

# 3. Pilot: 2 tasks, 2 conditions, 1 run each, to learn the real cost per run.
python3 benchmarks/agent_bench/run.py --run --tasks mi-chunked-strict,tomli-offset-sign --conditions baseline,skill

# 4. Full run. Agents vary from run to run, so use at least 3 repeats.
python3 benchmarks/agent_bench/run.py --run --repeats 3 --conditions baseline,skill,rules

# Summary of any earlier run
python3 benchmarks/agent_bench/run.py --report benchmarks/agent_bench/results/<time>
```

**Cost:** the full run in step 4 is 81 runs (9 tasks × 3 conditions × 3 repeats). The cap allows at most 81 × $2 = $162. Real runs on these small tasks should cost far less, but the pilot in step 3 is the only way to know: multiply its mean cost by 81.

Options: `--model`, `--tasks`, `--conditions`, `--repeats`, `--max-budget-usd`, `--timeout`, `--keep` (keep each working copy), `--out`.

## Reading the report

| Column | Meaning |
|---|---|
| Solved | Hidden test **and** the whole existing suite pass |
| Context tokens | Input + cache read + cache write, summed over every API call. This is what Cartographer aims to cut |
| Output tokens, Turns | How much the agent wrote, and how many steps it took |
| Whole reads of >120-line files | `Read` calls without a line range on Python files over 120 lines |
| Used Cartographer | Runs that called one of its scripts or the skill |

What to look for:

- **Solved must not drop.** A cheaper agent that fails more often is not better.
- **Context tokens** should fall from `baseline` to `skill` and `rules`.
- **Used Cartographer** under `skill` shows whether the skill's description makes the agent pick it up on its own.

With 3 repeats a difference of one solved run is noise. Look at the per-task table and the transcripts (`results/<time>/<task>/<condition>/r<n>/transcript.jsonl`, `check.txt`) before drawing conclusions.

## Adding a task

Add an entry to `tasks.json` and a test file in `hidden_tests/`, then run `--validate --tasks <id>`. Ops:

- `replace` (the `old` text must occur exactly once).
- `sub` (a regex, applied to every match).
- `append`.

The `break` ops plant the bug and the `fix` ops are the reference solution. A good task names no file in its prompt, and its hidden test checks behaviour, not the exact code.

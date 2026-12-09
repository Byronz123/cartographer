#!/usr/bin/env python3
"""Agent benchmark: does a coding agent do better with Cartographer than without?

Runs Claude Code headless (`claude -p`) on real tasks in pinned open-source repositories,
under several conditions, and records cost, tokens, turns, how the agent read code, and
whether a hidden test passes afterwards.

    python benchmarks/agent_bench/run.py --validate                 # tasks are sound (no API calls)
    python benchmarks/agent_bench/run.py --dry-run                  # show what would run
    python benchmarks/agent_bench/run.py --run --repeats 3          # spend tokens: see README
    python benchmarks/agent_bench/run.py --report results/<run>     # summary table

Conditions:
  baseline     no Cartographer
  skill        skill in .claude/skills/cartographer; the agent decides whether to use it
  rules        skill + CLAUDE.md rules (install_agents.py --agents claude)
  enforce      rules + Claude Code hooks (install_agents.py --enforce)

Every run gets a fresh copy of the repository and an empty Claude Code config folder, so
your own skills, plugins, hooks and memory never take part. Standard library only.
"""

import argparse
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent.parent
TASKS = HERE / "tasks.json"
HIDDEN = HERE / "hidden_tests"
CONDITIONS = ("baseline", "skill", "rules", "enforce")
SKILL_PARTS = ("SKILL.md", "scripts", "references", "assets")
TOOLS = "Read,Edit,Write,Glob,Grep,Bash,Skill,TodoWrite"
CART_SCRIPTS = ("map_workspace.py", "surgical_read.py", "checkpoint_manager.py")
LARGE = 120  # lines; matches SKILL.md's rule for surgical reads
GIT = ["git", "-c", "user.email=bench@example.com", "-c", "user.name=bench", "-c", "commit.gpgsign=false",
       "-c", "init.defaultBranch=main"]


def load_tasks():
    data = json.loads(TASKS.read_text(encoding="utf-8"))
    return data["repos"], data["tasks"]


def sh(cmd, cwd, env=None, timeout=600):
    return subprocess.run(cmd, cwd=str(cwd), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, timeout=timeout)


# --------------------------------------------------------------------------- #
# Repositories and task setup
# --------------------------------------------------------------------------- #
def fetch(name, repo, cache):
    """A clean checkout of the pinned commit, cloned once into the cache."""
    dest = cache / name
    if (dest / ".git").is_dir():
        head = sh(["git", "rev-parse", "HEAD"], dest).stdout.strip()
        if head == repo["commit"]:
            return dest
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    for cmd in (["git", "init", "-q"], ["git", "remote", "add", "origin", repo["url"]],
                ["git", "fetch", "-q", "--depth", "1", "origin", repo["commit"]],
                ["git", "checkout", "-q", "FETCH_HEAD"]):
        res = sh(cmd, dest)
        if res.returncode:
            raise SystemExit(f"fetching {name} failed: {' '.join(cmd)}\n{res.stdout}")
    return dest


def apply_ops(root, ops):
    for op in ops:
        path = root / op["file"]
        text = path.read_text(encoding="utf-8")
        if op["op"] == "replace":
            if text.count(op["old"]) != 1:
                raise ValueError(f"{op['file']}: expected exactly one match for {op['old'][:60]!r}")
            text = text.replace(op["old"], op["new"])
        elif op["op"] == "sub":
            text, n = re.subn(op["pattern"], op["repl"], text)
            if not n:
                raise ValueError(f"{op['file']}: no match for {op['pattern']!r}")
        elif op["op"] == "append":
            text += op["text"]
        else:
            raise ValueError(f"unknown op {op['op']!r}")
        path.write_text(text, encoding="utf-8")


def install_skill(work, condition):
    if condition == "baseline":
        return
    dest = work / ".claude" / "skills" / "cartographer"
    for part in SKILL_PARTS:
        src = SKILL / part
        if src.is_dir():
            shutil.copytree(src, dest / part, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        else:
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest / part)
    if condition in ("rules", "enforce"):
        cmd = [sys.executable, str(dest / "scripts" / "install_agents.py"), "--project", str(work),
               "--agents", "claude"] + (["--enforce"] if condition == "enforce" else [])
        res = sh(cmd, work)
        if res.returncode:
            raise SystemExit(f"install_agents.py failed:\n{res.stdout}")


def prepare(task, repos, cache, work, condition):
    """Fresh copy, bug planted, Cartographer set up, everything committed as the start."""
    src = fetch(task["repo"], repos[task["repo"]], cache)
    shutil.copytree(src, work, ignore=shutil.ignore_patterns(".git"))
    apply_ops(work, task["break"])
    install_skill(work, condition)
    for cmd in (GIT + ["init", "-q"], GIT + ["add", "-A"], GIT + ["commit", "-q", "-m", "start"]):
        res = sh(cmd, work)
        if res.returncode:
            raise SystemExit(f"git setup failed: {res.stdout}")


def test_env(repo):
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env.update(repo.get("env", {}))
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def py_cmd(cmd):
    parts = cmd.split()
    return [sys.executable if parts[0] == "python" else parts[0]] + parts[1:]


def check(task, repos, work):
    """(hidden test passed, whole suite passed, short log)."""
    repo = repos[task["repo"]]
    shutil.copy2(HIDDEN / task["hidden_test"], work / "tests" / "test_zz_hidden.py")
    env = test_env(repo)
    hidden = sh([sys.executable, "-m", "unittest", "tests.test_zz_hidden"], work, env, timeout=300)
    suite = sh(py_cmd(repo["test_cmd"]), work, env, timeout=900)
    log = hidden.stdout[-1500:] + "\n--- suite ---\n" + suite.stdout[-1500:]
    return hidden.returncode == 0, suite.returncode == 0, log


def prompt_for(task, repos):
    repo = repos[task["repo"]]
    prefix = " ".join(f"{k}={v}" for k, v in repo.get("env", {}).items())
    shown = f"{prefix} {repo['test_cmd']}".strip()
    return (f"{task['prompt']}\n\nThe project's tests run with `{shown}`. Fix it in the source code, "
            "keep the change focused, and make sure the existing tests still pass.")


# --------------------------------------------------------------------------- #
# Transcript metrics
# --------------------------------------------------------------------------- #
def _line_count(path):
    try:
        with open(path, "rb") as fh:
            return sum(1 for _ in fh)
    except OSError:
        return 0


def metrics(transcript, work):
    m = {"tools": {}, "full_large_reads": 0, "ranged_reads": 0, "cartographer_calls": 0,
         "cartographer_skill": False, "cost_usd": None, "turns": None, "duration_s": None,
         "input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0, "cache_write_tokens": 0,
         "error": None}
    per_call = {}  # message id -> usage; stream-json repeats a message once per content block
    for raw in transcript.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            ev = json.loads(raw)
        except ValueError:
            continue
        if ev.get("type") == "assistant":
            msg = ev.get("message") or {}
            if msg.get("id") and msg.get("usage"):
                per_call[msg["id"]] = msg["usage"]
            for block in msg.get("content") or []:
                if block.get("type") != "tool_use":
                    continue
                name, inp = block.get("name"), block.get("input") or {}
                m["tools"][name] = m["tools"].get(name, 0) + 1
                if name == "Read":
                    if inp.get("offset") or inp.get("limit"):
                        m["ranged_reads"] += 1
                    else:
                        path = Path(inp.get("file_path", ""))
                        if not path.is_absolute():
                            path = work / path
                        if path.suffix == ".py" and _line_count(path) > LARGE:
                            m["full_large_reads"] += 1
                elif name == "Bash" and any(s in str(inp.get("command", "")) for s in CART_SCRIPTS):
                    m["cartographer_calls"] += 1
                elif name == "Skill" and "cartographer" in json.dumps(inp):
                    m["cartographer_skill"] = True
        elif ev.get("type") == "result":
            usage = ev.get("usage") or {}
            m.update(cost_usd=ev.get("total_cost_usd"), turns=ev.get("num_turns"),
                     duration_s=round((ev.get("duration_ms") or 0) / 1000, 1),
                     input_tokens=usage.get("input_tokens", 0), output_tokens=usage.get("output_tokens", 0),
                     cache_read_tokens=usage.get("cache_read_input_tokens", 0),
                     cache_write_tokens=usage.get("cache_creation_input_tokens", 0))
            if ev.get("is_error"):
                m["error"] = ev.get("subtype") or "error"
    if per_call:
        # Every API call re-sends the conversation so far; summing the calls gives the tokens
        # the run really processed. The result event's usage is kept when no call had usage.
        calls = per_call.values()
        m["input_tokens"] = sum(u.get("input_tokens", 0) for u in calls)
        m["output_tokens"] = max(m["output_tokens"], sum(u.get("output_tokens", 0) for u in calls))
        m["cache_read_tokens"] = sum(u.get("cache_read_input_tokens", 0) for u in calls)
        m["cache_write_tokens"] = sum(u.get("cache_creation_input_tokens", 0) for u in calls)
    m["api_calls"] = len(per_call)
    m["context_tokens"] = m["input_tokens"] + m["cache_read_tokens"] + m["cache_write_tokens"]
    return m


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #
def claude_cmd(prompt, args):
    cmd = ["claude", "-p", prompt, "--output-format", "stream-json", "--verbose",
           "--permission-mode", "dontAsk", "--allowedTools", TOOLS,
           "--max-budget-usd", str(args.max_budget_usd), "--no-session-persistence", "--strict-mcp-config"]
    if args.model:
        cmd += ["--model", args.model]
    if args.use_login:
        cmd += ["--setting-sources", "project,local"]
    return cmd


def claude_env(run_dir, args):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("CARTOGRAPHER_", "CLAUDE_CODE_", "CLAUDECODE"))}
    env["CARTOGRAPHER_CACHE_DIR"] = str(run_dir / "cartographer-cache")  # no warm cache between runs
    env.pop("PYTHONPATH", None)
    if not args.use_login:
        env["CLAUDE_CONFIG_DIR"] = str(run_dir / "claude-config")  # no user skills, plugins, hooks, memory
        (run_dir / "claude-config").mkdir(parents=True, exist_ok=True)
    return env


def selected(tasks, args):
    if args.tasks:
        want = set(args.tasks.split(","))
        tasks = [t for t in tasks if t["id"] in want]
        if not tasks:
            raise SystemExit(f"no task matches {args.tasks}")
    return tasks


def cmd_validate(args):
    """Planted bug makes the hidden test fail; the reference fix makes it and the suite pass."""
    repos, tasks = load_tasks()
    ok = True
    with tempfile.TemporaryDirectory(prefix="cg-bench-") as tmp:
        tmp = Path(tmp)
        for task in selected(tasks, args):
            work = tmp / task["id"]
            prepare(task, repos, args.cache, work, "baseline")
            before, _, _ = check(task, repos, work)
            (work / "tests" / "test_zz_hidden.py").unlink()
            apply_ops(work, task["fix"])
            after, suite, log = check(task, repos, work)
            good = not before and after and suite
            ok &= good
            print(f"{'ok  ' if good else 'FAIL'} {task['id']:<24} hidden before={'pass' if before else 'fail'} "
                  f"after fix={'pass' if after else 'fail'} suite={'pass' if suite else 'fail'}")
            if not good and args.verbose:
                print(log)
    return 0 if ok else 1


def cmd_run(args):
    repos, tasks = load_tasks()
    tasks = selected(tasks, args)
    conditions = args.conditions.split(",")
    for c in conditions:
        if c not in CONDITIONS:
            raise SystemExit(f"unknown condition {c!r}; choose from {', '.join(CONDITIONS)}")
    if not args.dry_run:
        if not shutil.which("claude"):
            raise SystemExit("`claude` (Claude Code CLI) is not on PATH")
        if not args.use_login and not os.environ.get("ANTHROPIC_API_KEY"):
            raise SystemExit("set ANTHROPIC_API_KEY (runs use an empty config folder), or pass --use-login; see README")
    out = args.out or (HERE / "results" / time.strftime("%Y%m%d-%H%M%S"))
    if not args.dry_run:
        out.mkdir(parents=True, exist_ok=True)
    results = out / "results.jsonl"
    plan = [(t, c, r) for r in range(args.repeats) for t in tasks for c in conditions]
    print(f"{len(plan)} runs ({len(tasks)} tasks × {len(conditions)} conditions × {args.repeats}); "
          f"budget cap ${args.max_budget_usd} each; results in {out}")
    for i, (task, cond, rep) in enumerate(plan, 1):
        run_dir = Path(tempfile.mkdtemp(prefix="cg-run-"))
        work = run_dir / "repo"
        try:
            prepare(task, repos, args.cache, work, cond)
            cmd = claude_cmd(prompt_for(task, repos), args)
            if args.dry_run:
                print(f"\n[{i}/{len(plan)}] {task['id']} / {cond}\n  cwd: {work}\n  " +
                      " ".join(repr(c) if " " in c else c for c in cmd[:2]) + " ... " + " ".join(cmd[3:]))
                continue
            log_dir = out / task["id"] / cond / f"r{rep}"
            log_dir.mkdir(parents=True, exist_ok=True)
            transcript = log_dir / "transcript.jsonl"
            start = time.time()
            with open(transcript, "w", encoding="utf-8") as fh:
                try:
                    subprocess.run(cmd, cwd=str(work), env=claude_env(run_dir, args), stdout=fh,
                                   stderr=subprocess.STDOUT, timeout=args.timeout)
                    timed_out = False
                except subprocess.TimeoutExpired:
                    timed_out = True
            diff = sh(["git", "diff", "--stat"], work).stdout
            hidden, suite, log = check(task, repos, work)
            (log_dir / "check.txt").write_text(diff + "\n" + log, encoding="utf-8")
            row = {"task": task["id"], "kind": task["kind"], "condition": cond, "repeat": rep,
                   "model": args.model or "default", "hidden_pass": hidden, "suite_pass": suite,
                   "timed_out": timed_out, "wall_s": round(time.time() - start, 1)}
            row.update(metrics(transcript, work))
            with open(results, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row) + "\n")
            print(f"[{i}/{len(plan)}] {task['id']:<24} {cond:<8} "
                  f"{'PASS' if hidden and suite else 'fail'}  ${row['cost_usd'] or 0:.3f}  "
                  f"{row['context_tokens']:,} ctx tok  {row['turns']} turns")
        finally:
            if not args.keep:
                shutil.rmtree(run_dir, ignore_errors=True)
    if not args.dry_run:
        print()
        print(report(results))
    return 0


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return statistics.mean(xs) if xs else 0.0


def report(results):
    rows = [json.loads(line) for line in Path(results).read_text(encoding="utf-8").splitlines() if line.strip()]
    if not rows:
        return "no results"
    conds = [c for c in CONDITIONS if any(r["condition"] == c for r in rows)]
    out = ["| Condition | Runs | Solved | Mean cost | Median cost | Context tokens | Output tokens | Turns "
           "| Whole reads of >120-line files | Used Cartographer |",
           "|---|---|---|---|---|---|---|---|---|---|"]
    base = None
    for c in conds:
        rs = [r for r in rows if r["condition"] == c]
        solved = sum(r["hidden_pass"] and r["suite_pass"] for r in rs)
        ctx = _mean([r["context_tokens"] for r in rs])
        base = base if base is not None else ctx
        delta = f" ({(ctx - base) / base:+.0%})" if base and c != conds[0] else ""
        used = sum(1 for r in rs if r["cartographer_calls"] or r["cartographer_skill"])
        costs = [r["cost_usd"] or 0 for r in rs]
        out.append(f"| {c} | {len(rs)} | {solved}/{len(rs)} ({solved / len(rs):.0%}) | ${_mean(costs):.3f} "
                   f"| ${statistics.median(costs):.3f} | {ctx:,.0f}{delta} | {_mean([r['output_tokens'] for r in rs]):,.0f} "
                   f"| {_mean([r['turns'] for r in rs]):.1f} | {_mean([r['full_large_reads'] for r in rs]):.1f} "
                   f"| {used}/{len(rs)} |")
    out += ["", "Solved = hidden test and the whole existing suite pass. Context tokens = input + cache read "
            "+ cache write, summed over the run (the share of the bill that Cartographer targets).", "",
            "| Task | " + " | ".join(conds) + " |", "|---|" + "---|" * len(conds)]
    for task in sorted({r["task"] for r in rows}):
        cells = []
        for c in conds:
            rs = [r for r in rows if r["task"] == task and r["condition"] == c]
            ok = sum(r["hidden_pass"] and r["suite_pass"] for r in rs)
            cells.append(f"{ok}/{len(rs)}, {_mean([r['context_tokens'] for r in rs]) / 1000:,.1f}k tok" if rs else "–")
        out.append(f"| {task} | " + " | ".join(cells) + " |")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--validate", action="store_true", help="check every task offline (no API calls)")
    mode.add_argument("--run", action="store_true", help="run the agent (spends tokens)")
    mode.add_argument("--dry-run", action="store_true", help="prepare runs and print the commands only")
    mode.add_argument("--report", metavar="DIR", type=Path, help="summarize DIR/results.jsonl")
    ap.add_argument("--tasks", help="comma-separated task ids (default: all)")
    ap.add_argument("--conditions", default="baseline,skill,rules", help=f"comma-separated: {', '.join(CONDITIONS)}")
    ap.add_argument("--repeats", type=int, default=1, help="runs per task and condition (agents vary; use 3+)")
    ap.add_argument("--model", help="model for claude -p (default: Claude Code's default)")
    ap.add_argument("--max-budget-usd", type=float, default=2.0, help="cost cap per run (default 2.0)")
    ap.add_argument("--timeout", type=int, default=1200, help="seconds per run (default 1200)")
    ap.add_argument("--use-login", action="store_true",
                    help="use your Claude Code login instead of ANTHROPIC_API_KEY (less isolated; see README)")
    ap.add_argument("--cache", type=Path, default=Path(tempfile.gettempdir()) / "cartographer-agent-bench",
                    help="where pinned repositories are cloned")
    ap.add_argument("--out", type=Path, help="results folder (default: benchmarks/agent_bench/results/<time>)")
    ap.add_argument("--keep", action="store_true", help="keep each run's working copy")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args.cache.mkdir(parents=True, exist_ok=True)
    if args.report:
        print(report(args.report / "results.jsonl"))
        return 0
    if args.validate:
        return cmd_validate(args)
    return cmd_run(args)


if __name__ == "__main__":
    sys.exit(main())

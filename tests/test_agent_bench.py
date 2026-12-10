"""The agent benchmark's own logic: task file, ops, transcript metrics, report."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

BENCH = Path(__file__).resolve().parent.parent / "benchmarks" / "agent_bench"
sys.path.insert(0, str(BENCH))
import run  # noqa: E402


class TestTaskFile(unittest.TestCase):
    def test_every_task_is_complete(self):
        repos, tasks = run.load_tasks()
        ids = [t["id"] for t in tasks]
        self.assertEqual(len(ids), len(set(ids)))
        for t in tasks:
            self.assertIn(t["repo"], repos)
            self.assertTrue((BENCH / "hidden_tests" / t["hidden_test"]).is_file(), t["id"])
            self.assertTrue(t["fix"], t["id"])
            self.assertNotIn("cartographer", t["prompt"].lower())
        for repo in repos.values():
            self.assertRegex(repo["commit"], r"^[0-9a-f]{40}$")


class TestOps(unittest.TestCase):
    def test_replace_sub_append(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.py").write_text("x = _f(1)\ny = _f_gen(2)\n")
            run.apply_ops(root, [{"op": "sub", "file": "a.py", "pattern": r"\b_f\b", "repl": "_g"},
                                 {"op": "replace", "file": "a.py", "old": "y =", "new": "z ="},
                                 {"op": "append", "file": "a.py", "text": "w = 3\n"}])
            self.assertEqual((root / "a.py").read_text(), "x = _g(1)\nz = _f_gen(2)\nw = 3\n")

    def test_replace_needs_exactly_one_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.py").write_text("a\na\n")
            with self.assertRaises(ValueError):
                run.apply_ops(root, [{"op": "replace", "file": "a.py", "old": "a", "new": "b"}])


class TestMetrics(unittest.TestCase):
    def test_reads_tools_and_usage(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "big.py").write_text("x = 1\n" * 200)
            (work / "small.py").write_text("x = 1\n")
            usage = {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 100,
                     "cache_creation_input_tokens": 20}
            events = [
                {"type": "assistant", "message": {"id": "m1", "usage": usage, "content": [
                    {"type": "tool_use", "name": "Read", "input": {"file_path": "big.py"}},
                    {"type": "tool_use", "name": "Read", "input": {"file_path": "small.py"}}]}},
                {"type": "assistant", "message": {"id": "m1", "usage": usage, "content": [
                    {"type": "tool_use", "name": "Read", "input": {"file_path": "big.py", "offset": 5, "limit": 3}}]}},
                {"type": "assistant", "message": {"id": "m2", "usage": usage, "content": [
                    {"type": "tool_use", "name": "Bash",
                     "input": {"command": "python3 .claude/skills/cartographer/scripts/surgical_read.py --file big.py"}}]}},
                {"type": "result", "total_cost_usd": 0.05, "num_turns": 3, "duration_ms": 1000},
            ]
            transcript = work / "t.jsonl"
            transcript.write_text("garbage\n" + "\n".join(json.dumps(e) for e in events))
            m = run.metrics(transcript, work)
        self.assertEqual(m["full_large_reads"], 1)
        self.assertEqual(m["ranged_reads"], 1)
        self.assertEqual(m["cartographer_calls"], 1)
        self.assertEqual(m["api_calls"], 2)  # m1 is repeated per content block; counted once
        self.assertEqual(m["context_tokens"], 2 * 130)
        self.assertEqual(m["cost_usd"], 0.05)


class TestReport(unittest.TestCase):
    def test_table(self):
        rows = [{"task": "t", "condition": c, "hidden_pass": ok, "suite_pass": True, "cost_usd": 0.1,
                 "context_tokens": ctx, "output_tokens": 1, "turns": 2, "full_large_reads": 0,
                 "cartographer_calls": 1 if c != "baseline" else 0, "cartographer_skill": False}
                for c, ok, ctx in (("baseline", True, 1000), ("skill", True, 500))]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "results.jsonl"
            path.write_text("\n".join(json.dumps(r) for r in rows))
            out = run.report(path)
        self.assertIn("| skill | 1 | 1/1 (100%) | $0.100 | $0.100 | 500 (-50%) |", out)
        self.assertIn("| t | 1/1, 1.0k tok | 1/1, 0.5k tok |", out)


if __name__ == "__main__":
    unittest.main()

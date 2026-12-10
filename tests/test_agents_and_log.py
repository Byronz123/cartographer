"""Tests for v1.7: the per-task event log + compliance report, and install_agents.py."""

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import TempProject, checkpoint_manager, map_workspace, run_main

import install_agents  # noqa: E402
import surgical_read  # noqa: E402

m = map_workspace
cm = checkpoint_manager


class LogCase(TempProject):
    def setUp(self):
        super().setUp()
        (self.root / ".git").mkdir()  # project root marker for the log
        self._cache = tempfile.TemporaryDirectory()
        self._env = mock.patch.dict(os.environ, {"CARTOGRAPHER_NO_LOG": "0",
                                                 "CARTOGRAPHER_CACHE_DIR": self._cache.name})
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self._cache.cleanup()
        super().tearDown()

    def big(self, rel, n=200):
        return self.write(rel, "\n".join(f"x{i} = {i}" for i in range(n)) + "\n")

    def verify(self, files):
        return run_main(cm, ["--verify", "--no-git", "--files", files, "--path", str(self.root)])[1]

    def laws(self, out):
        return next(line for line in out.splitlines() if line.startswith("Laws this task:"))


class TestEventLog(LogCase):
    def test_tools_record_events_with_relative_paths_only(self):
        f = self.big("pkg/big.py")
        run_main(m, ["--path", str(self.root), "--engine", "python", "--query", "x1"])
        run_main(surgical_read, ["--file", str(f), "--start", "3", "--end", "9"])
        run_main(cm, ["--init", "obj", "--path", str(self.root)])
        events = m.read_task_events(self.root)
        self.assertEqual([e["k"] for e in events], ["map", "read", "checkpoint"])
        self.assertEqual(events[0]["mode"], "query")
        self.assertEqual((events[1]["file"], events[1]["start"], events[1]["end"], events[1]["total"]),
                         ("pkg/big.py", 3, 9, 200))
        self.assertEqual(events[2]["action"], "init")
        raw = m._log_file(self.root).read_text(encoding="utf-8")
        self.assertNotIn("x5 = 5", raw)  # never file contents
        self.assertNotIn(str(self.root), raw)  # never absolute paths
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), [".cartographer_state.md", ".git", "pkg"])

    def test_subdirectory_calls_share_the_project_log(self):
        self.write("a/b/c.py", "x = 1\n")
        run_main(m, ["--path", str(self.root / "a"), "--engine", "python"])
        self.assertEqual(len(m.read_task_events(self.root)), 1)

    def test_passed_verify_is_a_task_boundary(self):
        self.write("a.py", "x = 1\n")
        run_main(m, ["--path", str(self.root), "--engine", "python"])
        self.assertIn("✔ 1 survey", self.laws(self.verify("a.py")))
        self.assertIn("✘ 1 survey", self.laws(self.verify("a.py")))  # new task, no map yet

    def test_failed_verify_is_not_a_boundary(self):
        self.write("bad.py", "def f(:\n")
        self.write("ok.py", "x = 1\n")
        run_main(m, ["--path", str(self.root), "--engine", "python"])
        self.verify("bad.py")
        self.assertIn("✔ 1 survey", self.laws(self.verify("ok.py")))

    def test_old_events_expire(self):
        self.write("a.py", "x = 1\n")
        m.record_event(self.root, "map", mode="query")
        with mock.patch.object(m.time, "time", return_value=time.time() + m.LOG_MAX_AGE_S + 60):
            self.assertEqual(m.read_task_events(self.root), [])

    def test_disabled_and_broken_log_never_fail(self):
        self.write("a.py", "x = 1\n")
        with mock.patch.dict(os.environ, {"CARTOGRAPHER_NO_LOG": "1"}):
            m.record_event(self.root, "map")
            out = self.verify("a.py")
        self.assertNotIn("Laws this task", out)
        self.assertFalse(m._log_file(self.root).exists())
        m._log_file(self.root).parent.mkdir(parents=True, exist_ok=True)
        m._log_file(self.root).write_text("not json\n{\"k\": 1}\n[]\n", encoding="utf-8")
        self.assertEqual(m.read_task_events(self.root), [])
        with mock.patch.object(m, "cache_dir", return_value=Path(self.root / "a.py" / "nope")):
            m.record_event(self.root, "map")  # unwritable location: silently ignored

    def test_log_rotation_keeps_recent_events(self):
        with mock.patch.object(m, "LOG_MAX_BYTES", 2000), mock.patch.object(m, "LOG_KEEP_LINES", 10):
            for i in range(200):
                m.record_event(self.root, "read", file=f"f{i}.py")
        events = m.read_task_events(self.root)
        self.assertLessEqual(len(events), 60)
        self.assertEqual(events[-1]["file"], "f199.py")


class TestComplianceReport(LogCase):
    def test_skipping_agent_gets_concrete_warnings(self):
        for i in range(3):
            self.big(f"m{i}.py")
        out = self.verify("m0.py,m1.py,m2.py")
        laws = self.laws(out)
        self.assertIn("✘ 1 survey", laws)
        self.assertIn("⚠ 2 surgical", laws)
        self.assertIn("✘ 3 memory", laws)
        self.assertIn("✔ 4 verify", laws)
        self.assertIn("no surgical read recorded for: m0.py (200 lines), m1.py (200 lines), m2.py (200 lines)", out)
        self.assertIn("3 code files changed without .cartographer_state.md", out)
        self.assertNotIn("Note: 3 code files", out)  # old note replaced by the report

    def test_compliant_agent(self):
        f = self.big("svc.py")
        run_main(m, ["--path", str(self.root), "--engine", "python", "--query", "x1"])
        run_main(m, ["--path", str(self.root), "--engine", "python", "--impact", "svc.py"])
        run_main(surgical_read, ["--file", str(f), "--start", "1", "--end", "5"])
        laws = self.laws(self.verify("svc.py"))
        self.assertEqual(laws, "Laws this task: ✔ 1 survey (impact ×1, query ×1) · ✔ 2 surgical (1 read)"
                               " · ✔ impact (1) · – 3 memory (small task) · ✔ 4 verify")

    def test_refs_counts_as_an_impact_check(self):
        f = self.big("svc.py")
        run_main(m, ["--path", str(self.root), "--engine", "python", "--refs", "f1"])
        run_main(surgical_read, ["--file", str(f), "--start", "1", "--end", "5"])
        laws = self.laws(self.verify("svc.py"))
        self.assertIn("✔ 1 survey (refs ×1)", laws)
        self.assertIn("✔ impact (1)", laws)

    def test_small_files_need_no_surgical_read_and_state_counts_as_memory(self):
        self.write("small.py", "x = 1\n")
        run_main(m, ["--path", str(self.root), "--engine", "python", "--find", "x"])
        run_main(cm, ["--init", "obj", "--path", str(self.root)])
        laws = self.laws(self.verify("small.py"))
        self.assertIn("– 2 surgical (no large file read)", laws)
        self.assertIn("✔ 3 memory", laws)

    def test_report_absent_when_verify_fails(self):
        self.write("bad.py", "def f(:\n")
        self.assertNotIn("Laws this task", self.verify("bad.py"))


class InstallCase(TempProject):
    def install(self, *args):
        return run_main(install_agents, ["--project", str(self.root)] + list(args))


class TestInstallAgents(InstallCase):
    def test_default_writes_agents_md_plus_detected_agents(self):
        (self.root / ".cursor").mkdir()
        self.write("CLAUDE.md", "# Notes\n")
        code, out, _ = self.install()
        self.assertEqual(code, 0)
        self.assertIn("AGENTS.md", out)
        self.assertIn(".cursor/rules/cartographer.mdc", out)
        self.assertIn("CLAUDE.md", out)
        self.assertNotIn("copilot", out)
        mdc = (self.root / ".cursor/rules/cartographer.mdc").read_text(encoding="utf-8")
        self.assertTrue(mdc.startswith("---\ndescription:"))
        self.assertIn("alwaysApply: true", mdc)
        self.assertIn("map_workspace.py --query", mdc)
        self.assertIn("# Notes\n\n<!-- cartographer:start -->", (self.root / "CLAUDE.md").read_text(encoding="utf-8"))

    def test_all_agents_and_idempotence(self):
        self.install("--agents", "all")
        expected = {"AGENTS.md", "CLAUDE.md", ".cursor/rules/cartographer.mdc", ".windsurf/rules/cartographer.md",
                    ".github/copilot-instructions.md", "GEMINI.md", ".clinerules/cartographer.md"}
        found = {p.relative_to(self.root).as_posix() for p in self.root.rglob("*") if p.is_file()}
        self.assertEqual(found, expected)
        self.assertTrue((self.root / ".windsurf/rules/cartographer.md").read_text(encoding="utf-8")
                        .startswith("---\ntrigger: always_on\n---\n"))
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        _, out, _ = self.install("--agents", "all")
        self.assertIn("Done: 0 file(s).", out)
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()})

    def test_roundtrip_is_byte_exact_with_bom_and_crlf(self):
        original = b"\xef\xbb\xbf# Project\r\n\r\nKeep me.\r\n"
        (self.root / "AGENTS.md").write_bytes(original)
        self.install()
        data = (self.root / "AGENTS.md").read_bytes()
        self.assertTrue(data.startswith(b"\xef\xbb\xbf# Project\r\n"))
        self.assertIn(b"\r\n<!-- cartographer:start -->\r\n", data)
        self.assertNotIn(b"\n\n", data.replace(b"\r\n", b"\x00"))  # no stray LF-only lines
        self.install("--remove")
        self.assertEqual((self.root / "AGENTS.md").read_bytes(), original)

    def test_update_replaces_only_the_block(self):
        self.write("AGENTS.md", "top\n\n<!-- cartographer:start -->\nold rules\n<!-- cartographer:end -->\n\nbottom\n")
        self.install("--agents", "agents")
        text = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("top\n\n<!-- cartographer:start -->\n## Cartographer"))
        self.assertTrue(text.endswith("<!-- cartographer:end -->\n\nbottom\n"))
        self.assertNotIn("old rules", text)

    def test_dry_run_writes_nothing(self):
        _, out, _ = self.install("--agents", "all", "--dry-run")
        self.assertIn("Would change: 7 file(s).", out)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_remove_prunes_only_dirs_it_emptied(self):
        self.write(".github/workflows/ci.yml", "on: push\n")
        self.install("--agents", "all")
        self.install("--agents", "all", "--remove")
        left = sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob("*"))
        self.assertEqual(left, [".github", ".github/workflows", ".github/workflows/ci.yml"])

    def test_refusals_change_nothing(self):
        self.write(".cursor/rules/cartographer.mdc", "mine\n")
        self.write("AGENTS.md", "x\n<!-- cartographer:start -->\n")
        code, out, _ = self.install("--agents", "agents,cursor")
        self.assertEqual(code, 1)
        self.assertIn("Nothing was changed.", out)
        self.assertEqual((self.root / ".cursor/rules/cartographer.mdc").read_text(encoding="utf-8"), "mine\n")
        self.write("AGENTS.md", "fine\n")
        code, _, _ = self.install("--agents", "cursor", "--force")
        self.assertEqual(code, 0)
        self.assertIn("map_workspace.py", (self.root / ".cursor/rules/cartographer.mdc").read_text(encoding="utf-8"))
        _, out, _ = self.install("--agents", "cursor", "--remove")
        self.assertIn("delete", out)

    def test_remove_keeps_foreign_dedicated_file(self):
        self.write(".clinerules/cartographer.md", "someone else's\n")
        _, out, _ = self.install("--agents", "cline", "--remove")
        self.assertIn("skipped (not created by Cartographer)", out)
        self.assertTrue((self.root / ".clinerules/cartographer.md").exists())

    def test_unknown_agent_and_bad_project(self):
        code, out, _ = self.install("--agents", "vim")
        self.assertEqual(code, 1)
        self.assertIn("unknown agent(s): vim", out)
        code, out, _ = run_main(install_agents, ["--project", str(self.root / "missing")])
        self.assertEqual(code, 2)

    def test_skill_path_relative_when_inside_project(self):
        with mock.patch.object(install_agents, "SKILL_DIR", self.root / ".agents" / "skills" / "cartographer"):
            (self.root / ".agents/skills/cartographer").mkdir(parents=True)
            _, out, _ = self.install("--agents", "agents")
        text = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn('python3 ".agents/skills/cartographer/scripts/<tool>.py"', text)
        self.assertIn("(relative): commit these files", out)

    def test_rules_stay_in_sync_with_skill_md(self):
        skill = (Path(install_agents.__file__).resolve().parent.parent / "SKILL.md").read_text(encoding="utf-8")
        rules = install_agents.RULES
        for phrase in ("--query", "--find", "surgical_read.py", "--impact", "--verify", "Next:", "120 lines"):
            self.assertIn(phrase, rules)
            self.assertIn(phrase, skill)
        self.assertIn("more than 5 steps or 3+ files", rules)
        for phrase in ("not in the map ≠ not", "`path:La-b`", "padding", "root cause"):
            self.assertIn(phrase, rules.replace("Not in", "not in"))
            self.assertIn(phrase, skill.replace("Not in", "not in"))


if __name__ == "__main__":
    unittest.main()

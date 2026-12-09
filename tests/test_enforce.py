"""Tests for v1.8 enforcement: scripts/hook_guard.py (Claude Code hooks contract:
JSON on stdin, exit 2 + stderr blocks) and install_agents.py --enforce."""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import HAS_GIT, TempProject, git, map_workspace, run_main

import install_agents  # noqa: E402

GUARD = Path(map_workspace.__file__).resolve().parent / "hook_guard.py"


class GuardCase(TempProject):
    def setUp(self):
        super().setUp()
        self._cache = tempfile.TemporaryDirectory()
        self.env = {**os.environ, "CARTOGRAPHER_NO_LOG": "0", "CARTOGRAPHER_CACHE_DIR": self._cache.name}
        self.big = self.write("src/big.py", "\n".join(f"x{i} = {i}" for i in range(200)) + "\n")
        self.small = self.write("src/small.py", "x = 1\n")
        self.doc = self.write("docs/long.md", "\n".join(f"line {i}" for i in range(500)) + "\n")

    def tearDown(self):
        self._cache.cleanup()
        super().tearDown()

    def hook(self, event, **fields):
        payload = {"session_id": "s1", "cwd": str(self.root), "hook_event_name": event, **fields}
        res = subprocess.run([sys.executable, str(GUARD)], input=json.dumps(payload).encode(),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self.env, timeout=60)
        return res.returncode, res.stderr.decode("utf-8", "replace")

    def pre(self, tool, **tool_input):
        return self.hook("PreToolUse", tool_name=tool, tool_input=tool_input)

    def mark_map(self):
        with mock.patch.dict(os.environ, {"CARTOGRAPHER_NO_LOG": "0", "CARTOGRAPHER_CACHE_DIR": self._cache.name}):
            map_workspace.record_event(map_workspace.project_root(self.root, fallback=self.root), "map", mode="query")


class TestReadGuard(GuardCase):
    def test_whole_read_of_large_source_is_blocked(self):
        code, err = self.pre("Read", file_path=str(self.big))
        self.assertEqual(code, 2)
        self.assertIn("Cartographer Law 2: big.py has 200 lines", err)
        # never a dead end: a user who wants the whole file gets it through the allowed path
        self.assertIn("If the user asked for the whole file", err)
        self.assertIn("offset=1, limit=200", err)
        self.assertEqual(self.pre("Read", file_path=str(self.big), offset=1, limit=200)[0], 0)
        self.assertIn("surgical_read.py", err)

    def test_allowed_reads(self):
        self.assertEqual(self.pre("Read", file_path=str(self.big), offset=10, limit=40)[0], 0)
        self.assertEqual(self.pre("Read", file_path=str(self.big), limit=50)[0], 0)
        self.assertEqual(self.pre("Read", file_path=str(self.small))[0], 0)
        self.assertEqual(self.pre("Read", file_path=str(self.doc))[0], 0)  # docs are not source
        self.assertEqual(self.pre("Read", file_path=str(self.root / "missing.py"))[0], 0)
        skill_md = GUARD.parent.parent / "SKILL.md"
        self.assertEqual(self.pre("Read", file_path=str(skill_md))[0], 0)  # never block the skill itself

    def test_relative_path_uses_cwd(self):
        self.assertEqual(self.pre("Read", file_path="src/big.py")[0], 2)


class TestBashGuard(GuardCase):
    def test_recursive_listing_blocked_until_mapped(self):
        for cmd in ("ls -R", "ls -laR src", "find .", "find . -name '*.py'", "tree", "dir /s",
                    "Get-ChildItem -Recurse", "cd src && ls -R"):
            code, err = self.pre("Bash", command=cmd)
            self.assertEqual(code, 2, cmd)
            self.assertIn("Cartographer Law 1", err)
        self.mark_map()
        for cmd in ("ls -R", "find . -name '*.py'", "tree"):
            self.assertEqual(self.pre("Bash", command=cmd)[0], 0, cmd)

    def test_harmless_commands_never_blocked(self):
        for cmd in ("ls", "ls -la", "ls -r", "find . -maxdepth 1", "find src -name x", "git status",
                    "python -m pytest", "grep -rn foo src", "echo tree", "cat src/small.py", "cat src/big.py | head -20"):
            self.assertEqual(self.pre("Bash", command=cmd)[0], 0, cmd)

    def test_cat_of_large_source_blocked(self):
        for cmd in ("cat src/big.py", 'type "src/big.py"', "Get-Content src/big.py"):
            code, err = self.pre("Bash", command=cmd)
            self.assertEqual(code, 2, cmd)
            self.assertIn("Law 2", err)


@unittest.skipUnless(HAS_GIT, "git not installed")
class TestStopGuard(GuardCase):
    def setUp(self):
        super().setUp()
        git(self.root, "init", "-q")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "init")

    def touch_future(self, rel, text):
        p = self.write(rel, text)
        t = time.time() + 2
        os.utime(p, (t, t))

    def test_stop_blocked_after_edit_without_verify(self):
        self.pre("Edit", file_path="src/small.py")  # records the session start
        self.touch_future("src/small.py", "x = 2\n")
        code, err = self.hook("Stop", stop_hook_active=False)
        self.assertEqual(code, 2)
        self.assertIn("Cartographer Law 4: this session changed 1 file(s) (src/small.py)", err)
        self.assertEqual(self.hook("Stop", stop_hook_active=True)[0], 0)  # never loops

    def test_stop_allowed_after_verify(self):
        self.pre("Edit", file_path="src/small.py")
        self.touch_future("src/small.py", "x = 2\n")
        time.sleep(0.01)
        with mock.patch.dict(os.environ, {"CARTOGRAPHER_NO_LOG": "0", "CARTOGRAPHER_CACHE_DIR": self._cache.name}):
            root = map_workspace.project_root(self.root, fallback=self.root)
            path = map_workspace._log_file(root)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"t": time.time() + 5, "k": "verify_passed"}) + "\n")
        self.assertEqual(self.hook("Stop", stop_hook_active=False)[0], 0)

    def test_preexisting_changes_and_no_session_are_ignored(self):
        self.write("src/small.py", "x = 3\n")  # changed before this session's first tool call
        old = time.time() - 60
        os.utime(self.root / "src/small.py", (old, old))
        self.assertEqual(self.hook("Stop", stop_hook_active=False)[0], 0)  # no session recorded yet
        self.pre("Read", file_path=str(self.small))
        self.assertEqual(self.hook("Stop", stop_hook_active=False)[0], 0)  # change is older than session


class TestGuardRobustness(GuardCase):
    def test_garbage_input_fails_open(self):
        for data in (b"", b"not json", b"[]", b'{"hook_event_name": "PreToolUse", "tool_input": 5}'):
            res = subprocess.run([sys.executable, str(GUARD)], input=data, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, env=self.env, timeout=60)
            self.assertEqual(res.returncode, 0, data)

    def test_non_git_stop_is_silent(self):
        self.pre("Edit", file_path="src/small.py")
        self.assertEqual(self.hook("Stop", stop_hook_active=False)[0], 0)


class TestInstallEnforce(TempProject):
    def install(self, *args):
        return run_main(install_agents, ["--project", str(self.root), "--agents", "claude"] + list(args))

    def settings(self):
        return json.loads((self.root / ".claude/settings.local.json").read_text(encoding="utf-8"))

    def test_install_idempotent_and_remove(self):
        code, out, _ = self.install("--enforce")
        self.assertEqual(code, 0)
        hooks = self.settings()["hooks"]
        pre = hooks["PreToolUse"][0]
        self.assertEqual(pre["matcher"], "Read|Bash|Edit|Write|MultiEdit|NotebookEdit")
        self.assertEqual(pre["hooks"][0]["command"], sys.executable)
        self.assertTrue(pre["hooks"][0]["args"][0].endswith("hook_guard.py"))
        self.assertIn("Stop", hooks)
        before = (self.root / ".claude/settings.local.json").read_bytes()
        _, out, _ = self.install("--enforce")
        self.assertEqual((self.root / ".claude/settings.local.json").read_bytes(), before)
        self.assertIn("unchanged", out)
        self.install("--enforce", "--remove")
        self.assertFalse((self.root / ".claude/settings.local.json").exists())

    def test_existing_settings_are_preserved(self):
        original = {"permissions": {"allow": ["Bash(npm test)"]},
                    "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "mine.sh"}]}]}}
        self.write(".claude/settings.local.json", json.dumps(original, indent=2))
        self.install("--enforce")
        s = self.settings()
        self.assertEqual(s["permissions"], original["permissions"])
        self.assertEqual(s["hooks"]["PreToolUse"][0], original["hooks"]["PreToolUse"][0])
        self.assertEqual(len(s["hooks"]["PreToolUse"]), 2)
        self.install("--enforce", "--remove")
        self.assertEqual(self.settings(), original)

    def test_invalid_settings_refused_and_nothing_written(self):
        self.write(".claude/settings.local.json", "{ broken")
        code, out, _ = self.install("--enforce")
        self.assertEqual(code, 1)
        self.assertIn("not valid JSON", out)
        self.assertFalse((self.root / "CLAUDE.md").exists())  # agent files untouched too

    def test_dry_run(self):
        _, out, _ = self.install("--enforce", "--dry-run")
        self.assertIn("create", out)
        self.assertFalse((self.root / ".claude").exists())


if __name__ == "__main__":
    unittest.main()

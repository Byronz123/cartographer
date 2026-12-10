"""Tests for v1.6 verification: external syntax checkers, `Next:` project checks, and the
proportional Law 3 reminder. External tools are simulated so every path runs everywhere;
the real-node test runs only when node is installed."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from helpers import TempProject, checkpoint_manager, run_main

cm = checkpoint_manager
HAS_NODE = shutil.which("node") is not None


class Completed:
    def __init__(self, rc, stderr=b"", stdout=b""):
        self.returncode = rc
        self.stderr = stderr
        self.stdout = stdout


class VerifyCase(TempProject):
    def verify(self, files, *extra):
        return run_main(cm, ["--verify", "--no-git", "--files", files, "--path", str(self.root)] + list(extra))


@unittest.skipUnless(HAS_NODE, "node not installed")
class TestRealNode(VerifyCase):
    def test_node_ok_error_jsx(self):
        self.write("esm.mjs", 'import x from "y";\nexport const a = 1;\n')
        self.write("ok.js", "const a = 1;\nmodule.exports = a;\n")
        self.write("bad.js", "const a = 1;\nconst b = (2;\n")
        self.write("view.js", "const el = <div>hi</div>;\n")
        code, out, _ = self.verify("esm.mjs,ok.js,bad.js,view.js")
        self.assertEqual(code, 1)
        self.assertIn("esm.mjs: node syntax OK", out)
        self.assertIn("ok.js: node syntax OK", out)
        self.assertIn("bad.js: node syntax error line 2: SyntaxError:", out)
        self.assertIn("const b = (2;", out)
        self.assertIn("view.js: looks like JSX", out)
        self.assertIn("2 ok, 1 failed, 1 skipped", out)


class TestSimulatedTools(VerifyCase):
    def run_with(self, name, content, rc, output, tool_path="/usr/bin/tool"):
        f = self.write(name, content)
        with mock.patch.object(cm, "_tool", return_value=tool_path), \
                mock.patch.object(cm.subprocess, "run", return_value=Completed(rc, output.encode())) as run:
            status, msg = cm.verify_file(f)
        return status, msg, run

    def test_php_error(self):
        status, msg, run = self.run_with(
            "a.php", "<?php\nfunction f( {\n", 255,
            "PHP Parse error:  syntax error, unexpected token \"{\" in /tmp/a.php on line 2\nErrors parsing /tmp/a.php\n")
        self.assertEqual(status, "fail")
        self.assertIn("php syntax error line 2: PHP Parse error:", msg)
        self.assertIn("function f( {", msg)
        self.assertEqual(run.call_args[0][0][1:3], ["-l", str(self.root / "a.php")])

    def test_ruby_error(self):
        status, msg, _ = self.run_with("a.rb", "def f\n  if x\n", 1,
                                       "a.rb:3: syntax error, unexpected end-of-input, expecting `end'\n")
        self.assertEqual(status, "fail")
        self.assertIn("ruby syntax error line 3: a.rb:3: syntax error", msg)
        self.assertIn("if x", msg)  # line 3 is past the end: clamped to the last code line

    def test_bash_error(self):
        status, msg, _ = self.run_with("a.sh", "echo ok\nif then\n", 2,
                                       "a.sh: line 2: syntax error near unexpected token `then'\n")
        self.assertEqual(status, "fail")
        self.assertIn("bash syntax error line 2:", msg)
        self.assertIn("if then", msg)

    def test_gofmt_error(self):
        status, msg, _ = self.run_with("a.go", "package a\nfunc f() {\n", 2,
                                       "a.go:3:1: expected '}', found 'EOF'\n")
        self.assertEqual(status, "fail")
        self.assertIn("gofmt syntax error line 3:", msg)

    def test_success(self):
        status, msg, _ = self.run_with("a.rb", "puts 1\n", 0, "Syntax OK\n")
        self.assertEqual((status, msg), ("ok", "ruby syntax OK"))

    def test_missing_tool_is_skip_not_fail(self):
        f = self.write("a.php", "<?php echo 1;\n")
        with mock.patch.object(cm, "_tool", return_value=None):
            status, msg = cm.verify_file(f)
        self.assertEqual(status, "skip")
        self.assertIn("php not installed", msg)

    def test_timeout_is_skip(self):
        f = self.write("a.rb", "puts 1\n")
        with mock.patch.object(cm, "_tool", return_value="/usr/bin/ruby"), \
                mock.patch.object(cm.subprocess, "run", side_effect=subprocess.TimeoutExpired("ruby", 30)):
            status, msg = cm.verify_file(f)
        self.assertEqual(status, "skip")
        self.assertIn("timed out", msg)

    def test_windows_wsl_bash_is_ignored(self):
        with mock.patch.object(cm.shutil, "which", return_value=r"C:\Windows\System32\bash.exe"), \
                mock.patch.object(cm.os, "name", "nt"):
            self.assertIsNone(cm._tool("bash"))
        with mock.patch.object(cm.shutil, "which", return_value=r"C:\Program Files\Git\bin\bash.exe"), \
                mock.patch.object(cm.os, "name", "nt"):
            self.assertEqual(cm._tool("bash"), r"C:\Program Files\Git\bin\bash.exe")

    def test_unknown_type_still_skipped(self):
        f = self.write("notes.yaml", "a: 1\n")
        self.assertEqual(cm.verify_file(f), ("skip", "no validator for this type"))


class TestVerifySummary(VerifyCase):
    def test_next_lists_project_checks(self):
        self.write("package.json", json.dumps({"scripts": {"test": "jest", "lint": "eslint ."}}))
        self.write("a.py", "x = 1\n")
        code, out, _ = self.verify("a.py")
        self.assertEqual(code, 0)
        self.assertIn("Next: run the project checks too → `npm run lint`; `npm test`", out)
        self.assertNotIn("checkpoint_manager.py", out.split("Next:")[1])

    def test_no_next_line_without_manifests(self):
        self.write("a.py", "x = 1\n")
        _, out, _ = self.verify("a.py")
        self.assertNotIn("Next:", out)

    def test_law3_reminder_threshold(self):
        for i in range(3):
            self.write(f"m{i}.py", "x = 1\n")
        self.write("README.md", "# x\n")
        _, out, _ = self.verify("m0.py,m1.py,README.md")
        self.assertNotIn("without .cartographer_state.md", out)  # only 2 code files
        _, out, _ = self.verify("m0.py,m1.py,m2.py")
        self.assertIn("3 code files changed without .cartographer_state.md", out)
        self.assertNotIn("Ask the user", out)

    def test_state_file_question_only_when_it_exists(self):
        self.write("a.py", "x = 1\n")
        run_main(cm, ["--init", "obj", "--path", str(self.root)])
        _, out, _ = self.verify("a.py")
        self.assertIn("Ask the user: keep .cartographer_state.md", out)
        self.assertNotIn("without .cartographer_state.md", out)

    def test_failures_stop_before_next(self):
        self.write("package.json", json.dumps({"scripts": {"test": "jest"}}))
        self.write("bad.py", "def f(:\n")
        code, out, _ = self.verify("bad.py")
        self.assertEqual(code, 1)
        self.assertNotIn("Next:", out)


class TestSkillDocument(unittest.TestCase):
    """SKILL.md must keep the proportional thresholds the scripts implement."""

    def test_thresholds_are_consistent(self):
        text = (Path(__file__).resolve().parent.parent / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("**more than 5 steps**", text)
        self.assertIn("**3 or more files**", text)
        self.assertIn("even if tests already passed", text)
        self.assertEqual(cm.LAW3_FILE_THRESHOLD, 3)
        ref = (Path(__file__).resolve().parent.parent / "references" / "REFERENCE.md").read_text(encoding="utf-8")
        for tool in ("node --check", "php -l", "ruby -c", "bash -n", "gofmt -e"):
            self.assertIn(tool, ref)
        self.assertLessEqual(len(text), 3000, "SKILL.md is loaded on every use: keep it under 3,000 chars")
        # a Law may yield to the user's explicit request, so the agent never refuses the user
        self.assertIn("or when the user asks (say which)", text)


if __name__ == "__main__":
    unittest.main()

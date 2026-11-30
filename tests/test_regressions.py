"""Regression tests: one test per bug found during the v1.3.1 audit."""

import unittest

from helpers import TempProject, checkpoint_manager, map_workspace, run_main

import surgical_read  # noqa: E402  (scripts/ is on sys.path via helpers)

BOM = b"\xef\xbb\xbf"


class TestMapRegressions(TempProject):
    def scan(self, *extra):
        return run_main(map_workspace, ["--path", str(self.root), "--engine", "python"] + list(extra))

    def test_utf8_bom_python_file_is_not_a_syntax_error(self):
        (self.root / "bom.py").write_bytes(BOM + b"def bom(a: int) -> int:\n    return a\n")
        (self.root / "bom.md").write_bytes(BOM + b"# Heading\n")
        code, out, _ = self.scan()
        self.assertEqual(code, 0)
        self.assertIn("def bom(a: int) -> int [L1-2]", out)
        self.assertIn("# Heading [L1]", out)
        self.assertNotIn("syntax error", out)

    def test_syntax_warnings_do_not_leak_to_stderr(self):
        self.write("warn.py", 'x = "\\d"\ndef f(): pass\n')
        code, out, err = self.scan()
        self.assertEqual(code, 0)
        self.assertNotIn("SyntaxWarning", err)
        self.assertIn("def f() [L1]".replace("L1", "L2"), out)

    def test_pathologically_nested_file_does_not_crash(self):
        self.write("deep.py", "x = " + "-" * 200000 + "1\n")
        self.write("ok.py", "def fine(): pass\n")
        code, out, _ = self.scan()
        self.assertEqual(code, 0)
        self.assertIn("too deeply nested to parse", out)
        self.assertIn("def fine() [L1]", out)

    def test_query_searches_beyond_default_depth(self):
        self.write("a/b/c/d/e/f/deep_target.py", "def zebra_unicorn(): pass\n")
        code, out, _ = self.scan("--query", "zebra unicorn")
        self.assertEqual(code, 0)
        self.assertIn("a/b/c/d/e/f/deep_target.py", out)
        _, out, _ = self.scan("--query", "zebra unicorn", "--depth", "2")
        self.assertIn("No file matched", out)

    def test_negative_depth_rejected(self):
        code, _, err = self.scan("--depth", "-1")
        self.assertEqual(code, 2)
        self.assertIn("--depth must be >= 0", err)


class TestCheckpointRegressions(TempProject):
    def cm(self, *args):
        return run_main(checkpoint_manager, list(args) + ["--path", str(self.root)])

    def sections(self):
        text = (self.root / ".cartographer_state.md").read_text(encoding="utf-8")
        return checkpoint_manager.parse_state(text)[1]

    def test_newlines_cannot_inject_sections(self):
        self.cm("--init", "goal\n## Next Steps\n- injected")
        self.cm("--update", "--note", "a\n## Objective\nHACK", "--done", "x\n## Archive")
        secs = self.sections()
        self.assertEqual(list(secs), checkpoint_manager.SECTIONS)
        self.assertEqual(secs["Objective"], "goal ## Next Steps - injected")
        self.assertEqual(checkpoint_manager.items(secs["Architecture Notes"]), ["a ## Objective HACK"])

    def test_braces_in_objective_and_template(self):
        code, _, _ = self.cm("--init", "fix {user} and {0} handling")
        self.assertEqual(code, 0)
        self.assertIn("fix {user} and {0} handling", self.sections()["Objective"])

    def test_atomic_write_leaves_no_temp_files(self):
        self.cm("--init", "x")
        for i in range(5):
            self.cm("--update", "--done", f"s{i}")
        leftovers = [p.name for p in self.root.iterdir() if p.name.endswith(".tmp")]
        self.assertEqual(leftovers, [])

    def test_state_file_with_bom_is_read(self):
        self.cm("--init", "obj")
        path = self.root / ".cartographer_state.md"
        path.write_bytes(BOM + path.read_bytes())
        code, out, _ = self.cm("--update", "--done", "step")
        self.assertEqual(code, 0)
        self.assertEqual(list(self.sections()), checkpoint_manager.SECTIONS)

    def test_root_cause_pointer_for_eof_errors(self):
        """Python <= 3.9 reports 'unexpected EOF' one line past the end of the file."""
        path = self.write("eof.py", "def f(x):\n    return (x +\n\n")
        pointer = checkpoint_manager._pointer(path, 4, 1)
        code_line, caret_line = pointer.strip("\n").split("\n")
        self.assertEqual(code_line.strip(), "return (x +")
        # caret sits right after the last character, where the missing ')' belongs
        self.assertEqual(caret_line.index("^"), code_line.index("+") + 1)

    def test_verify_accepts_bom_and_coding_cookie(self):
        (self.root / "bom.py").write_bytes(BOM + b"x = 1\n")
        (self.root / "latin.py").write_bytes(b"# -*- coding: latin-1 -*-\ns = '\xe9'\n")
        (self.root / "warn.py").write_bytes(b'x = "\\d"\n')
        code, out, err = self.cm("--verify", "--no-git", "--files", "bom.py,latin.py,warn.py")
        self.assertEqual(code, 0, out)
        self.assertIn("3 ok, 0 failed", out)
        self.assertNotIn("SyntaxWarning", err)


class TestSurgicalRegressions(TempProject):
    def read(self, *args):
        return run_main(surgical_read, list(args))

    def test_continue_hint_never_points_backwards(self):
        self.write("s.txt", "a\nb\nc\nd\n")
        _, out, _ = self.read("--file", str(self.root / "s.txt"), "--start", "1", "--end", "2",
                              "--context", "5", "--max-lines", "2")
        self.assertNotIn("Continue with", out)
        self.assertIn("target fully shown", out)

    def test_symbol_lookup_in_file_with_syntax_error(self):
        self.write("broken.py", "class A:\n    def ok(self):\n        return 1\n\n    def bad(:\n")
        code, out, _ = self.read("--file", str(self.root / "broken.py"), "--symbol", "A.ok", "--context", "0")
        self.assertEqual(code, 0)
        self.assertIn("target 2-3", out)
        self.assertIn("range found by indentation", out)
        # The note must not leak into the next call.
        self.write("good.py", "def g():\n    pass\n")
        _, out, _ = self.read("--file", str(self.root / "good.py"), "--symbol", "g")
        self.assertNotIn("indentation", out)

    def test_duplicate_definitions_explain_how_to_pick_one(self):
        self.write("p.py", "class C:\n    @property\n    def v(self): return 1\n\n"
                   "    @v.setter\n    def v(self, x): pass\n")
        code, out, _ = self.read("--file", str(self.root / "p.py"), "--symbol", "C.v")
        self.assertEqual(code, 1)
        self.assertIn("defined 2 times", out)
        self.assertIn("C.v [L2-3]", out)
        self.assertIn("C.v [L5-6]", out)

    def test_bom_file_line_numbers_match_map(self):
        (self.root / "b.py").write_bytes(BOM + b"def f():\n    pass\n")
        _, out, _ = self.read("--file", str(self.root / "b.py"), "--start", "1", "--end", "1", "--context", "0")
        self.assertIn("1 | def f():", out)


if __name__ == "__main__":
    unittest.main()

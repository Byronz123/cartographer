"""Tests for scripts/checkpoint_manager.py."""

import sys
import unittest

from helpers import HAS_GIT, TempProject, checkpoint_manager, run_main

import map_workspace

STATE = ".cartographer_state.md"


class CheckpointCase(TempProject):
    def cm(self, *args):
        return run_main(checkpoint_manager, list(args) + ["--path", str(self.root)])

    def state(self):
        return (self.root / STATE).read_text(encoding="utf-8")

    def section(self, name):
        _, sections = checkpoint_manager.parse_state(self.state())
        return sections[name]


class TestInitStatusClean(CheckpointCase):
    def test_status_without_state(self):
        code, out, _ = self.cm("--status")
        self.assertEqual(code, 1)
        self.assertIn("Nothing to restore", out)

    def test_init_creates_all_sections(self):
        code, _, _ = self.cm("--init", "Ship feature X")
        self.assertEqual(code, 0)
        text = self.state()
        for section in checkpoint_manager.SECTIONS:
            self.assertIn(f"## {section}", text)
        self.assertIn("Ship feature X", text)
        code, out, _ = self.cm("--status")
        self.assertEqual(code, 0)
        self.assertIn("Ship feature X", out)

    def test_init_refuses_overwrite_without_force(self):
        self.cm("--init", "First")
        code, out, _ = self.cm("--init", "Second")
        self.assertEqual(code, 1)
        self.assertIn("already exists", out)
        self.assertIn("First", self.state())
        code, _, _ = self.cm("--init", "Second", "--force")
        self.assertEqual(code, 0)
        self.assertIn("Second", self.state())

    def test_empty_objective_rejected(self):
        code, out, _ = self.cm("--init", "   ")
        self.assertEqual(code, 2)
        self.assertIn("must not be empty", out)

    def test_clean(self):
        self.cm("--init", "x")
        code, _, _ = self.cm("--clean")
        self.assertEqual(code, 0)
        self.assertFalse((self.root / STATE).exists())
        code, out, _ = self.cm("--clean")
        self.assertEqual(code, 0)
        self.assertIn("No .cartographer_state.md", out)

    def test_bad_path(self):
        code, out, _ = run_main(checkpoint_manager, ["--status", "--path", str(self.root / "none")])
        self.assertEqual(code, 2)
        self.assertIn("not a directory", out)


class TestUpdate(CheckpointCase):
    def setUp(self):
        super().setUp()
        self.cm("--init", "Objective")

    def test_update_requires_state(self):
        (self.root / STATE).unlink()
        code, out, _ = self.cm("--update", "--done", "x")
        self.assertEqual(code, 1)
        self.assertIn("--init", out)

    def test_update_requires_fields(self):
        code, out, _ = self.cm("--update")
        self.assertEqual(code, 1)
        self.assertIn("nothing to update", out)

    def test_plan_progression(self):
        self.cm("--update", "--next", "A;B;C")
        self.assertEqual(self.section("Current Active Step"), "A")
        self.cm("--update", "--done", "A")
        self.assertEqual(self.section("Current Active Step"), "B")
        self.assertEqual(self.section("Next Steps"), "- B\n- C")
        self.assertIn("] A", self.section("Completed Steps"))
        self.cm("--update", "--done", "b")  # case-insensitive match
        self.cm("--update", "--done", "C")
        self.assertEqual(self.section("Current Active Step"), "_Not started._")
        self.assertEqual(checkpoint_manager.items(self.section("Next Steps")), [])
        self.assertEqual(len(checkpoint_manager.items(self.section("Completed Steps"))), 3)

    def test_explicit_active(self):
        self.cm("--update", "--next", "A;B", "--active", "Investigating bug")
        self.assertEqual(self.section("Current Active Step"), "Investigating bug")

    def test_files_dedupe_and_normalize(self):
        self.cm("--update", "--files", "src\\a.py, ./b.json,src/a.py")
        self.cm("--update", "--files", "src/a.py,c.md")
        files = checkpoint_manager.items(self.section("Modified Files"))
        self.assertEqual(files, ["src/a.py", "./b.json", "c.md"])

    def test_notes_persist_and_header_updates(self):
        self.cm("--update", "--note", "Use httpx; requests rejected")
        self.assertIn("- Use httpx; requests rejected", self.section("Architecture Notes"))
        self.assertIn("**Last Updated:**", self.state())

    def test_roundtrip_preserves_custom_section(self):
        path = self.root / STATE
        path.write_text(self.state() + "\n## Open Questions\n\n- Which DB?\n", encoding="utf-8")
        self.cm("--update", "--done", "x")
        self.assertIn("## Open Questions", self.state())
        self.assertIn("Which DB?", self.state())


class TestVerify(CheckpointCase):
    def test_no_files(self):
        code, out, _ = self.cm("--verify", "--no-git")
        self.assertEqual(code, 0)
        self.assertIn("No files to verify", out)

    def test_detects_python_and_json_errors(self):
        self.write("ok.py", "x = 1\n")
        self.write("bad.py", "def f(:\n")
        self.write("ok.json", '{"a": 1}')
        self.write("bad.json", '{"a": }')
        code, out, _ = self.cm("--verify", "--no-git", "--files", "ok.py,bad.py,ok.json,bad.json")
        self.assertEqual(code, 1)
        self.assertIn("bad.py: SyntaxError line 1", out)
        self.assertIn("bad.json: JSON error line 1", out)
        self.assertIn("2 ok, 2 failed", out)

    def test_state_files_verified_and_missing_skipped(self):
        self.cm("--init", "x")
        self.write("a.py", "print('hi')\n")
        self.cm("--update", "--files", "a.py,gone.py,notes.yaml")
        self.write("notes.yaml", "a: 1\n")
        code, out, _ = self.cm("--verify", "--no-git")
        self.assertEqual(code, 0)
        self.assertIn("a.py: python syntax OK", out)
        self.assertIn("gone.py: missing", out)
        self.assertIn("notes.yaml: no validator", out)
        self.assertIn("keep .cartographer_state.md", out)

    def test_bom_json_and_ipynb(self):
        (self.root / "bom.json").write_bytes(b'\xef\xbb\xbf{"a": 1}')
        self.write("nb.ipynb", '{"cells": []}')
        code, _, _ = self.cm("--verify", "--no-git", "--files", "bom.json,nb.ipynb")
        self.assertEqual(code, 0)

    @unittest.skipIf(sys.version_info < (3, 11), "tomllib needs Python 3.11+")
    def test_toml(self):
        self.write("good.toml", 'a = 1\n')
        self.write("bad.toml", 'a = \n')
        code, out, _ = self.cm("--verify", "--no-git", "--files", "good.toml,bad.toml")
        self.assertEqual(code, 1)
        self.assertIn("good.toml: valid TOML", out)
        self.assertIn("bad.toml: TOML error", out)

    @unittest.skipUnless(HAS_GIT, "git not installed")
    def test_git_auto_detect(self):
        self.write("tracked.py", "x = 1\n")
        self.init_git()
        self.write("tracked.py", "def broken(:\n")
        self.write("untracked.json", "{bad")
        self.cm("--init", "x")
        code, out, _ = self.cm("--verify")
        self.assertEqual(code, 1)
        self.assertIn("tracked.py [git]: SyntaxError", out)
        self.assertIn("untracked.json [git]: JSON error", out)
        self.assertNotIn(f"{STATE} [git]", out)
        code, out, _ = self.cm("--verify", "--no-git")
        self.assertEqual(code, 0)
        self.assertIn("No files to verify", out)

    def test_git_unavailable_message(self):
        if HAS_GIT:
            # A temp dir outside any repo: git reports "not a repository".
            code, out, _ = self.cm("--verify")
            if "auto-detected from git" in out:
                self.skipTest("temp dir is inside a git work tree on this machine")
            self.assertIn("git not available", out)


class TestProjectNotes(CheckpointCase):
    def test_learn_forget_status_and_map(self):
        self.write("app/orders.py", "def place_order():\n    pass\n")
        code, out, _ = self.cm("--learn", "order flow: app/orders.py:place_order → app/db.py:insert")
        self.assertEqual(code, 0)
        self.assertIn("Noted (1/40)", out)
        self.assertIn("Already noted", self.cm("--learn", "ORDER flow: app/orders.py:place_order → app/db.py:insert")[1])
        self.cm("--learn", "prices are integer cents, never float")
        code, out, _ = self.cm("--status")
        self.assertEqual(code, 1)  # no task state, but the notes are still shown
        self.assertIn("## Project notes (2)", out)
        self.assertIn("⚠ stale? missing: app/db.py", out)
        self.assertNotIn("missing: app/orders.py", out)
        _, mapped, _ = run_main(map_workspace, ["--path", str(self.root), "--query", "place order"])
        self.assertIn("## Project Notes (matching)", mapped)
        self.assertIn("order flow", mapped)
        self.assertNotIn("integer cents", mapped)
        self.assertNotIn(".cartographer_notes.md`", mapped.split("## Project Notes")[0])  # never ranked as a file
        self.assertEqual(self.cm("--forget", "o")[0], 2)  # matches both: refuse
        self.assertIn("Forgot: prices", self.cm("--forget", "cents")[1])
        self.cm("--forget", "order flow")
        self.assertFalse((self.root / ".cartographer_notes.md").exists())

    def test_note_limit(self):
        for i in range(40):
            self.cm("--learn", f"fact {i}")
        code, out, _ = self.cm("--learn", "one more")
        self.assertEqual(code, 2)
        self.assertIn("40 notes is the limit", out)


@unittest.skipUnless(HAS_GIT, "git not installed")
class TestReview(CheckpointCase):
    def base(self):
        self.write("app/calc.py", "def total(a, b):\n    return a + b\n")
        self.write("app/report.py", "from app.calc import total\n\ndef report():\n    return total(1, 2)\n")
        self.write("tests/test_calc.py", "from app.calc import total\n\ndef test_total():\n    assert total(1, 2) == 3\n")
        self.init_git()

    def test_flags_callers_and_suggestions(self):
        self.base()
        self.write("app/calc.py", "def total(a, b, rate=1):\n"
                                  "    # TODO: rounding\n"
                                  "    breakpoint()\n"
                                  "    try:\n        return (a + b) * rate\n    except:\n        return 0\n"
                                  "\nAPI_KEY = \"sk-live-abcdef1234567890\"\n")
        code, out, _ = self.cm("--verify")
        self.assertEqual(code, 0)
        self.assertIn("app/calc.py:L2 new TODO/FIXME", out)
        self.assertIn("app/calc.py:L3 debugger left in", out)
        self.assertIn("app/calc.py:L6 error swallowed", out)
        self.assertIn("app/calc.py:L9 security: possible hard-coded secret", out)
        self.assertNotIn("abcdef1234567890", out)  # the secret itself is never printed
        self.assertIn("`total` [L1] signature line changed; uses in unchanged files: app/report.py:L1", out)
        self.assertIn("Suggestions to offer the user", out)
        self.assertIn("Tests for `app/calc.py` unchanged", out)

    def test_clean_change_and_strings_do_not_flag(self):
        self.base()
        self.write("app/calc.py", "def total(a, b):\n"
                                  "    msg = 'TODO: breakpoint() in a string is not a task'\n"
                                  "    return a + b\n")
        _, out, _ = self.cm("--verify")
        self.assertIn("no red flags", out)
        self.assertNotIn("signature line changed", out)  # body change keeps the contract

    def test_decorated_signature_change_is_found(self):
        self.write("app/calc.py", "import functools\n\n@functools.lru_cache\ndef total(a, b):\n    return a + b\n")
        self.write("app/report.py", "from app.calc import total\n\ndef report():\n    return total(1, 2)\n")
        self.init_git()
        self.write("app/calc.py", "import functools\n\n@functools.lru_cache\ndef total(a, b, c):\n    return a + b + c\n")
        _, out, _ = self.cm("--verify")
        self.assertIn("`total` [L4] signature line changed; uses in unchanged files: app/report.py:L1", out)

    def test_new_file_and_no_review_flag(self):
        self.base()
        self.write("app/extra.py", "def helper():\n    return 1\n")
        _, out, _ = self.cm("--verify")
        self.assertIn("No test imports `app/extra.py`", out)
        _, out, _ = self.cm("--verify", "--no-review")
        self.assertNotIn("Review of your diff", out)


if __name__ == "__main__":
    unittest.main()

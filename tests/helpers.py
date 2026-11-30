"""Shared helpers for the Cartographer test suite (standard library only)."""

import contextlib
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import os

# Tests must never read or write the user's real scan cache. Cache tests opt in
# explicitly with a temporary CARTOGRAPHER_CACHE_DIR.
os.environ["CARTOGRAPHER_NO_CACHE"] = "1"
os.environ["CARTOGRAPHER_NO_LOG"] = "1"  # same for the task event log

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import checkpoint_manager  # noqa: E402
import map_workspace  # noqa: E402

HAS_GIT = shutil.which("git") is not None


def run_main(module, argv):
    """Run module.main(argv); return (exit_code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = module.main(argv)
    return code, out.getvalue(), err.getvalue()


def git(root, *args):
    subprocess.run(
        ["git", "-c", "user.email=test@example.com", "-c", "user.name=Test",
         "-c", "commit.gpgsign=false", "-c", "init.defaultBranch=main"] + list(args),
        cwd=str(root), check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )


class TempProject(unittest.TestCase):
    """Test case with a fresh temporary project directory in self.root."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, rel, content=""):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def init_git(self, commit=True):
        git(self.root, "init", "-q")
        if commit:
            git(self.root, "add", "-A")
            git(self.root, "commit", "-q", "-m", "init", "--allow-empty")

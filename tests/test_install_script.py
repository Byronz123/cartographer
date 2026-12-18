"""install.sh: fresh install, update in place, project setup, and refusal to overwrite."""

import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from helpers import HAS_GIT, TempProject, git

ROOT = Path(__file__).resolve().parent.parent
SH = shutil.which("sh")


@unittest.skipUnless(HAS_GIT and SH and os.name != "nt", "needs git and a POSIX sh")
class TestInstallScript(TempProject):
    def source(self, tag):
        """A local repository holding the skill, tagged `tag` (no network)."""
        src = self.root / "src"
        if not src.exists():
            src.mkdir()
            for part in ("scripts", "assets", "references", "SKILL.md"):
                p = ROOT / part
                if p.is_dir():
                    shutil.copytree(p, src / part, ignore=shutil.ignore_patterns("__pycache__"))
                else:
                    shutil.copy2(p, src / part)
            git(src, "init", "-q")
            git(src, "add", "-A")
            git(src, "commit", "-q", "-m", "skill")
        else:
            (src / "SKILL.md").write_text((src / "SKILL.md").read_text() + "\n<!-- next -->\n")
            git(src, "commit", "-q", "-am", "next")
        git(src, "tag", tag)
        return src

    def install(self, *args, ok=True):
        env = dict(os.environ, CARTOGRAPHER_REPO=(self.root / "src").as_uri(), HOME=str(self.root / "home"),
                   PATH=os.environ.get("PATH", ""))
        (self.root / "home").mkdir(exist_ok=True)
        done = subprocess.run([SH, str(ROOT / "install.sh"), *args], env=env, capture_output=True, text=True,
                              cwd=self.root, timeout=120)
        if ok:
            self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
        return done

    def test_fresh_install_picks_the_latest_tag_then_updates(self):
        self.source("v1.2.0")
        out = self.install().stdout
        skill = self.root / "home/.claude/skills/cartographer"
        self.assertIn("Installing Cartographer v1.2.0", out)
        self.assertTrue((skill / "SKILL.md").is_file())
        self.assertIn("cartographer ", out)  # map_workspace.py --version ran
        self.source("v1.10.0")  # numeric order: 1.10 is newer than 1.2
        out = self.install().stdout
        self.assertIn("Updating", out)
        self.assertIn("v1.10.0", out)
        self.assertIn("<!-- next -->", (skill / "SKILL.md").read_text())

    def test_project_install_writes_agent_rules(self):
        self.source("v1.0.0")
        project = self.root / "app"
        project.mkdir()
        self.install("--project", str(project), "--agents", "agents")
        self.assertTrue((project / ".agents/skills/cartographer/SKILL.md").is_file())
        self.assertIn("cartographer:start", (project / "AGENTS.md").read_text())

    def test_refuses_to_overwrite_a_foreign_folder(self):
        self.source("v1.0.0")
        target = self.root / "mine"
        target.mkdir()
        (target / "notes.txt").write_text("keep me")
        done = self.install("--dir", str(target), ok=False)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("is not a Cartographer clone", done.stderr)
        self.assertEqual((target / "notes.txt").read_text(), "keep me")

    def test_unknown_option(self):
        done = self.install("--bogus", ok=False)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("unknown option", done.stderr)


if __name__ == "__main__":
    unittest.main()

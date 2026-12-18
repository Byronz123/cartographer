"""Tests for scripts/map_workspace.py."""

import json
import unittest

from helpers import HAS_GIT, TempProject, map_workspace, run_main


class TestBasics(TempProject):
    def test_invalid_path_returns_2(self):
        code, _, err = run_main(map_workspace, ["--path", str(self.root / "nope")])
        self.assertEqual(code, 2)
        self.assertIn("not a directory", err)

    def test_ignores_heavy_dirs_and_binaries(self):
        self.write("app.py", "x = 1\n")
        self.write("node_modules/pkg/index.js", "export function hidden() {}\n")
        self.write(".venv/lib/site.py", "def hidden(): pass\n")
        self.write("logo.png", "binary")
        self.write(".cartographer_state.md", "# state")
        code, out, _ = run_main(map_workspace, ["--path", str(self.root)])
        self.assertEqual(code, 0)
        self.assertIn("app.py", out)
        for hidden in ("node_modules", ".venv", "logo.png", "hidden", ".cartographer_state.md"):
            self.assertNotIn(hidden, out)

    def test_gitignore_rules(self):
        self.write(".gitignore", "secret/\n*.log\n/generated.py\n!keep.log\n")
        self.write("secret/key.py", "def leak(): pass\n")
        self.write("debug.log", "x")
        self.write("keep.log", "x")
        self.write("generated.py", "def gen(): pass\n")
        self.write("sub/generated.py", "def kept(): pass\n")
        _, out, _ = run_main(map_workspace, ["--path", str(self.root)])
        self.assertNotIn("leak", out)
        self.assertNotIn("debug.log", out)
        self.assertIn("keep.log", out)
        self.assertNotIn("def gen", out)
        self.assertIn("def kept", out)

    def test_depth_limit(self):
        self.write("a/b/c/deep.py", "def deep(): pass\n")
        _, out, _ = run_main(map_workspace, ["--path", str(self.root), "--depth", "1"])
        self.assertIn("a/", out)
        self.assertNotIn("deep", out)

    def test_truncation(self):
        for i in range(60):
            self.write(f"m{i}.py", "\n".join(f"def f{j}(a, b): pass" for j in range(20)))
        _, out, _ = run_main(map_workspace, ["--path", str(self.root), "--max-tokens", "1500"])
        self.assertIn("Output truncated", out)
        self.assertLess(len(out), 1800)
        self.assertEqual(out.split("Output truncated")[0].count("```") % 2, 0)


class TestExtraction(TempProject):
    def scan(self):
        _, out, _ = run_main(map_workspace, ["--path", str(self.root)])
        return out

    def test_python_skeleton(self):
        self.write("svc.py", '"""Service module."""\n'
                   "class Repo:\n    \"\"\"Stores users.\"\"\"\n"
                   "    def __init__(self, db): pass\n"
                   "    def find(self, user_id, *, strict=False): pass\n"
                   "    def _private(self): pass\n"
                   "async def handler(req, **kw):\n    \"\"\"Handle request.\"\"\"\n")
        out = self.scan()
        self.assertIn("module — Service module.", out)
        self.assertIn("class Repo [L2-6] — Stores users.", out)
        self.assertIn(".def __init__(db) [L4]", out)
        self.assertIn(".def find(user_id, *, strict=False) [L5]", out)
        self.assertNotIn("_private", out)
        self.assertIn("async def handler(req, **kw) [L7-8] — Handle request.", out)

    def test_python_syntax_error_flagged(self):
        self.write("broken.py", "def f(:\n")
        self.assertIn("⚠ syntax error line 1", self.scan())

    def test_js_ts_go_rust_markdown(self):
        self.write("web/api.ts", "export function getUser(id: string) {}\n"
                   "export class Client {}\nexport interface User {}\n"
                   "export type Id = string\nexport const API = 1\nexport default function App() {}\n")
        self.write("srv/main.go", "package main\ntype Server struct {}\n"
                   "func (s *Server) Start(port int) {}\nfunc main() {}\n")
        self.write("lib/src/lib.rs", "pub struct Cfg {}\npub fn load(path: &str) {}\n")
        self.write("docs/guide.md", "# Guide\n## Install\n```\n# not heading\n```\n### deep\n")
        out = self.scan()
        for expected in ("export function getUser(id: string)", "export class Client",
                         "export interface User", "export type Id", "export const API",
                         "export default App", "struct Server", "func (s *Server) Start(port int)",
                         "struct Cfg", "fn load(path: &str)", "# Guide", "## Install"):
            self.assertIn(expected, out)
        self.assertNotIn("not heading", out)
        self.assertNotIn("deep", out)

    def test_manifests(self):
        self.write("package.json", json.dumps({
            "main": "dist/index.js", "bin": {"tool": "bin/cli.js"},
            "dependencies": {"react": "1"}, "devDependencies": {"vite": "1"},
            "scripts": {"test": "vitest", "lint": "eslint ."},
        }))
        self.write("pyproject.toml", '[project]\nname = "x"\ndependencies = [\n'
                   '  "requests>=2",\n  "rich[jupyter]",\n]\n[project.scripts]\nx = "x.cli:main"\n')
        self.write("go.mod", "module example.com/app\n\nrequire (\n\tgithub.com/gin-gonic/gin v1.9.0\n)\n")
        self.write("Cargo.toml", '[dependencies]\nserde = "1"\n[dev-dependencies]\ntokio = "1"\n')
        out = self.scan()
        for expected in ("deps: react", "dev: vite", "deps: requests, rich", "module: example.com/app",
                         "github.com/gin-gonic/gin", "deps: serde", "dev: tokio",
                         "`main` → dist/index.js", "`bin.tool` → bin/cli.js",
                         "console script `x` → x.cli:main", "`npm test`", "`npm run lint`",
                         "`go test ./...`", "`cargo check`"):
            self.assertIn(expected, out)

    def test_broken_package_json(self):
        self.write("package.json", "{not json")
        self.assertIn("could not parse manifest", self.scan())


class TestSignalsAndGraph(TempProject):
    def build_python_project(self):
        self.write("app/__init__.py", "")
        self.write("app/models.py", "class User: pass\n")
        self.write("app/db.py", "from .models import User\n")
        self.write("app/routes.py", "from app.models import User\nfrom . import db\n")
        self.write("app/main.py", "import app.routes\nif __name__ == '__main__':\n    pass\n")
        self.write("tests/test_models.py", "from app.models import User\n")
        self.write("Dockerfile", "FROM python\n")

    def test_entry_points_and_signals(self):
        self.build_python_project()
        _, out, _ = run_main(map_workspace, ["--path", str(self.root)])
        self.assertIn("## Entry Points", out)
        self.assertIn("`app/main.py` (main guard, conventional name)", out)
        self.assertIn("Tests: 1 file(s)", out)
        self.assertIn("`Dockerfile`", out)
        self.assertIn("## Hotspots", out)
        self.assertIn("`app/models.py` ← 3 importers", out)

    def test_impact_python(self):
        self.build_python_project()
        code, out, _ = run_main(map_workspace, ["--path", str(self.root), "--impact", "app/models.py"])
        self.assertEqual(code, 0)
        self.assertIn("Direct importers (3): `app/db.py`, `app/routes.py`, `tests/test_models.py`", out)
        self.assertIn("Transitive importers (1): `app/main.py`", out)
        self.assertIn("Related tests: `tests/test_models.py`", out)

    def test_impact_related_tests_are_the_near_ones(self):
        self.build_python_project()
        self.write("tests/test_main.py", "import app.main\n")
        self.write("tests/test_routes.py", "import app.routes\n")
        _, out, _ = run_main(map_workspace, ["--path", str(self.root), "--impact", "app/models.py"])
        self.assertIn("Related tests: `tests/test_models.py`, `tests/test_routes.py` (+1 further away)", out)

    def test_impact_missing_file(self):
        self.write("a.py", "")
        _, out, _ = run_main(map_workspace, ["--path", str(self.root), "--impact", "ghost.py"])
        self.assertIn("not found in scan", out)

    def test_impact_js_relative_and_alias(self):
        self.write("src/utils/format.ts", "export function fmt() {}\n")
        self.write("src/utils/index.ts", "export * from './format'\n")
        self.write("src/a.tsx", "import { fmt } from './utils/format.js'\n")
        self.write("src/b.ts", "import { fmt } from '@/utils'\nconst x = require('./a')\n")
        self.write("src/c.ts", "import {\n  fmt,\n} from \"./utils/format\"\n")
        _, out, _ = run_main(map_workspace, ["--path", str(self.root),
                                             "--impact", "src/utils/format.ts,src/a.tsx"])
        self.assertIn("`src/a.tsx`, `src/c.ts`, `src/utils/index.ts`", out)
        self.assertIn("Transitive importers (1): `src/b.ts`", out)
        self.assertIn("Direct importers (1): `src/b.ts`", out)

    def test_impact_go_packages(self):
        self.write("go.mod", "module example.com/app\n")
        self.write("internal/store/store.go", "package store\nfunc Get() {}\n")
        self.write("cmd/api/main.go", 'package main\nimport (\n\t"fmt"\n\ts "example.com/app/internal/store"\n)\n'
                   "func main() {}\n")
        _, out, _ = run_main(map_workspace, ["--path", str(self.root), "--impact", "internal/store/store.go"])
        self.assertIn("Direct importers (1): `cmd/api/main.go`", out)
        _, out, _ = run_main(map_workspace, ["--path", str(self.root)])
        self.assertIn("`cmd/api/main.go` (main function, conventional name)", out)


@unittest.skipUnless(HAS_GIT, "git not installed")
class TestChanged(TempProject):
    def test_changed_requires_git(self):
        self.write("a.py", "")
        code, _, err = run_main(map_workspace, ["--path", str(self.root), "--changed"])
        self.assertEqual(code, 2)
        self.assertIn("not a git repository", err)

    def test_changed_lists_only_changes_with_impact(self):
        self.write("lib/core.py", "def run(): pass\n")
        self.write("lib/use.py", "from lib.core import run\n")
        self.write("stable.py", "def stable(): pass\n")
        self.write("old.py", "x = 1\n")
        self.init_git()
        self.write("lib/core.py", "def run(fast=True): pass\n")
        self.write("new file.py", "def fresh(): pass\n")
        (self.root / "old.py").unlink()
        code, out, _ = run_main(map_workspace, ["--path", str(self.root), "--changed"])
        self.assertEqual(code, 0)
        self.assertIn("def run(fast=True) [L1]", out)
        self.assertIn("def fresh() [L1]", out)
        self.assertIn("**Deleted:** `old.py`", out)
        self.assertNotIn("def stable", out)
        self.assertIn("`lib/core.py` → importers: `lib/use.py`", out)

    def test_changed_against_ref_and_bad_ref(self):
        self.write("a.py", "x = 1\n")
        self.init_git()
        self.write("a.py", "x = 2\n")
        code, out, _ = run_main(map_workspace, ["--path", str(self.root), "--changed", "HEAD~0"])
        self.assertEqual(code, 0)
        self.assertIn("a.py", out)
        code, _, err = run_main(map_workspace, ["--path", str(self.root), "--changed", "no-such-ref"])
        self.assertEqual(code, 2)
        self.assertIn("could not diff", err)
        code, _, err = run_main(map_workspace, ["--path", str(self.root), "--changed=--output=x"])
        self.assertEqual(code, 2)
        self.assertIn("invalid git ref", err)

    def test_changed_clean_tree(self):
        self.write("a.py", "")
        self.init_git()
        _, out, _ = run_main(map_workspace, ["--path", str(self.root), "--changed"])
        self.assertIn("No changes detected", out)

    def test_changed_from_subdirectory(self):
        self.write("pkg/a.py", "x = 1\n")
        self.write("other/b.py", "y = 1\n")
        self.init_git()
        self.write("pkg/a.py", "x = 2\n")
        self.write("other/b.py", "y = 2\n")
        _, out, _ = run_main(map_workspace, ["--path", str(self.root / "pkg"), "--changed"])
        self.assertIn("a.py", out)
        self.assertNotIn("b.py", out)


if __name__ == "__main__":
    unittest.main()

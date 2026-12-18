"""Engine tests: Rust/Python parity, JSON contract validation, and safe fallback.

Parity tests run only when a cartographer-core binary is available:
$CARTOGRAPHER_CORE, <repo>/bin/, or <repo>/core/target/release/.
"""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from helpers import HAS_GIT, TempProject, map_workspace, run_main

REPO = Path(__file__).resolve().parent.parent
EXE = "cartographer-core" + (".exe" if os.name == "nt" else "")


def locate_core():
    env = os.environ.get("CARTOGRAPHER_CORE")
    for cand in ([Path(env)] if env else []) + [REPO / "bin" / EXE, REPO / "core" / "target" / "release" / EXE]:
        if cand.is_file():
            return cand
    return None


CORE = locate_core()


def strip_engine(text):
    return "\n".join(l for l in text.splitlines() if not l.startswith("**Engine:**"))


class TestValidator(unittest.TestCase):
    def good(self):
        return {
            "schema_version": 1, "engine": "rust", "engine_version": "1.2.0",
            "stats": {"dirs": 1, "files": 1, "skipped_dirs": 0, "langs": {".py": 1}},
            "entries": [[".", 0, ["a.py"]]],
            "files": {"a.py": {"symbols": ["def f()"], "imports": [["from", 1, "x", ["y"]], "./z"],
                               "main": False, "needs_python": False}},
        }

    def test_accepts_valid(self):
        version, entries, stats, files = map_workspace._validate_core(self.good())
        self.assertEqual(version, "1.2.0")
        self.assertEqual(files["a.py"]["imports"][0], ("from", 1, "x", ("y",)))

    def test_rejects_bad_documents(self):
        cases = []
        d = self.good(); d["schema_version"] = 2; cases.append(d)
        d = self.good(); d["files"] = {"../evil.py": d["files"]["a.py"]}; cases.append(d)
        d = self.good(); d["files"] = {"/etc/passwd": d["files"]["a.py"]}; cases.append(d)
        d = self.good(); d["files"] = {"C:/x.py": d["files"]["a.py"]}; cases.append(d)
        d = self.good(); d["entries"] = [["..", 1, ["a.py"]]]; cases.append(d)
        d = self.good(); d["entries"] = [[".", 0, ["sub/a.py"]]]; cases.append(d)
        d = self.good(); d["stats"]["files"] = True; cases.append(d)
        d = self.good(); d["files"]["a.py"]["main"] = "no"; cases.append(d)
        d = self.good(); d["files"]["a.py"]["imports"] = [["from", "1", "x", []]]; cases.append(d)
        d = self.good(); d["files"]["a.py"]["symbols"] = [1]; cases.append(d)
        cases.append([])
        for case in cases:
            with self.assertRaises(map_workspace.CoreError, msg=repr(case)[:120]):
                map_workspace._validate_core(case)


class TestFallback(TempProject):
    def setUp(self):
        super().setUp()
        self.write("app.py", "def run(x): pass\n")

    def test_broken_core_falls_back_in_auto(self):
        # sys.executable treats "scan" as a script name and exits non-zero.
        with mock.patch.object(map_workspace, "find_core", return_value=Path(sys.executable)):
            code, out, _ = run_main(map_workspace, ["--path", str(self.root)])
            self.assertEqual(code, 0)
            self.assertIn("python (rust engine skipped: exit code", out)
            self.assertIn("def run(x)", out)
            code, _, err = run_main(map_workspace, ["--path", str(self.root), "--engine", "rust"])
            self.assertEqual(code, 2)
            self.assertIn("--engine rust: exit code", err)

    def test_missing_core(self):
        with mock.patch.object(map_workspace, "find_core", return_value=None):
            code, out, _ = run_main(map_workspace, ["--path", str(self.root)])
            self.assertEqual(code, 0)
            self.assertIn("**Engine:** python", out)
            code, _, err = run_main(map_workspace, ["--path", str(self.root), "--engine", "rust"])
            self.assertEqual(code, 2)
            self.assertIn("cartographer-core not found", err)

    def test_python_engine_never_calls_core(self):
        with mock.patch.object(map_workspace, "find_core", side_effect=AssertionError("called")):
            code, out, _ = run_main(map_workspace, ["--path", str(self.root), "--engine", "python"])
        self.assertEqual(code, 0)

    def test_json_output(self):
        code, out, _ = run_main(map_workspace, ["--path", str(self.root), "--json", "--engine", "python"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["schema_version"], 1)
        self.assertEqual(data["files"]["app.py"]["symbols"], ["def run(x) [L1]"])
        code, _, err = run_main(map_workspace, ["--path", str(self.root), "--json", "--impact", "app.py"])
        self.assertEqual(code, 2)


@unittest.skipUnless(CORE, "cartographer-core binary not built")
class TestParity(TempProject):
    def setUp(self):
        super().setUp()
        self._env = mock.patch.dict(os.environ, {"CARTOGRAPHER_CORE": str(CORE)})
        self._env.start()

    def tearDown(self):
        self._env.stop()
        super().tearDown()

    def build_fixture(self):
        w = self.write
        w(".gitignore", "# comment\nsecret/\n*.log\n!keep.log\n/generated.py\n**/cache_*.json\ndocs/drafts/*\n")
        w("secret/key.py", "def leak(): pass\n")
        w("debug.log", "x"); w("keep.log", "x"); w("generated.py", "def gen(): pass\n")
        w("sub/generated.py", "def kept(): pass\n"); w("a/cache_1.json", "{}")
        w("docs/drafts/wip.md", "# WIP\n"); w("docs/guide.md", "# Guide\n## Install ##\n```\n# no\n```\n### deep\n")
        w("node_modules/x/index.js", "export function hidden() {}\n")
        w("pkg/__init__.py", '"""Package root."""\n')
        w("pkg/models.py", '"""Models.\n\nDetails."""\nclass User:\n    """\tTabbed  doc line."""\n'
          "    def __init__(self, a, b, c, d, e, f, *args, k=1, **kw): pass\n"
          "    def _hidden(self): pass\n    async def save(self, db): pass\n"
          f'def long():\n    """{"x" * 120}"""\n')
        w("pkg/db.py", "from .models import User\ntry:\n    import ujson as json\nexcept ImportError:\n    import json\n")
        w("pkg/routes.py", "from pkg.models import User\nfrom . import db\nif True:\n    from pkg import missing\n")
        w("pkg/main.py", "import pkg.routes\nif __name__ == '__main__':\n    pass\n")
        w("pkg/sigs.py", "import x\n\n\nclass Repo(Base, metaclass=Meta):  # c\n    \"\"\"Doc.\"\"\"\n\n"
          "    @property\n    def name(self) -> str: return 'x'\n\n"
          "    def find(self, uid: int, *, strict: bool = False, tag: str = \"a:)\") -> \"U | None\":\n"
          "        pass\n\n    async def save(\n        self,\n        db: \"S\",   # c\n        n: int = 3,\n"
          "    ) -> None:\n        pass\n\n\n@decorator(1)\n@other\n"
          "def top(a, b=(1, 2), *args, c: dict[str, int] = {\"k\": 1}, **kw) -> list[int]:\n"
          "    \"\"\"Do.\"\"\"\n    return []\n\n\ndef lam(f=lambda x: x + 1, s=r'\\'#', t=f\"{1}:\"): pass\n\n"
          "def café(ünï: str = 'é') -> 'ß': pass\n\n"
          "def cont(a, \\\n         b): pass\n\n"
          f"def big({', '.join(f'p{i}: int = {i}' for i in range(30))}): pass\n")
        w("pkg/typed.py", "type Alias = int\ndef ident[T](x: T) -> T:\n    return x\n")  # 3.12 syntax
        w("pkg/broken.py", "def f(:\n")
        w("pkg/crlf.py", "def a():\r\n    pass\r\ndef b(): pass\r\n")
        w("tests/test_models.py", "from pkg.models import User\n")
        w("src/utils/format.ts", "export function fmt(v: number) {}\nexport type Fmt<T> = T\nexport const enum Mode { A }\n")
        w("src/utils/index.ts", "export * from './format'\n")
        w("src/a.tsx", "import { fmt } from './utils/format.js'\nexport default class Page {}\n")
        w("src/b.ts", "import { fmt } from '@/utils'\nconst x = require('./a')\nconst y = import('./c')\n")
        w("src/c.ts", "import {\n  fmt,\n} from \"./utils/format\"\nexport abstract class Base {}\n")
        w("src/g.ts", "class Hono<\n  E = {},\n> {\n  route(p: string) {\n    return this\n  }\n}\n"
                      "type Req = Wrap<{\n  Body: string;\n}>\nfunction less(a, b) {\n  return a < b && b > 0\n}\n")
        w("src/r.js", "Reply.prototype.send = function (payload) {\n  return this\n}\n"
                      "res.json = function json (obj) {\n  return obj\n}\nmodule.exports = function build () {}\n")
        w("src/many.js", "\n".join(f"export function f{i}(a) {{}}" for i in range(40)))
        w("go.mod", "module example.com/app\n\ngo 1.22\n\nrequire (\n\tgithub.com/gin-gonic/gin v1.9.0\n)\n")
        w("internal/store/store.go", "package store\ntype Repo[T any] struct {}\ntype Reader interface {}\n"
          "func (r *Repo[T]) Get(id int) {}\n")
        w("cmd/api/main.go", 'package main\nimport (\n\t"fmt"\n\ts "example.com/app/internal/store"\n)\nfunc main() {}\n')
        w("crate/src/main.rs", "pub(crate) struct Cfg {}\npub async unsafe fn load<T>(p: &str) {}\n"
          "impl<T> Trait for Cfg {}\nfn main() {}\n")
        w("package.json", json.dumps({"main": "dist/index.js", "scripts": {"test": "vitest", "lint": "eslint"},
                                      "dependencies": {"react": "1"}}))
        w("pyproject.toml", '[project]\ndependencies = ["requests>=2", "ruff"]\n[project.scripts]\nx = "pkg.main:run"\n')
        w("Dockerfile", "FROM x\n"); w(".github/workflows/ci.yml", "on: push\n")
        w("ünïcødé/ñame.py", "def café(ü): pass\n")
        w("deep/a/b/c/d/e/deep.py", "def deep(): pass\n")
        (self.root / "big.py").write_text("x = 1\n" * 100000, encoding="utf-8")  # > 512 KB
        (self.root / "bad_utf8.py").write_bytes(b"def ok():\n    pass\n# \xff\xfe bad bytes\n")
        (self.root / "logo.png").write_bytes(b"\x89PNG")
        from lang_fixtures import LANG_FIXTURES
        for name, text in LANG_FIXTURES.items():
            w(f"langs/{name}", text)
        w("langs/Broken.java", "class B {\n  void f() {\n    String s = \"unterminated\n  }\n")
        (self.root / "bom.py").write_bytes(b"\xef\xbb\xbfdef bom(a: int) -> int:\n    return a\n")
        (self.root / "bom.md").write_bytes(b"\xef\xbb\xbf# Bom heading\n")
        (self.root / "bom.ts").write_bytes(b"\xef\xbb\xbfexport function bomFn() {}\n")
        w("nested.py", "x = " + "(" * 160 + "1" + ")" * 160 + "\ndef after(): pass\n")
        w("longline.py", "x = " + "-" * 20000 + "1\ndef after_long(): pass\n")
        w("warns.py", 'x = "\\d"\ndef w(): pass\n')
        (self.root / "empty_dir").mkdir()
        w("Makefile", "test:\n\tpytest\n")

    def both(self, *args):
        outs = []
        for engine in ("python", "rust"):
            code, out, err = run_main(map_workspace, ["--path", str(self.root), "--engine", engine] + list(args))
            self.assertEqual(code, 0, f"{engine} failed: {err}")
            outs.append(out)
        self.assertIn("rust (cartographer-core", outs[1])
        self.assertNotIn("rust engine skipped", outs[1])
        return outs

    def test_constants_match(self):
        out = subprocess.run([str(CORE), "constants"], stdout=subprocess.PIPE, check=True).stdout
        c = json.loads(out.decode("utf-8"))
        self.assertEqual(c["schema_version"], map_workspace.SCHEMA_VERSION)
        self.assertEqual(set(c["default_ignores"]), map_workspace.DEFAULT_IGNORES)
        self.assertEqual(set(c["ignored_files"]), map_workspace.IGNORED_FILES)
        self.assertEqual(set(c["binary_ext"]), map_workspace.BINARY_EXT)
        self.assertEqual(set(c["manifests"]), map_workspace.MANIFESTS)
        self.assertEqual(c["max_file_bytes"], map_workspace.MAX_FILE_BYTES)
        self.assertEqual(c["max_symbols_per_file"], map_workspace.MAX_SYMBOLS_PER_FILE)

    def test_map_identical_at_several_depths(self):
        self.build_fixture()
        for depth in ("0", "1", "3", "4", "10"):
            py, rs = self.both("--depth", depth, "--max-tokens", "200000")
            self.assertEqual(strip_engine(py), strip_engine(rs), f"depth {depth}")

    def test_json_identical(self):
        self.build_fixture()
        py, rs = self.both("--json", "--depth", "10")
        py, rs = json.loads(py), json.loads(rs)
        py.pop("engine"); rs.pop("engine")
        self.assertEqual(py, rs)

    def test_impact_identical(self):
        self.build_fixture()
        targets = "pkg/models.py,src/utils/format.ts,internal/store/store.go,pkg/typed.py,ghost.py"
        py, rs = self.both("--impact", targets)
        self.assertEqual(strip_engine(py), strip_engine(rs))
        self.assertIn("Direct importers (3)", py)

    def test_rust_reports_needs_python_for_unparsed(self):
        self.build_fixture()
        out = subprocess.run([str(CORE), "scan", "--path", str(self.root), "--depth", "10"],
                             stdout=subprocess.PIPE, check=True).stdout
        files = json.loads(out.decode("utf-8"))["files"]
        self.assertTrue(files["pkg/broken.py"]["needs_python"])
        self.assertFalse(files["pkg/models.py"]["needs_python"])
        self.assertNotIn("package.json", files)

    @unittest.skipUnless(HAS_GIT, "git not installed")
    def test_changed_identical(self):
        self.build_fixture()
        self.init_git()
        self.write("pkg/models.py", "class User:\n    def renamed(self): pass\n")
        self.write("new.ts", "export function fresh() {}\n")
        py, rs = self.both("--changed")
        self.assertEqual(strip_engine(py), strip_engine(rs))

    def test_repository_itself(self):
        for engine_args in (["--depth", "6", "--max-tokens", "200000"],):
            outs = []
            for engine in ("python", "rust"):
                code, out, _ = run_main(map_workspace, ["--path", str(REPO), "--engine", engine] + engine_args)
                self.assertEqual(code, 0)
                outs.append(strip_engine(out))
            self.assertEqual(outs[0], outs[1])

    def test_core_cli_errors(self):
        bad = subprocess.run([str(CORE), "scan", "--path", str(self.root / "missing")],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(bad.returncode, 2)
        bad = subprocess.run([str(CORE), "scan", "--depth", "x"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(bad.returncode, 2)
        ver = subprocess.run([str(CORE), "--version"], stdout=subprocess.PIPE, check=True).stdout.decode()
        self.assertIn(map_workspace.__version__, ver)


if __name__ == "__main__":
    unittest.main()

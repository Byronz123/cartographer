"""Tests for the v1.4 optimizations: incremental cache, parallel parsing, scandir walk,
ranking pre-filter, and graceful budget degradation. Each must be output-neutral."""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import TempProject, map_workspace, run_main

m = map_workspace


class CacheCase(TempProject):
    def setUp(self):
        super().setUp()
        self._cache = tempfile.TemporaryDirectory()
        self._env = mock.patch.dict(os.environ, {"CARTOGRAPHER_NO_CACHE": "0",
                                                 "CARTOGRAPHER_CACHE_DIR": self._cache.name})
        self._env.start()
        # Exercise the pure-Python cache path even when a Rust engine is installed.
        self._core = mock.patch.object(m, "find_core", return_value=None)
        self._core.start()

    def tearDown(self):
        self._core.stop()
        self._env.stop()
        self._cache.cleanup()
        super().tearDown()

    def age(self, rel, seconds=10):
        """Make a file look older than the racy-timestamp window."""
        p = self.root / rel
        t = time.time() - seconds
        os.utime(p, (t, t))

    def write_old(self, rel, text):
        self.write(rel, text)
        self.age(rel)

    def label(self, out):
        return next(line for line in out.splitlines() if line.startswith("**Engine:**"))


class TestCache(CacheCase):
    def test_reuse_and_invalidation(self):
        self.write_old("a.py", "def alpha(): pass\n")
        self.write_old("b.py", "def beta(): pass\n")
        _, out1, _ = run_main(m, ["--path", str(self.root)])
        self.assertIn("cache: 0 reused, 2 parsed", self.label(out1))
        _, out2, _ = run_main(m, ["--path", str(self.root)])
        self.assertIn("cache: 2 reused, 0 parsed", self.label(out2))
        self.assertEqual(out1.replace(self.label(out1), ""), out2.replace(self.label(out2), ""))
        # Edit one file (new size + mtime): only it is re-parsed and the change shows.
        self.write_old("b.py", "def beta_renamed(x: int): pass\n")
        _, out3, _ = run_main(m, ["--path", str(self.root)])
        self.assertIn("cache: 1 reused, 1 parsed", self.label(out3))
        self.assertIn("def beta_renamed(x: int) [L1]", out3)
        self.assertNotIn("def beta()", out3)

    def test_recently_modified_files_are_not_cached(self):
        self.write("fresh.py", "def f(): pass\n")  # mtime = now: inside the racy window
        run_main(m, ["--path", str(self.root)])
        _, out, _ = run_main(m, ["--path", str(self.root)])
        self.assertIn("0 reused, 1 parsed", self.label(out))

    def test_same_size_edit_with_new_mtime_is_detected(self):
        self.write_old("a.py", "def aaaa(): pass\n")
        run_main(m, ["--path", str(self.root)])
        self.write("a.py", "def bbbb(): pass\n")  # identical size
        self.age("a.py", 5)
        _, out, _ = run_main(m, ["--path", str(self.root)])
        self.assertIn("def bbbb()", out)

    def test_shallow_scan_keeps_deeper_entries(self):
        self.write_old("top.py", "def top(): pass\n")
        self.write_old("a/b/c/deep.py", "def deep(): pass\n")
        run_main(m, ["--path", str(self.root), "--depth", "9"])
        run_main(m, ["--path", str(self.root), "--depth", "0"])
        _, out, _ = run_main(m, ["--path", str(self.root), "--depth", "9"])
        self.assertIn("2 reused, 0 parsed", self.label(out))

    def test_corrupt_or_foreign_cache_is_ignored(self):
        self.write_old("a.py", "def alpha(): pass\n")
        run_main(m, ["--path", str(self.root)])
        cache_file = m._cache_file(self.root.resolve())
        for junk in ("{not json", '{"v": 999}', '{"v": 1, "tool": "0.0", "root": "x", "files": {}}',
                     '{"v": 1, "tool": "%s", "root": "%s", "files": {"a.py": {"sig": 5}}}'
                     % (m.__version__, str(self.root.resolve()).replace("\\", "\\\\"))):
            cache_file.write_text(junk, encoding="utf-8")
            code, out, err = run_main(m, ["--path", str(self.root)])
            self.assertEqual(code, 0, err)
            self.assertIn("def alpha() [L1]", out)

    def test_cache_never_written_into_project(self):
        self.write_old("a.py", "x = 1\n")
        run_main(m, ["--path", str(self.root)])
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["a.py"])
        self.assertEqual(len(list(Path(self._cache.name).glob("*.json"))), 1)

    def test_no_cache_env_disables(self):
        self.write_old("a.py", "x = 1\n")
        with mock.patch.dict(os.environ, {"CARTOGRAPHER_NO_CACHE": "1"}):
            _, out, _ = run_main(m, ["--path", str(self.root)])
        self.assertEqual(self.label(out).strip(), "**Engine:** python")
        self.assertEqual(list(Path(self._cache.name).glob("*.json")), [])


class TestEquivalence(TempProject):
    def build(self, n=40):
        for i in range(n):
            self.write(f"pkg{i % 4}/mod{i}.py", f'"""Module {i}."""\nimport pkg0.mod0\n'
                       f"class C{i}:\n    def run(self, x: int = {i}) -> int:\n        return x\n")
            self.write(f"web/c{i}.ts", f"export function render{i}(p: string) {{}}\n")
        self.write("README.md", "# Title\n## Section\n")

    def cli(self, **env):
        import subprocess
        import sys
        script = Path(m.__file__)
        res = subprocess.run([sys.executable, str(script), "--path", str(self.root), "--engine", "python",
                              "--max-chars", "999999"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             env={**os.environ, **env}, timeout=300)
        self.assertEqual(res.returncode, 0, res.stderr)
        return res.stdout

    def test_parallel_equals_sequential(self):
        """Real worker processes (forced via CARTOGRAPHER_PARALLEL_MIN) give identical output."""
        self.build()
        seq = self.cli(CARTOGRAPHER_NO_PARALLEL="1")
        par = self.cli(CARTOGRAPHER_PARALLEL_MIN="2")
        self.assertEqual(seq, par)

    def test_no_worker_processes_when_imported(self):
        """Importers (tests, benchmarks, other tools) must never spawn workers: on Windows and
        macOS the workers would re-execute the importer's unguarded top-level code."""
        self.assertFalse(m._parallel_allowed())
        with mock.patch.object(m, "PARALLEL_MIN_FILES", 1), \
                mock.patch("concurrent.futures.ProcessPoolExecutor", side_effect=AssertionError("spawned")):
            self.build(4)
            m.scan(self.root, 9, "python")

    def test_scandir_walk_matches_os_walk(self):
        self.build(12)
        self.write(".gitignore", "web/c1*.ts\n")
        (self.root / "node_modules" / "x").mkdir(parents=True)
        gi = m.GitIgnore(self.root)
        entries, stats = m.walk(self.root, 3, gi)
        ref = []
        for current, dirs, files in os.walk(self.root):
            rel = Path(current).relative_to(self.root).as_posix()
            level = 0 if rel == "." else rel.count("/") + 1
            dirs[:] = [d for d in sorted(dirs, key=m._name_key)
                       if d not in m.DEFAULT_IGNORES and not gi.ignored(f"{rel}/{d}" if level else d, True)]
            if level >= 3:
                dirs[:] = []
            kept = [f for f in sorted(files, key=m._name_key)
                    if f not in m.IGNORED_FILES and Path(f).suffix.lower() not in m.BINARY_EXT
                    and not gi.ignored(f"{rel}/{f}" if level else f, False)]
            ref.append((rel, level, kept))
        self.assertEqual(entries, ref)

    def test_ranking_prefilter_is_lossless(self):
        self.build()
        _, _, _, infos, _ = m.scan(self.root, 9, "python")
        for query in ("render", "run module", "pkg mod0 import", "renders", "rend", "nothing-here"):
            fast = m.rank_files(infos, query, 100)
            full = _rank_without_prefilter(infos, query, 100)  # scores every file
            self.assertEqual(fast, full, query)


def _rank_without_prefilter(infos, query, top):
    terms = list(dict.fromkeys(m.tokenize(query)))
    if not terms:
        return [], terms
    import math
    fields = {rel: m._file_fields(rel, info) for rel, info in infos.items()}
    n = len(infos) or 1
    df = {t: sum(1 for g in fields.values() if any(t in f.counts for f in g)) for t in terms}
    results = []
    for rel, (pf, dfld, mf, tf) in fields.items():
        score, matched = 0.0, []
        for t in terms:
            s = (3.0 * m._field_score(t, pf) + 4.0 * m._field_score(t, dfld)
                 + 2.0 * m._field_score(t, mf) + 1.0 * m._field_score(t, tf))
            if s:
                score += s * (math.log((n + 1) / (df[t] + 1)) + 1.0)
                matched.append(t)
        if score > 0:
            score *= 1.0 + len(matched) / len(terms)
            if m.is_test_path(rel):
                score *= 0.5
            results.append((rel, round(score, 1), matched))
    results.sort(key=lambda r: (-r[1], r[0]))
    return results[:top], terms


class TestBudget(TempProject):
    def test_degrades_detail_before_dropping_files(self):
        for i in range(30):
            body = "\n".join(f"def f{j}(a: int, b: str = 'x') -> None: pass" for j in range(20))
            self.write(f"m{i:02d}.py", body + "\n")
        _, out, _ = run_main(m, ["--path", str(self.root), "--engine", "python", "--max-chars", "6000"])
        self.assertLessEqual(len(out), 6100)
        self.assertIn("**Budget:** symbols capped at", out)
        self.assertNotIn("Output truncated", out)
        for i in range(30):  # every file still present in the skeleton
            self.assertIn(f"### `m{i:02d}.py`", out)

    def test_full_detail_when_it_fits(self):
        self.write("a.py", "def f(): pass\n")
        _, out, _ = run_main(m, ["--path", str(self.root), "--engine", "python"])
        self.assertNotIn("**Budget:**", out)

    def test_test_files_collapse_in_survey_but_not_in_query(self):
        self.write("tests/test_api.py", "class TestApi:\n    def test_get(self): pass\n    def test_post(self): pass\n")
        self.write("app.py", "def api(): pass\n")
        _, out, _ = run_main(m, ["--path", str(self.root), "--engine", "python"])
        self.assertIn("- `tests/test_api.py` — 2 tests: TestApi", out)
        self.assertNotIn(".def test_get", out)
        _, out, _ = run_main(m, ["--path", str(self.root), "--engine", "python", "--query", "api get"])
        self.assertIn(".def test_get() [L2]", out)

    def test_long_docstrings_trimmed_in_survey_only(self):
        self.write("a.py", f'def f():\n    """{"word " * 30}"""\n')
        _, survey, _ = run_main(m, ["--path", str(self.root), "--engine", "python"])
        line = next(x for x in survey.splitlines() if x.startswith("- def f()"))
        self.assertLessEqual(len(line.split(" — ", 1)[1]), m.SURVEY_DOC_CHARS)
        _, query, _ = run_main(m, ["--path", str(self.root), "--engine", "python", "--query", "word"])
        qline = next(x for x in query.splitlines() if x.startswith("- def f()"))
        self.assertGreater(len(qline), len(line))


if __name__ == "__main__":
    unittest.main()

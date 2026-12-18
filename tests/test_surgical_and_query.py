"""Tests for signatures + line ranges, --query ranking, and scripts/surgical_read.py."""

import re
import sys
import unittest
from pathlib import Path

from helpers import TempProject, map_workspace, run_main

import surgical_read  # noqa: E402  (scripts/ is on sys.path via helpers)

REPO = Path(__file__).resolve().parent.parent

SIG_SOURCE = '''import x


class Repo(Base, metaclass=Meta):  # comment
    """Stores users."""

    @property
    def name(self) -> str: return "x"

    def find(self, user_id: int, *, strict: bool = False, tag: str = "a:)") -> "User | None":
        pass

    async def save(
        self,
        db: "Session",   # trailing comment
        retries: int = 3,
    ) -> None:
        pass


@decorator(1)
@other
def top(a, b=(1, 2), *args, c: dict[str, int] = {"k": 1}, **kw) -> list[int]:
    """Do things."""
    return []


def one(): pass


def lam(f=lambda x: x + 1, s=r'\\'#', t=f"{1}:"): pass


class Plain:
    pass
'''


class TestSignatures(unittest.TestCase):
    def test_full_signatures_and_ranges(self):
        syms = map_workspace.extract_python(SIG_SOURCE)[0]
        self.assertEqual(syms, [
            "class Repo(Base, metaclass=Meta) [L4-18] — Stores users.",
            "  .def name() -> str [L7-8]",
            '  .def find(user_id: int, *, strict: bool = False, tag: str = "a:)") -> "User | None" [L10-11]',
            '  .async def save(db: "Session", retries: int = 3) -> None [L13-18]',
            'def top(a, b=(1, 2), *args, c: dict[str, int] = {"k": 1}, **kw) -> list[int] [L21-25] — Do things.',
            "def one() [L28]",
            "def lam(f=lambda x: x + 1, s=r'\\'#', t=f\"{1}:\") [L31]",
            "class Plain [L34-35]",
        ])

    def test_long_signature_is_capped(self):
        params = ", ".join(f"parameter_number_{i}: int = {i}" for i in range(20))
        syms = map_workspace.extract_python(f"def big({params}): pass\n")[0]
        sig = syms[0].split(" [L")[0]
        self.assertLessEqual(len(sig), len("def big") + map_workspace.MAX_SIGNATURE)
        self.assertTrue(sig.endswith("…"))

    def test_line_ranges_point_at_definitions(self):
        """Every [L a-b] of every Python file in this repo starts at a def/class/decorator line."""
        checked = 0
        for path in list((REPO / "scripts").glob("*.py")) + list((REPO / "tests").glob("*.py")):
            text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
            lines = text.split("\n")
            for sym in map_workspace.extract_python(text)[0]:
                m = re.search(r"\[L(\d+)(?:-(\d+))?\]", sym)
                if not m:
                    continue
                a, b = int(m.group(1)), int(m.group(2) or m.group(1))
                self.assertLessEqual(a, b, sym)
                first = lines[a - 1].lstrip()
                self.assertRegex(first, r"^(@|def |async def |class )", f"{path.name}: {sym}")
                name = re.search(r"(?:def|class) (\w+)", sym).group(1)
                block = "\n".join(lines[a - 1:b])
                self.assertIn(name, block, f"{path.name}: {sym}")
                checked += 1
        self.assertGreater(checked, 100)

    def test_regex_languages_have_line_numbers(self):
        syms = map_workspace.extract_regex("// x\nexport function a(b) {}\n\nclass C {}\n", "js")
        self.assertEqual(syms, ["export function a(b) [L2]", "class C [L4]"])
        heads = map_workspace.extract_markdown("# A\ntext\n## B\n")
        self.assertEqual(heads, ["# A [L1]", "  ## B [L3]"])


class TestQuery(TempProject):
    def build(self):
        self.write("auth/jwt_tokens.py", "def create_access_token(user_id: int) -> str:\n"
                   '    """Sign a JWT access token."""\n')
        self.write("auth/login.py", "from auth.jwt_tokens import create_access_token\n"
                   "def login(username: str, password: str):\n    pass\n")
        self.write("billing/invoice.py", "class Invoice:\n    def total(self) -> float:\n        pass\n")
        self.write("tests/test_tokens.py", "def test_create_access_token():\n    pass\n")
        self.write("docs/auth.md", "# Authentication\n## Token refresh\n")

    def test_ranking_and_output(self):
        self.build()
        code, out, _ = run_main(map_workspace, ["--path", str(self.root), "--query", "jwt access token"])
        self.assertEqual(code, 0)
        ranked = re.findall(r"### \d+\. `([^`]+)`", out)
        self.assertEqual(ranked[0], "auth/jwt_tokens.py")
        self.assertNotIn("billing/invoice.py", ranked)
        self.assertLess(ranked.index("auth/jwt_tokens.py"), ranked.index("tests/test_tokens.py"))
        self.assertIn("def create_access_token(user_id: int) -> str [L1-2] — Sign a JWT access token.", out)
        self.assertIn("imported by: `auth/login.py`", out)
        self.assertNotIn("class Invoice", out)

    def test_top_limit_and_stopwords(self):
        self.build()
        _, out, _ = run_main(map_workspace, ["--path", str(self.root), "--query",
                                             "tolong perbaiki the login function", "--top", "1"])
        self.assertEqual(re.findall(r"### \d+\. `([^`]+)`", out), ["auth/login.py"])
        self.assertIn("terms: login", out)

    def test_word_forms_count_fully(self):
        # "producers" must match "producer" as well as the exact word would.
        self.write("work/pipeline.py", '"""A multi-producer, multi-consumer buffer."""\ndef run(): pass\n')
        self.write("work/other.py", '"""Producing reports."""\ndef producers_report(): pass\n')
        ranked, _ = map_workspace.rank_files(
            {"work/pipeline.py": {"symbols": ["module — A multi-producer, multi-consumer buffer.", "def run() [L2]"]},
             "work/other.py": {"symbols": ["module — Producing reports."]}},
            "producers consumers", 5)
        self.assertEqual(ranked[0][0], "work/pipeline.py")
        self.assertEqual(ranked[0][2], ["producers", "consumers"])

    def test_stems_are_prefixes(self):
        # rank_files' substring pre-filter is only sound if every stem is a prefix of its word.
        for word in ("parsing", "parser", "classes", "entries", "duplication", "management",
                     "compressed", "files", "boxes", "status", "copy", "date"):
            self.assertTrue(word.startswith(map_workspace._stem(word)), word)
        self.assertEqual(len({map_workspace._stem(w) for w in ("parse", "parser", "parsing", "parsed")}), 1)
        self.assertEqual(map_workspace._stem("classes"), map_workspace._stem("class"))

    def test_synonyms_find_the_file_but_rank_below_the_real_word(self):
        infos = {"jobs/queue.py": {"symbols": ["class Queue [L1-9]"]},
                 "jobs/fifo.py": {"symbols": ["class Fifo [L1-9]"]},
                 "jobs/misc.py": {"symbols": ["def helper() [L1]"]}}
        ranked, _ = map_workspace.rank_files(infos, "fifo", 5)
        self.assertEqual([r[0] for r in ranked], ["jobs/fifo.py", "jobs/queue.py"])
        ranked, _ = map_workspace.rank_files(infos, "comma separated", 5)
        self.assertEqual(ranked, [])  # no file mentions csv
        infos["io/csv_tools.py"] = {"symbols": ["def load() [L1]"]}
        ranked, _ = map_workspace.rank_files(infos, "comma separated", 5)
        self.assertEqual([r[0] for r in ranked], ["io/csv_tools.py"])  # only via the phrase

    def test_symbols_ranked_by_name_and_rare_words(self):
        # "iterable" is in every signature; the name match on "split" must win, and the
        # weak matches are counted instead of listed.
        syms = [f"def f{i}(iterable) [L{i}] — Do thing {i} with *iterable*." for i in range(20)]
        syms.insert(7, "def split_at(iterable, pred, maxsplit=-1) [L99-120] — Split *iterable* at items.")
        shown = map_workspace.relevant_symbols(syms, ["split", "iterable", "maxsplit"])
        self.assertIn(syms[7], shown)
        self.assertLessEqual(len(shown), 9)
        self.assertTrue(shown[-1].startswith("… +"), shown[-1])

    def test_symbols_keep_class_line_and_source_order(self):
        syms = ["class Parser [L1-30]", "  .def feed(data) [L2-5]", "  .def close() [L6-9]",
                "def parse_value(src) [L31-40] — Parse one value.", "def unrelated() [L41]"]
        shown = map_workspace.relevant_symbols(syms, ["parse", "value"])
        self.assertIn("def parse_value(src) [L31-40] — Parse one value.", shown)
        self.assertNotIn("def unrelated() [L41]", shown)
        shown = map_workspace.relevant_symbols(syms, ["feed"])
        self.assertEqual(shown, ["class Parser [L1-30]", "  .def feed(data) [L2-5]"])

    def test_data_files_listed_on_one_line(self):
        self.build()
        for i in range(6):
            self.write(f"tests/data/token/token-case-{i}.json", "{}\n")
        _, out, _ = run_main(map_workspace, ["--path", str(self.root), "--query", "token", "--top", "3"])
        ranked = re.findall(r"### \d+\. `([^`]+)`", out)
        self.assertTrue(ranked and not any(r.endswith(".json") for r in ranked), ranked)
        self.assertNotIn("## Layout", out)

    def test_no_match_falls_back_to_full_map(self):
        self.build()
        _, out, _ = run_main(map_workspace, ["--path", str(self.root), "--query", "kubernetes"])
        self.assertIn("No file matched query", out)
        self.assertIn("## Tree", out)

    def test_index_files_hyphenated_names_and_declarations(self):
        self.assertIn("regexp", map_workspace.path_terms("src/router/reg-exp-router/router.ts"))
        terms = map_workspace.path_terms("src/middleware/cors/index.ts")
        self.assertEqual(terms.count("cors"), 2 * terms.count("middleware"))  # the folder names the file
        self.write("src/middleware/cors/index.ts", "export const cors = (origin: string) => origin\n")
        self.write("src/utils/headers.ts", "export const setHeader = (name: string) => name\n")
        self.write("lib/hooks.js", "function runHooks(list) {\n  return list\n}\nmodule.exports = { runHooks }\n")
        self.write("types/hooks.d.ts", "export declare function runHooks(list: unknown[]): unknown[]\n")
        ranked, _ = map_workspace.rank_files(map_workspace.scan(self.root, 99)[3], "cors middleware", 3)
        self.assertEqual(ranked[0][0], "src/middleware/cors/index.ts")
        ranked, _ = map_workspace.rank_files(map_workspace.scan(self.root, 99)[3], "run hooks", 3)
        self.assertEqual(ranked[0][0], "lib/hooks.js")  # the implementation, not its .d.ts

    def test_empty_query_rejected(self):
        code, _, err = run_main(map_workspace, ["--path", str(self.root), "--query", "  "])
        self.assertEqual(code, 2)

    def test_tokenize(self):
        self.assertEqual(map_workspace.tokenize("getUserByID"), ["getuserbyid", "get", "user", "id"])  # "by" is a stopword
        self.assertIn("parse", map_workspace.tokenize("parse_HTTPResponse"))
        self.assertIn("http", map_workspace.tokenize("parse_HTTPResponse"))


class TestSurgicalRead(TempProject):
    def setUp(self):
        super().setUp()
        body = "\n".join(f"line {i}" for i in range(1, 201))
        self.write("big.txt", body + "\n")
        self.write("mod.py", SIG_SOURCE)
        self.write("web.ts", "const a = 1\nexport function render(x: string) {\n  if (x) { return '}' }\n"
                   "  // }\n  return x\n}\nexport const b = 2\n")
        self.write("doc.md", "# Title\nintro\n## Setup\nstep\n### Detail\nmore\n## Usage\nuse\n")

    def read(self, *args):
        return run_main(surgical_read, list(args))

    def test_range_with_context_and_header(self):
        code, out, _ = self.read("--file", str(self.root / "big.txt"), "--start", "40", "--end", "42")
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertIn("Showing Lines 35-47 of 200 total lines (target 40-42", lines[0])
        self.assertEqual(lines[1], "35 : line 35")
        self.assertEqual(lines[6], "40 | line 40")
        self.assertEqual(lines[-1], "47 : line 47")
        self.assertEqual(len(lines), 14)

    def test_clamping_and_cap(self):
        _, out, _ = self.read("--file", str(self.root / "big.txt"), "--start", "195", "--end", "999", "--context", "0")
        self.assertIn("Showing Lines 195-200 of 200", out)
        _, out, _ = self.read("--file", str(self.root / "big.txt"), "--start", "1", "--end", "200",
                              "--context", "0", "--max-lines", "10")
        self.assertIn("Continue with: --start 11 --end 200", out)
        self.assertEqual(len(out.splitlines()), 12)

    def test_default_span(self):
        _, out, _ = self.read("--file", str(self.root / "big.txt"), "--start", "100", "--context", "0")
        self.assertIn("target 100-179", out)

    def test_python_symbol_lookup(self):
        _, out, _ = self.read("--file", str(self.root / "mod.py"), "--symbol", "Repo.save", "--context", "0")
        self.assertIn("target 13-18", out)
        self.assertIn("13 |     async def save(", out)
        _, out, _ = self.read("--file", str(self.root / "mod.py"), "--symbol", "top", "--context", "0")
        self.assertIn("21 | @decorator(1)", out)

    def test_brace_symbol_lookup_ignores_braces_in_strings_and_comments(self):
        _, out, _ = self.read("--file", str(self.root / "web.ts"), "--symbol", "render", "--context", "0")
        self.assertIn("target 2-6", out)

    def test_markdown_section_lookup(self):
        _, out, _ = self.read("--file", str(self.root / "doc.md"), "--symbol", "Setup", "--context", "0")
        self.assertIn("target 3-6", out)

    def test_errors(self):
        code, out, _ = self.read("--file", str(self.root / "big.txt"), "--start", "500")
        self.assertEqual(code, 1)
        self.assertIn("past the end", out)
        code, out, _ = self.read("--file", str(self.root / "big.txt"), "--start", "9", "--end", "3")
        self.assertEqual(code, 1)
        code, out, _ = self.read("--file", str(self.root / "missing.txt"), "--start", "1")
        self.assertEqual(code, 2)
        code, out, _ = self.read("--file", str(self.root / "mod.py"), "--symbol", "Rep")
        self.assertEqual(code, 1)
        self.assertIn("Did you mean: Repo", out)
        code, out, _ = self.read("--file", str(self.root / "big.txt"))
        self.assertEqual(code, 2)
        (self.root / "bin.dat").write_bytes(b"\x00\x01binary")
        code, out, _ = self.read("--file", str(self.root / "bin.dat"), "--start", "1")
        self.assertEqual(code, 1)
        self.assertIn("binary", out)

    def calls_project(self):
        self.write("pyproject.toml", "[project]\nname = 'app'\n")
        self.write("app/errors.py", "class ParseError(Exception):\n    \"\"\"Bad input.\"\"\"\n")
        self.write("app/util.py", "def clean(text):\n    \"\"\"Strip and lower.\"\"\"\n    return text.strip().lower()\n\n"
                   "def append(x):\n    return x\n")
        self.write("app/core.py",
                   "from app import errors\n"
                   "from app.util import clean\n"
                   "\n"
                   "class Parser:\n"
                   "    def helper(self, s):\n"
                   "        return s\n"
                   "\n"
                   "    def run(self, text, out):\n"
                   "        # clean(text) in a comment does not count\n"
                   "        value = clean(text)\n"
                   "        out.append(value)\n"
                   "        name = 'helper(x)'\n"
                   "        if not value.startswith('a'):\n"
                   "            raise errors.ParseError(value)\n"
                   "        return self.helper(value)\n")

    def test_calls_into_project_code(self):
        self.calls_project()
        code, out, _ = run_main(surgical_read, ["--file", str(self.root / "app/core.py"), "--symbol", "Parser.run"])
        self.assertEqual(code, 0)
        calls = out.split("# Calls into project code", 1)[1]
        self.assertIn("app/util.py [L1-3] def clean(text) — Strip and lower.", calls)
        self.assertIn("app/errors.py [L1-2] class ParseError(Exception)", calls)  # module.Name(...)
        self.assertIn("Parser.helper → this file [L5-6]", calls)  # self.helper(...)
        self.assertNotIn("append", calls)  # out.append(...): a list method, never guessed
        self.assertNotIn("startswith", calls)

    def test_no_calls_flag_and_unknown_language(self):
        self.calls_project()
        _, out, _ = run_main(surgical_read, ["--file", str(self.root / "app/core.py"), "--symbol", "Parser.run", "--no-calls"])
        self.assertNotIn("# Calls into project code", out)
        self.write("notes.txt", "run(x)\n")
        _, out, _ = run_main(surgical_read, ["--file", str(self.root / "notes.txt"), "--start", "1"])
        self.assertNotIn("# Calls", out)

    def test_calls_in_javascript(self):
        self.write("web/api.js", "export function fetchUser(id) {\n  return id;\n}\n")
        self.write("web/view.js",
                   "import { fetchUser } from './api.js';\n"
                   "function show(id) {\n"
                   "  // fetchUser(0) in a comment\n"
                   "  const s = 'fetchUser(1)';\n"
                   "  return [fetchUser(id)].map(String);\n"
                   "}\n")
        _, out, _ = run_main(surgical_read, ["--file", str(self.root / "web/view.js"), "--symbol", "show"])
        calls = out.split("# Calls into project code", 1)[1].split("# Called by", 1)[0]
        self.assertIn("web/api.js [L1-3]", calls)
        self.assertNotIn("map", calls)

    def calls_of(self, rel, symbol):
        _, out, _ = run_main(surgical_read, ["--file", str(self.root / rel), "--symbol", symbol])
        calls = out.split("# Calls into project code", 1)[1] if "# Calls into project code" in out else ""
        return calls.split("# Called by", 1)[0].replace(self.root.as_posix() + "/", "")

    def called_by(self, rel, symbol):
        _, out, _ = run_main(surgical_read, ["--file", str(self.root / rel), "--symbol", symbol])
        return out.split("# Called by", 1)[1].replace(self.root.as_posix() + "/", "")

    def test_called_by_lists_enclosing_callers_and_groups_tests(self):
        self.write("pyproject.toml", "[project]\nname = 'shop'\n")
        self.write("app/billing.py", "def tax(x):\n    return x * 2\n\n\ndef total(x):\n    return x + tax(x)\n")
        self.write("app/api.py", "from app.billing import tax\n\n\ndef quote(x):\n    return tax(x)\n\n\nRATE = tax(1)\n")
        self.write("app/other.py", "def tax(x):\n    return 0\n\n\ndef use():\n    return tax(1)\n")
        self.write("tests/test_billing.py", "from app.billing import tax\n\n\ndef test_tax():\n    assert tax(1) == 2\n")
        called = self.called_by("app/billing.py", "tax")
        self.assertIn("#   total [L5-6] → this file L6\n", called)
        self.assertIn("#   quote [L4-5] → app/api.py L5\n", called)
        self.assertIn("#   outside any mapped definition → app/api.py L8\n", called)
        self.assertIn("#   tests: tests/test_billing.py", called)
        self.assertNotIn("other.py", called)  # never imports billing: its own tax
        self.assertNotIn("api.py L1", called)  # an import is not a call
        self.assertIn("nobody in this file or its importers", self.called_by("app/api.py", "quote"))


    def test_calls_resolved_by_type_import_and_alias(self):
        self.write("pyproject.toml", "[project]\nname = 'shop'\n")
        for name in ("orders", "invoices"):
            cls = name.title()[:-1]
            self.write(f"app/{name}.py", f"class {cls}Repo:\n    def save(self, x):\n        return x\n\n"
                                         f"def build(x):\n    return x\n")
        self.write("app/service.py",
                   "import app.invoices as inv\n"
                   "from app.orders import OrderRepo, build\n\n"
                   "class Service:\n"
                   "    def __init__(self):\n"
                   "        self.repo = OrderRepo()\n\n"
                   "    def place(self, item, other: OrderRepo):\n"
                   "        local = OrderRepo()\n"
                   "        local.save(item)\n"
                   "        self.repo.save(item)\n"
                   "        other.save(item)\n"
                   "        inv.build(item)\n"
                   "        unknown.save(item)\n"
                   "        return build(item)\n")
        calls = self.calls_of("app/service.py", "Service.place")
        self.assertIn("OrderRepo.save → app/orders.py [L2-3]", calls)  # typed receivers
        self.assertNotIn("InvoiceRepo.save", calls)
        self.assertIn("build → app/invoices.py [L5-6]", calls)  # inv.build: module alias
        self.assertIn("build → app/orders.py [L5-6]", calls)  # build(...): the imported one
        self.assertNotIn("definitions", calls)
        self.assertEqual(calls.count("OrderRepo.save"), 1)

    def test_plain_call_picks_the_imported_definition(self):
        self.write("setup.py", "")
        for name in ("a", "b"):
            self.write(f"pkg/{name}.py", "def helper(x):\n    return x\n")
        self.write("pkg/main.py", "from pkg.b import helper\n\ndef run(x):\n    return helper(x)\n")
        calls = self.calls_of("pkg/main.py", "run")
        self.assertIn("helper → pkg/b.py [L1-2]", calls)

    def test_go_receiver_and_same_package(self):
        self.write("go.mod", "module example.com/shop\n\ngo 1.22\n")
        self.write("store/store.go", "package store\n\ntype Store struct {\n\tn int\n}\n\n"
                                     "func (s *Store) Save(x int) int {\n\treturn s.check(x)\n}\n\n"
                                     "func (s *Store) check(x int) int {\n\treturn clamp(x)\n}\n")
        self.write("store/util.go", "package store\n\nfunc clamp(x int) int {\n\treturn x\n}\n")
        self.write("cache/cache.go", "package cache\n\ntype Cache struct{}\n\n"
                                     "func (c *Cache) check(x int) int {\n\treturn x\n}\n\n"
                                     "func clamp(x int) int {\n\treturn x\n}\n")
        calls = self.calls_of("store/store.go", "Save")
        self.assertIn("check → this file [L11-13]", calls)
        calls = self.calls_of("store/store.go", "check")
        self.assertIn("clamp → store/util.go [L3-5]", calls)

    def test_typescript_new_and_constructor_property(self):
        self.write("package.json", "{}")
        self.write("src/repo.ts", "export class UserRepo {\n  find(id: string) {\n    return id;\n  }\n}\n"
                                  "export class CacheRepo {\n  find(id: string) {\n    return id;\n  }\n}\n")
        self.write("src/svc.ts", "import { UserRepo } from './repo';\n"
                                 "export class Svc {\n"
                                 "  constructor(private users: UserRepo) {}\n"
                                 "  get(id: string) {\n"
                                 "    const r = new UserRepo();\n"
                                 "    r.find(id);\n"
                                 "    return this.users.find(id);\n"
                                 "  }\n"
                                 "}\n")
        calls = self.calls_of("src/svc.ts", "Svc.get")
        self.assertIn("UserRepo.find → src/repo.ts [L2-4]", calls)
        self.assertNotIn("CacheRepo", calls)

    def big_class(self):
        body = ["class Big:", '    """A big class."""', "    LIMIT = 3", ""]
        for i in range(8):
            body += [f"    def m{i}(self, x):"] + [f"        x += {k}" for k in range(20)] + ["        return x", ""]
            if i == 3:
                body += ["    alias = m3", ""]
        self.write("big.py", "\n".join(body) + "\n")
        return len(body)

    def test_big_class_symbol_gives_outline(self):
        self.big_class()
        code, out, _ = run_main(surgical_read, ["--file", str(self.root / "big.py"), "--symbol", "Big"])
        self.assertEqual(code, 0)
        self.assertIn("`Big` is a big class", out)
        self.assertIn('"""A big class."""', out)
        self.assertIn("LIMIT = 3", out)  # head: docstring and attributes
        self.assertIn(".m7 [L", out)
        self.assertIn("alias = m3", out)  # class-level code between members is never hidden
        self.assertNotIn("x += 19", out)
        self.assertIn("--full", out)

    def test_full_and_member_read_whole(self):
        n = self.big_class()
        _, out, _ = run_main(surgical_read, ["--file", str(self.root / "big.py"), "--symbol", "Big", "--full"])
        self.assertIn(f"(target 1-{n - 1},", out)
        self.assertIn("x += 19", out)
        _, out, _ = run_main(surgical_read, ["--file", str(self.root / "big.py"), "--symbol", "Big.m2"])
        self.assertIn("x += 19", out)
        self.assertNotIn("big class", out)

    def test_crlf_and_long_lines(self):
        (self.root / "crlf.txt").write_bytes(b"a\r\nb\r\n" + b"x" * 900 + b"\r\n")
        _, out, _ = self.read("--file", str(self.root / "crlf.txt"), "--start", "1", "--end", "3", "--context", "0")
        self.assertIn("of 3 total lines", out)
        self.assertIn("[+400 chars]", out)


class TestCheckpointTelegraph(TempProject):
    def cm(self, *args):
        import checkpoint_manager
        return run_main(checkpoint_manager, list(args) + ["--path", str(self.root)])

    def test_archive_and_status(self):
        self.cm("--init", "obj")
        for i in range(15):
            self.cm("--update", "--done", f"s{i}")
        text = (self.root / ".cartographer_state.md").read_text(encoding="utf-8")
        self.assertIn("## Archive", text)
        self.assertIn("] s0", text)  # nothing lost
        _, out, _ = self.cm("--status")
        self.assertNotIn("] s0\n", out + "\n")
        self.assertIn("+3 older completed steps archived", out)
        _, out, _ = self.cm("--status", "--full")
        self.assertIn("] s0", out)

    def test_long_entry_warning(self):
        self.cm("--init", "obj")
        _, out, _ = self.cm("--update", "--note", "x" * 200)
        self.assertIn("keep entries telegraphic", out)

    def test_root_cause_pointer(self):
        self.write("bad.py", "def f(x):\n    return (x +\n")
        _, out, _ = self.cm("--verify", "--no-git", "--files", "bad.py")
        self.assertIn("return (x +", out)
        self.assertIn("^", out)


if __name__ == "__main__":
    unittest.main()

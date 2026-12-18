"""Tests for v1.5: Java/C#/Kotlin/Swift/PHP/Ruby skeletons, block-end ranges for every
regex language, --find, and surgical_read --symbol agreeing with the map."""

import re
import unittest

from helpers import TempProject, map_workspace, run_main
from lang_fixtures import LANG_FIXTURES

import surgical_read  # noqa: E402

m = map_workspace

EXPECTED = {
    "Shop.java": [
        "class Shop [L7-31]",
        "  .Shop(List<Item> items) [L10-12]",
        "  .total(String currency, int qty) [L15-20]",
        "  .main(String[] args) [L22-24]",
        "interface Store [L28-30]",
    ],
    "Api.cs": [
        "namespace Acme.Api [L1-24]",
        "class OrdersController [L4-13]",
        "  .GetOrder(int id, CancellationToken ct = default) [L6-10]",
        "  .Format(decimal value) [L12]",
        "record struct Money [L15]",
        "class Program [L17-23]",
        "  .Main(string[] args) [L19-22]",
    ],
    "misc.kt": [
        "class User [L3]",
        "object Registry [L5-14]",
        "  .fun register(user: User) [L8-13]",
        "fun main(args: Array<String>) [L16-18]",
    ],
    "App.swift": [
        "struct ShopApp [L4-8]",
        "class CartModel [L10-16]",
        "  .func add(_ item: Item, quantity: Int = 1) [L13-15]",
        "extension CartModel [L18-20]",
        "  .func clear() [L19]",
    ],
    "store.php": [
        "class Store [L4-14]",
        "  .function __construct(private array $items = []) [L6]",
        "  .function fromJson(string $json) [L8-13]",
        "function helper(int $x) [L16-19]",
    ],
    "shop.rb": [
        "module Acme [L1-15]",
        "class Cart [L2-14]",
        '  .def initialize(items = []) [L3-5]',
        '  .def total(currency: "EUR") [L7-9]',
        "  .def self.empty? [L11-13]",
    ],
    "lib.rs": [
        "struct Parser [L1-3]",
        "impl Parser<'a> [L5-15]",
        "fn new(src: &'static str) [L6-9]",
        "fn next(&mut self) [L11-14]",
        "fn main() [L17-19]",
    ],
    "web.ts": [
        "export interface Order [L3-5]",
        "export function loadOrder(id: number) [L7-12]",
        "export const handler(req: Request) [L14-17]",
        "export class OrderService [L19-21]",
        "  .constructor(private repo: Repo) [L20]",
    ],
    "service.tsx": [
        "export class OrderService [L3-29]",
        "  .constructor(private repo: Repo) [L6]",
        "  .save(order: Order, opts?: SaveOptions) [L8-13]",
        "  .get size() [L15-17]",
        "  .fromJson(json: string) [L19-21]",
        "  .#secret( [L23-28]",
        "export const handler(req: Request) [L31-33]",
        "const double(x) [L35]",
        "export function OrderList({ orders }: Props) [L37-53]",
        "  .const handleSubmit(e: FormEvent) [L39-42]",
        "  .fetchAll() [L56-58]",
    ],
}


class LangCase(TempProject):
    def setUp(self):
        super().setUp()
        for name, text in LANG_FIXTURES.items():
            self.write(name, text)


class TestLanguageSkeletons(LangCase):
    def test_every_language_symbols_and_ranges(self):
        for name, expected in EXPECTED.items():
            info = m.analyze(self.root / name, name)
            self.assertEqual(info["symbols"], expected, name)

    def test_ranges_start_on_declaration_and_close_blocks(self):
        for name in EXPECTED:
            lines = (self.root / name).read_text(encoding="utf-8").split("\n")
            for sym in m.analyze(self.root / name, name)["symbols"]:
                a, b = (int(x or 0) for x in re.search(r"\[L(\d+)(?:-(\d+))?\]", sym).groups())
                b = b or a
                nm = m.symbol_name(sym)
                self.assertIn(nm.split(".")[-1].split("<")[0], lines[a - 1], f"{name}: {sym}")
                if b > a and not name.endswith(".rb"):
                    self.assertIn("}", lines[b - 1], f"{name}: {sym}")
                if b > a and name.endswith(".rb"):
                    self.assertEqual(lines[b - 1].strip(), "end", f"{name}: {sym}")

    def test_main_entry_points(self):
        _, out, _ = run_main(m, ["--path", str(self.root), "--engine", "python"])
        for f in ("Shop.java", "Api.cs", "misc.kt", "App.swift", "lib.rs"):
            self.assertIn(f"`{f}` (main function", out)
        self.assertNotIn("`store.php` (main", out)

    def test_calls_and_control_flow_are_not_declarations(self):
        src = ("class A {\n    void run() {\n        return compute(x);\n        if (ready(x)) {}\n"
               "        new Thing(1);\n        foo.bar(2);\n    }\n}\n")
        self.write("A.java", src)
        syms = m.analyze(self.root / "A.java", "A.java")["symbols"]
        self.assertEqual(syms, ["class A [L1-8]", "  .run() [L2-7]"])

    def test_js_lookalikes_are_not_methods(self):
        src = ("function App() {\n  useEffect(() => {\n    load()\n  }, [])\n  describe('x', () => {\n"
               "    it('works', async () => {})\n  })\n  if (ok) {\n    run()\n  }\n  app.get('/x', (req, res) => {\n"
               "  })\n  for (const x of xs) {\n  }\n}\n")
        self.write("a.js", src)
        self.assertEqual(m.analyze(self.root / "a.js", "a.js")["symbols"], ["function App() [L1-15]"])

    def test_braces_inside_parentheses_do_not_end_blocks(self):
        self.write("c.jsx", "export function Card({ title, body }) {\n  return (\n    <div>{title}</div>\n  )\n}\n"
                            "export const Row = ({ a }) => (\n  <tr>{a}</tr>\n);\n")
        self.write("s.go", "package s\nfunc Use(x struct{ a int }) int {\n\treturn x.a\n}\n")
        self.assertEqual(m.analyze(self.root / "c.jsx", "c.jsx")["symbols"],
                         ["export function Card({ title, body }) [L1-5]", "export const Row({ a }) [L6-8]"])
        self.assertEqual(m.analyze(self.root / "s.go", "s.go")["symbols"], ["func Use(x struct{ a int }) [L2-4]"])

    def test_braces_inside_generics_and_es5_methods(self):
        self.write("g.ts", "class Hono<\n  E = {},\n  S extends Schema = {},\n> {\n  route(p: string) {\n"
                           "    return this\n  }\n}\n"
                           "type Req = Wrap<{\n  Body: string;\n  Query: number;\n}>\n"
                           "function less(a: number, b: number) {\n  return a < b && b > 0\n}\n")
        self.write("r.js", "function Reply (res) {\n  this.raw = res\n}\n"
                           "Reply.prototype.send = function (payload) {\n  return this\n}\n"
                           "res.json = function json (obj) {\n  return obj\n}\n"
                           "module.exports = function build () {\n  return 1\n}\n")
        self.assertEqual(m.analyze(self.root / "g.ts", "g.ts")["symbols"],
                         ["class Hono [L1-8]", "  .route(p: string) [L5-7]", "type Req [L9-12]",
                          "function less(a: number, b: number) [L13-15]"])
        self.assertEqual(m.analyze(self.root / "r.js", "r.js")["symbols"],
                         ["function Reply(res) [L1-3]", "function Reply.send(payload) [L4-6]",
                          "function res.json(obj) [L7-9]"])
        _, out, _ = run_main(m, ["--path", str(self.root), "--engine", "python", "--find", "Reply.send"])
        self.assertIn("`r.js` — function Reply.send(payload) [L4-6]", out)

    def test_code_samples_in_comments_are_not_declarations(self):
        src = ("/**\n * Example:\n * <pre>{@code\nstatic class Fake extends Base {\n  void fake() { }\n}\n"
               " * }</pre>\n */\npublic class Real {\n    void work() {\n    }\n}\n"
               "const s = `\nfunction notReal() {}\n`\n")
        self.write("R.java", src)
        syms = m.analyze(self.root / "R.java", "R.java")["symbols"]
        self.assertEqual(syms, ["class Real [L9-12]", "  .work() [L10-11]"])
        self.write("t.ts", "/*\nexport function fake() {}\n*/\nconst s = `\nexport function alsoFake() {}\n`\n"
                           "export function real() {}\n")
        self.assertEqual(m.analyze(self.root / "t.ts", "t.ts")["symbols"], ["export function real() [L7]"])

    def test_js_regex_literals_do_not_break_ranges(self):
        src = ("class Pack {\n  run (args) {\n    out(name.replace(/^@/, '').replace(/\\//, '-'))\n"
               "    return /[{}]/.test(s) && a / b / c\n  }\n}\n\nmodule.exports = Pack\n")
        self.write("pack.js", src)
        self.assertEqual(m.analyze(self.root / "pack.js", "pack.js")["symbols"],
                         ["class Pack [L1-6]", "  .run(args) [L2-5]"])

    def test_jsx_closing_tags_are_not_regexes(self):
        src = ("export function List({ items }) {\n  return <ul>{items.map(i => <li key={i}>{i}</li>)}</ul>\n}\n"
               "export function Next() {\n  return null\n}\n")
        self.write("list.jsx", src)
        self.assertEqual(m.analyze(self.root / "list.jsx", "list.jsx")["symbols"],
                         ["export function List({ items }) [L1-3]", "export function Next() [L4-6]"])

    def test_no_semicolon_one_line_arrows_and_trailing_comments(self):
        src = ("const a = x => x * 2\n// helper for b\nconst b = (x) =>\n  x + 1\n\n"
               "// docs for c\nconst c = () => {\n  return 1\n}\n")
        self.write("n.js", src)
        self.assertEqual(m.analyze(self.root / "n.js", "n.js")["symbols"],
                         ["const a(x) [L1]", "const b(x) [L3-4]", "const c() [L7-9]"])

    def test_multiline_headers_only_inside_class_bodies(self):
        src = ("class Shop {\n  constructor ({\n    items,\n  }) {\n    this.items = items\n  }\n\n"
               "  load () {\n    fetch(url, {\n      method: 'GET',\n    })\n    Boolean(\n      x\n    )\n  }\n}\n\n"
               "function outside () {\n  render({\n    a: 1,\n  })\n}\n")
        self.write("shop.js", src)
        self.assertEqual(m.analyze(self.root / "shop.js", "shop.js")["symbols"],
                         ["class Shop [L1-16]", "  .constructor({ [L2-6]", "  .load() [L8-15]",
                          "function outside() [L18-22]"])

    def test_java_lambdas_with_statements_keep_full_range(self):
        src = ("class S {\n    public IntStream chars() {\n        return StreamSupport.intStream(\n"
               "            () -> {\n                int x = 1;\n                return x;\n            },\n"
               "            0,\n            false);\n    }\n\n    void next() {\n    }\n}\n")
        self.write("S.java", src)
        self.assertEqual(m.analyze(self.root / "S.java", "S.java")["symbols"],
                         ["class S [L1-14]", "  .chars() [L2-10]", "  .next() [L12-13]"])

    def test_unbalanced_braces_never_swallow_the_next_declaration(self):
        self.write("b.ts", "export function broken() {\n  const s = '\nexport function next() {\n  return 1\n}\n")
        syms = m.analyze(self.root / "b.ts", "b.ts")["symbols"]
        self.assertEqual(syms[0], "export function broken() [L1-2]")
        self.assertEqual(syms[1], "export function next() [L3-5]")


class TestFind(LangCase):
    def find(self, name):
        return run_main(m, ["--path", str(self.root), "--engine", "python", "--find", name])[1]

    def test_find_across_languages(self):
        out = self.find("total")
        self.assertIn("2 definition(s)", out)
        self.assertIn("- `Shop.java` — Shop.total(String currency, int qty) [L15-20]", out)
        self.assertIn('- `shop.rb` — def Cart.total(currency: "EUR") [L7-9]', out)

    def test_find_qualified_case_insensitive_and_suggestions(self):
        self.assertIn("1 definition(s):", self.find("Registry.register"))
        self.assertIn("(case-insensitive)", self.find("loadorder"))
        out = self.find("loadOrd")
        self.assertIn("No definition named", out)
        self.assertIn("Similar: `loadOrder`", out)

    def test_find_python_members(self):
        self.write("svc.py", "class Repo:\n    def save(self, x: int) -> None:\n        pass\n")
        self.assertIn("- `svc.py` — def Repo.save(x: int) -> None [L2-3]", self.find("Repo.save"))

    def test_find_rejects_empty(self):
        code, _, err = run_main(m, ["--path", str(self.root), "--find", " "])
        self.assertEqual(code, 2)


class TestSurgicalAgreesWithMap(LangCase):
    def test_symbol_ranges_equal_map_ranges(self):
        for name in EXPECTED:
            syms = m.analyze(self.root / name, name)["symbols"]
            for qual, a, b, _ in m.qualified_symbols(syms):
                quals = [q for q, *_ in m.qualified_symbols(syms)]
                if quals.count(qual) > 1:
                    continue
                code, out, _ = run_main(surgical_read, ["--file", str(self.root / name), "--symbol", qual,
                                                        "--context", "0"])
                self.assertEqual(code, 0, f"{name} {qual}: {out}")
                self.assertIn(f"(target {a}-{b})", out, f"{name} {qual}")


class TestBuildChecks(TempProject):
    def test_suggested_checks_for_new_ecosystems(self):
        for f in ("pom.xml", "build.gradle.kts", "composer.json", "Gemfile", "Package.swift", "App.csproj"):
            self.write(f, "")
        self.write("src/ShopTest.java", "class ShopTest {\n  @Test void testTotal() {}\n}\n")
        _, out, _ = run_main(m, ["--path", str(self.root), "--engine", "python"])
        for c in ("mvn -q test", "./gradlew test", "composer test", "bundle exec rake test",
                  "swift test", "dotnet test"):
            self.assertIn(f"`{c}`", out)
        self.assertIn("Tests: 1 file(s)", out)


if __name__ == "__main__":
    unittest.main()

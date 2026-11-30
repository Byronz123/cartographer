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
        "export const handler [L14-17]",
        "export class OrderService [L19-21]",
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

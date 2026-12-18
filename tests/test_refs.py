"""--refs: every use of a function, class or method."""

import re
import unittest

from helpers import TempProject, map_workspace, run_main


class TestRefs(TempProject):
    def refs(self, name, *extra):
        return run_main(map_workspace, ["--path", str(self.root), "--engine", "python", "--refs", name] + list(extra))

    def build_python(self):
        self.write("app/billing.py",
                   "class Invoice:\n"
                   "    def total(self):\n"
                   "        return 1\n"
                   "\n"
                   "def summary(inv):\n"
                   "    return inv.total()\n")
        self.write("app/report.py",
                   "from app.billing import Invoice\n"
                   "\n"
                   "def render(inv: Invoice):\n"
                   "    # total() in a comment does not count\n"
                   "    label = 'total of the invoice'\n"
                   "    return inv.total() + Invoice().total()\n")
        self.write("app/cart.py",
                   "class Cart:\n"
                   "    def total(self):\n"
                   "        return 2\n"
                   "\n"
                   "def checkout(c):\n"
                   "    return c.total()\n")
        self.write("tests/test_billing.py",
                   "from app.billing import Invoice\n"
                   "def test_total():\n"
                   "    assert Invoice().total() == 1\n")

    def test_package_reexport_counts_as_direct(self):
        self.write("pkg/__init__.py", "from pkg.core import split_at\n")
        self.write("pkg/core.py", "def split_at(x):\n    return x\n")
        self.write("tests/test_core.py", "import pkg\n\ndef test_it():\n    assert pkg.split_at(1) == 1\n")
        code, out, _ = self.refs("split_at")
        self.assertEqual(code, 0)
        verified = out.split("## Uses in the defining file", 1)[1].split("\n## ", 1)[0]
        self.assertIn("tests/test_core.py", verified)

    def test_python_uses_split_by_import_graph(self):
        self.build_python()
        code, out, err = self.refs("Invoice.total")
        self.assertEqual(code, 0, err)
        self.assertIn("- `app/billing.py` — .def total() [L2-3]", out)
        verified = out.split("## Uses in the defining file and its direct importers")[1].split("## Other")[0]
        self.assertIn("### `app/report.py` — 1 use(s)", verified)
        self.assertIn("- L6 in `render` [L3-6]: `return inv.total() + Invoice().total()`", verified)
        self.assertIn("### `app/billing.py` — 1 use(s)", verified)
        self.assertIn("- L6 in `summary` [L5-6]: `return inv.total()`", verified)
        self.assertIn("### `tests/test_billing.py` (test) — 1 use(s)", verified)
        # Cart never mentions Invoice: a same-named method elsewhere is not a use.
        self.assertNotIn("app/cart.py", out)
        # Strings and comments never count; the definition line is not a use.
        self.assertNotIn("in a comment", out)
        self.assertNotIn("total of the invoice", out)
        self.assertNotIn("L2: `def total", out)

    def test_unqualified_name_lists_every_definition_and_labels_none_as_use(self):
        self.build_python()
        code, out, _ = self.refs("total")
        self.assertEqual(code, 0)
        self.assertIn("- `app/billing.py` — .def total() [L2-3]", out)
        self.assertIn("- `app/cart.py` — .def total() [L2-3]", out)
        self.assertIn("### `app/cart.py` — 1 use(s)", out)
        self.assertRegex(out, r"\*\*Found:\*\* 4 use\(s\) in 4 file\(s\) \(1 test file\(s\)\), 2 definition\(s\)")

    def test_other_same_named_definitions_are_labelled(self):
        self.write("svc/base.py", "class Base:\n    def send(self):\n        pass\n")
        self.write("svc/http.py", "from svc.base import Base\n"
                   "class Http(Base):\n    def send(self):\n        return super().send()\n")
        _, out, _ = self.refs("Base.send")
        self.assertIn("- L3: `[defines Http.send] def send(self):`", out)
        self.assertIn("- L4 in `Http.send` [L3-4]: `return super().send()`", out)

    def test_javascript_skips_strings_and_comments(self):
        self.write("src/price.js", "export function applyTax(x) {\n  return x * 1.2;\n}\n")
        self.write("src/cart.js",
                   "import { applyTax } from './price.js';\n"
                   "// applyTax in a comment\n"
                   "const msg = \"applyTax in a string\";\n"
                   "/* applyTax\n   in a block comment */\n"
                   "export const total = (x) => applyTax(x);\n")
        code, out, _ = self.refs("applyTax")
        self.assertEqual(code, 0)
        self.assertIn("### `src/cart.js` — 2 use(s)", out)
        self.assertIn("- L1: `import { applyTax } from './price.js';`", out)
        self.assertIn("- L6 in `total` [L6-6]: `export const total = (x) => applyTax(x);`", out)
        self.assertNotIn("in a comment", out)
        self.assertNotIn("in a string", out)
        self.assertNotIn("block comment", out)

    def test_go_and_whole_words_only(self):
        self.write("go.mod", "module example.com/shop\n\ngo 1.22\n")
        self.write("tax/tax.go", "package tax\n\nfunc Apply(x int) int {\n\treturn x\n}\n")
        self.write("main.go", "package main\n\nimport \"example.com/shop/tax\"\n\n"
                   "func main() {\n\t_ = tax.Apply(1)\n\t_ = ApplyAll\n}\n")
        _, out, _ = self.refs("Apply")
        self.assertIn("### `main.go` — 1 use(s)", out)
        self.assertIn("- L6 in `main` [L5-8]: `_ = tax.Apply(1)`", out)
        self.assertNotIn("ApplyAll", out)

    def test_unknown_name_and_bad_input(self):
        self.write("a.py", "def f(): pass\n")
        code, out, _ = self.refs("nothing_here")
        self.assertEqual(code, 0)
        self.assertIn("No definition named `nothing_here`", out)
        self.assertIn("No uses of `nothing_here`", out)
        code, _, err = self.refs("not a name")
        self.assertEqual(code, 2)
        self.assertIn("--refs needs a name", err)

    def test_long_lists_are_capped_per_file(self):
        self.write("lib.py", "def ping():\n    pass\n")
        self.write("use.py", "from lib import ping\n" + "ping()\n" * 12)
        _, out, _ = self.refs("ping")
        self.assertIn("### `use.py` — 13 use(s)", out)
        self.assertIn("- … +5 more", out)
        self.assertEqual(len(re.findall(r"^- L\d+:", out, re.M)), 8)

    def test_common_name_hint_comes_before_the_list(self):
        self.write("lib.py", "def get():\n    pass\n")
        self.write("use.py", "from lib import get\n" + "get()\n" * 310)
        _, out, _ = self.refs("get", "--max-chars", "800")
        self.assertIn("> `get` is a common name. Qualify it as `Class.get`", out)

    def test_broken_python_falls_back_to_word_match(self):
        self.write("lib.py", "def ping():\n    pass\n")
        self.write("bad.py", "from lib import ping\ndef x(:\n    ping()  # ping\n    s = '''\n")
        code, out, _ = self.refs("ping")
        self.assertEqual(code, 0)
        self.assertIn("- L3: `ping()  # ping`", out)


if __name__ == "__main__":
    unittest.main()

"""Tests for v1.8 import graph: Java/Kotlin/C#/PHP/Ruby imports, tsconfig paths/baseUrl,
JS workspaces, and --impact across them."""

import json
import unittest
from pathlib import Path

from helpers import TempProject, map_workspace, run_main

m = map_workspace


class GraphCase(TempProject):
    def graph(self):
        _, _, _, infos, _ = m.scan(self.root, m.UNLIMITED_DEPTH, "python")
        return m.build_graph(infos, self.root), infos

    def importers(self, target):
        graph, _ = self.graph()
        return sorted(graph.get(target, set()))


class TestImportExtraction(unittest.TestCase):
    def test_lang2_import_strings(self):
        php = "<?php\nuse App\\Models\\User;\nuse \\Lib\\Log as L;\nrequire_once __DIR__ . '/lib/util.php';\n"
        self.assertEqual(m.extract_lang2_imports(php, "php"),
                         ["use:App\\Models\\User", "use:Lib\\Log", "file:/lib/util.php"])
        java = "import com.acme.shop.Store;\nimport static com.acme.util.Math.max;\nimport com.acme.model.*;\n"
        self.assertEqual(m.extract_lang2_imports(java, "java"),
                         ["com.acme.shop.Store", "com.acme.util.Math.max", "com.acme.model.*"])
        cs = "using System;\nusing Acme.Api;\nglobal using static Acme.Util;\nusing (var x = y) {}\nusing A = B.C;\n"
        self.assertEqual(m.extract_lang2_imports(cs, "cs"), ["System", "Acme.Api", "Acme.Util"])
        self.assertEqual(m.extract_lang2_imports("import acme.shop.Store\nimport acme.util.*\n", "kt"),
                         ["acme.shop.Store", "acme.util.*"])
        self.assertEqual(m.extract_lang2_imports("require_relative 'cart'\nrequire \"acme/payment\"\n", "rb"),
                         ["rel:cart", "req:acme/payment"])

    def test_jsonc(self):
        text = '{\n // c\n "a": "x//y", /* b */ "p": {"@app/*": ["src/app/*",],},\n}'
        self.assertEqual(m._loads_jsonc(text), {"a": "x//y", "p": {"@app/*": ["src/app/*"]}})


class TestJvmAndCs(GraphCase):
    def test_java_fqcn_static_and_wildcard(self):
        base = "src/main/java/com/acme"
        self.write(f"{base}/shop/Store.java", "package com.acme.shop;\npublic class Store {}\n")
        self.write(f"{base}/util/Math.java", "package com.acme.util;\npublic class Math {}\n")
        self.write(f"{base}/model/Item.java", "package com.acme.model;\npublic class Item {}\n")
        self.write(f"{base}/model/Price.java", "package com.acme.model;\npublic class Price {}\n")
        self.write(f"{base}/App.java", "package com.acme;\nimport com.acme.shop.Store;\n"
                   "import static com.acme.util.Math.max;\nimport com.acme.model.*;\nimport java.util.List;\n"
                   "public class App {}\n")
        app = f"{base}/App.java"
        self.assertEqual(self.importers(f"{base}/shop/Store.java"), [app])
        self.assertEqual(self.importers(f"{base}/util/Math.java"), [app])
        self.assertEqual(self.importers(f"{base}/model/Item.java"), [app])
        self.assertEqual(self.importers(f"{base}/model/Price.java"), [app])

    def test_kotlin(self):
        self.write("src/acme/shop/Store.kt", "package acme.shop\nclass Store\n")
        self.write("src/acme/Main.kt", "package acme\nimport acme.shop.Store\nfun main() {}\n")
        self.assertEqual(self.importers("src/acme/shop/Store.kt"), ["src/acme/Main.kt"])

    def test_csharp_namespaces(self):
        self.write("Api/Orders.cs", "namespace Acme.Api\n{\n    public class Orders {}\n}\n")
        self.write("Api/Users.cs", "namespace Acme.Api;\npublic class Users {}\n")
        self.write("Web/Program.cs", "using System;\nusing Acme.Api;\nnamespace Acme.Web;\nclass Program {}\n")
        self.assertEqual(self.importers("Api/Orders.cs"), ["Web/Program.cs"])
        self.assertEqual(self.importers("Api/Users.cs"), ["Web/Program.cs"])


class TestPhpAndRuby(GraphCase):
    def test_php_psr4_suffix_and_require(self):
        self.write("app/Models/User.php", "<?php\nnamespace App\\Models;\nclass User {}\n")
        self.write("lib/util.php", "<?php\nfunction util() {}\n")
        self.write("app/Http/Controller.php", "<?php\nuse App\\Models\\User;\nrequire_once __DIR__ . '/../../lib/util.php';\n")
        self.assertEqual(self.importers("app/Models/User.php"), ["app/Http/Controller.php"])
        self.assertEqual(self.importers("lib/util.php"), ["app/Http/Controller.php"])

    def test_ruby_require_relative_and_require(self):
        self.write("lib/acme/cart.rb", "module Acme\n  class Cart\n  end\nend\n")
        self.write("lib/acme/payment.rb", "class Payment\nend\n")
        self.write("lib/acme.rb", "require_relative 'acme/cart'\nrequire 'acme/payment'\nrequire 'json'\n")
        self.assertEqual(self.importers("lib/acme/cart.rb"), ["lib/acme.rb"])
        self.assertEqual(self.importers("lib/acme/payment.rb"), ["lib/acme.rb"])


class TestJsProjects(GraphCase):
    def test_tsconfig_paths_and_baseurl(self):
        self.write("tsconfig.json", '{\n  // comment\n  "compilerOptions": {\n    "baseUrl": "src",\n'
                                    '    "paths": {"@app/*": ["app/*"], "@shared": ["shared/index.ts"],},\n  },\n}\n')
        self.write("src/app/orders/service.ts", "export function save() {}\n")
        self.write("src/shared/index.ts", "export const x = 1\n")
        self.write("src/utils/format.ts", "export function fmt() {}\n")
        self.write("src/main.ts", "import { save } from '@app/orders/service'\nimport { x } from '@shared'\n"
                                  "import { fmt } from 'utils/format'\nimport React from 'react'\n")
        self.assertEqual(self.importers("src/app/orders/service.ts"), ["src/main.ts"])
        self.assertEqual(self.importers("src/shared/index.ts"), ["src/main.ts"])
        self.assertEqual(self.importers("src/utils/format.ts"), ["src/main.ts"])

    def test_nearest_tsconfig_wins_in_monorepo(self):
        self.write("tsconfig.json", '{"compilerOptions": {"paths": {"@lib/*": ["root-lib/*"]}}}')
        self.write("packages/web/tsconfig.json", '{"compilerOptions": {"baseUrl": ".", "paths": {"@lib/*": ["lib/*"]}}}')
        self.write("packages/web/lib/a.ts", "export const a = 1\n")
        self.write("root-lib/a.ts", "export const a = 2\n")
        self.write("packages/web/src/x.ts", "import { a } from '@lib/a'\n")
        self.assertEqual(self.importers("packages/web/lib/a.ts"), ["packages/web/src/x.ts"])
        self.assertEqual(self.importers("root-lib/a.ts"), [])

    def test_workspace_packages(self):
        self.write("package.json", json.dumps({"name": "mono", "workspaces": ["packages/*"]}))
        self.write("packages/utils/package.json", json.dumps({"name": "@acme/utils", "main": "dist/index.js",
                                                              "source": "src/index.ts"}))
        self.write("packages/utils/src/index.ts", "export const u = 1\n")
        self.write("packages/utils/src/strings.ts", "export const s = 1\n")
        self.write("packages/app/src/main.ts", "import { u } from '@acme/utils'\nimport { s } from '@acme/utils/strings'\n")
        self.assertEqual(self.importers("packages/utils/src/index.ts"), ["packages/app/src/main.ts"])
        self.assertEqual(self.importers("packages/utils/src/strings.ts"), ["packages/app/src/main.ts"])

    def test_broken_tsconfig_is_ignored(self):
        self.write("tsconfig.json", "{ not json")
        self.write("src/a.ts", "export const a = 1\n")
        self.write("src/b.ts", "import { a } from './a'\n")
        self.assertEqual(self.importers("src/a.ts"), ["src/b.ts"])


class TestDeterminism(GraphCase):
    def test_capped_wildcard_fanout_is_identical_across_hash_seeds(self):
        import os
        import subprocess
        import sys
        for i in range(m.MAX_FANOUT + 10):
            self.write(f"src/acme/model/M{i:03d}.java", f"package acme.model;\nclass M{i:03d} {{}}\n")
        self.write("src/acme/App.java", "package acme;\nimport acme.model.*;\nclass App {}\n")
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import map_workspace as m\n"
                "_,_,_,i,_ = m.scan(sys.argv[2], 64, 'python'); g = m.build_graph(i, sys.argv[2])\n"
                "print(sorted(t for t, imps in g.items() if 'src/acme/App.java' in imps))")
        outs = set()
        for seed in ("1", "2", "3"):
            env = {**os.environ, "PYTHONHASHSEED": seed}
            res = subprocess.run([sys.executable, "-c", code, str(Path(m.__file__).parent), str(self.root)],
                                 stdout=subprocess.PIPE, env=env, check=True)
            outs.add(res.stdout)
        self.assertEqual(len(outs), 1)
        targets = eval(outs.pop())  # noqa: S307 - our own subprocess output
        self.assertEqual(len(targets), m.MAX_FANOUT)
        self.assertEqual(targets[0], "src/acme/model/M000.java")


class TestImpactAcrossLanguages(GraphCase):
    def test_impact_report_lists_java_importers(self):
        self.write("src/com/acme/Store.java", "package com.acme;\npublic class Store {}\n")
        self.write("src/com/acme/App.java", "package com.acme;\nimport com.acme.Store;\nclass App {}\n")
        self.write("src/com/acme/AppTest.java", "package com.acme;\nimport com.acme.Store;\nclass AppTest {}\n")
        _, out, _ = run_main(m, ["--path", str(self.root), "--engine", "python", "--impact", "src/com/acme/Store.java"])
        self.assertIn("Direct importers (2): `src/com/acme/App.java`, `src/com/acme/AppTest.java`", out)
        self.assertIn("Related tests: `src/com/acme/AppTest.java`", out)


if __name__ == "__main__":
    unittest.main()

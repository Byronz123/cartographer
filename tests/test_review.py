"""review.py: security, slop and leftover rules on single lines, and the audit CLI."""

import unittest

from helpers import TempProject, run_main

import review


def hit(rel, *lines, at=1, test=False):
    found = review.check_line(rel, at, lines[at - 1], list(lines), test)
    return found and found[1]


SECURITY_CASES = [
    ("app/db.py", 'cur.execute(f"SELECT * FROM users WHERE id = {uid}")', "SQL built from a string"),
    ("app/db.py", 'cur.execute("SELECT * FROM users WHERE name = \'%s\'" % name)', "SQL built from a string"),
    ("app/db.py", 'q = "DELETE FROM orders WHERE id = " + order_id', "SQL built from a string"),
    ("src/db.ts", "await db.query(`SELECT * FROM users WHERE id = ${id}`)", "SQL built from a string"),
    ("db/user.go", 'rows, err := db.Query(fmt.Sprintf("SELECT * FROM users WHERE id = %s", id))',
     "SQL built from a string"),
    ("app/user.rb", 'User.where("SELECT * FROM users WHERE name = #{name}")', "SQL built from a string"),
    ("app/user.php", '$r = mysqli_query($c, "SELECT * FROM users WHERE id = $id");', "SQL built from a string"),
    ("app/run.py", "subprocess.run(cmd, shell=True)", "shell=True"),
    ("app/run.py", 'os.system("rm -rf " + path)', "os.system"),
    ("app/run.py", "result = eval(expr)", "eval/exec"),
    ("src/run.js", "exec(`git log ${branch}`)", "shell command built from a string"),
    ("cmd/run.go", 'exec.Command("sh", "-c", userCmd)', "through a shell"),
    ("app/cache.py", "data = pickle.loads(blob)", "pickle"),
    ("app/conf.py", "cfg = yaml.load(f)", "yaml.load"),
    ("app/http.py", "requests.get(url, verify=False)", "TLS certificate check off"),
    ("src/http.ts", "const agent = new https.Agent({ rejectUnauthorized: false })", "TLS certificate check off"),
    ("net/tls.go", "cfg := &tls.Config{InsecureSkipVerify: true}", "TLS certificate check off"),
    ("app/auth.py", 'jwt.decode(tok, key, options={"verify_signature": False})', "JWT signature not checked"),
    ("src/auth.js", "const user = jwt.decode(token)", "jwt.decode"),
    ("app/auth.py", "digest = hashlib.sha256(password.encode()).hexdigest()", "fast hash"),
    ("app/auth.py", "token = ''.join(random.choice(ALPHABET) for _ in range(32))", "predictable random"),
    ("src/auth.js", "const sessionId = Math.random().toString(36)", "predictable random"),
    ("app/web.py", 'resp.headers["Access-Control-Allow-Origin"] = "*"', "CORS"),
    ("src/app.js", "app.use(cors({ origin: '*' }))", "CORS"),
    ("app/web.py", "app.run(host='0.0.0.0', debug=True)", "debug mode on"),
    ("app/views.py", "return mark_safe(comment)", "unescaped HTML"),
    ("app/files.py", "return send_file(os.path.join(BASE, request.args['name']))", "file path from request"),
    ("app/proxy.py", "r = requests.get(request.args['url'])", "SSRF"),
    ("app/files.py", "os.chmod(path, 0o777)", "world-writable"),
    ("app/tmp.py", "name = tempfile.mktemp()", "mktemp"),
    ("app/auth.py", 'logger.info("login %s %s", user, password)', "secret written to a log"),
    ("app/settings.py", 'API_KEY = "sk-live-' + '0123456789abcdef"', "hard-coded secret"),
    ("app/settings.py", 'DB = "postgres://admin:' + 'hunter22@db:5432/app"', "password inside a connection URL"),
    ("config/keys.yml", "aws_key: AKIA" + "IOSFODNN7EXAMPLE", "cloud/API token"),
]

SAFE_LINES = [
    ("app/db.py", 'cur.execute("SELECT * FROM users WHERE id = %s", (uid,))'),
    ("app/db.py", 'cur.execute("SELECT * FROM users WHERE id = ?", [uid])'),
    ("src/db.ts", "await db.query('SELECT * FROM users WHERE id = $1', [id])"),
    ("app/msg.py", 'print(f"update {name} finished")'),
    ("app/run.py", "subprocess.run(['git', 'log', branch], check=True)"),
    ("app/ml.py", "model.eval()"),
    ("app/parse.py", "value = ast.literal_eval(text)"),
    ("app/conf.py", "cfg = yaml.safe_load(f)"),
    ("app/conf.py", "cfg = yaml.load(f, Loader=yaml.SafeLoader)"),
    ("app/auth.py", "hashed = bcrypt.hashpw(password.encode(), bcrypt.gensalt())"),
    ("app/auth.py", "token = secrets.token_urlsafe(32)"),
    ("app/files.py", "digest = hashlib.sha256(data).hexdigest()"),
    ("app/auth.py", 'logger.info("token refreshed for %s", user)'),
    ("app/settings.py", 'API_KEY = os.environ["API_KEY"]'),
    ("app/settings.py", 'DB = "postgres://${DB_USER}:${DB_PASS}@db/app"'),
]

SLOP_CASES = [
    ("app/svc.py", ("    # Initialize the counter", "    counter = 0"), "repeats the code"),
    ("app/svc.py", ("    # Loop through users", "    for user in users:"), "repeats the code"),
    ("app/svc.py", ("    # Return the result", "    return result"), "repeats the code"),
    ("src/svc.ts", ("  // Check if user exists", "  if (user) {"), "repeats the code"),
    ("app/svc.py", ("    total += 1  # increment total",), "repeats the code"),
    ("app/svc.py", ("    # Added: handle empty orders", "    if not orders:"), "narrates the change"),
    ("app/svc.py", ("    # Updated to use the new client", "    client = Client()"), "narrates the change"),
    ("src/svc.js", ("  // Now we check the token", "  verify(token)"), "narrates the change"),
    ("app/svc.py", ("    # ... rest of the code unchanged",), "placeholder"),
    ("src/svc.ts", ("  // your implementation here",), "placeholder"),
    ("app/svc.py", ("    # 🚀 start the worker", "    worker.start()"), "emoji"),
    ("app/svc.py", ("    # old_total = compute(orders)", "    total = 0"), "commented-out code"),
    ("src/svc.js", ("  // return cache.get(key);", "  return null;"), "commented-out code"),
    ("app/svc.py", ("def get_user(user_id):", '    """Get user."""', "    return db.get(user_id)"),
     "docstring repeats the name"),
]

CLEAN_COMMENTS = [
    ("app/svc.py", ("    # Retry once: the payment API drops the first call after a deploy.", "    pay()")),
    ("app/svc.py", ("    # Fixed-size window keeps memory flat under load.", "    window = deque(maxlen=100)")),
    ("app/svc.py", ("    # Added in 3.2", "    flag = True")),
    ("app/svc.py", ("    # noqa: E501",)),
    ("app/svc.py", ("def get_user(user_id):", '    """Raise KeyError when the user was deleted."""')),
    ("app/svc.py", ("    # Usage:", "    #     client.send(msg)", "    pass")),
    ("lib/route.go", ("// Static serves files, for example:", "//\trouter.Static(\"/s\", \"/var/www\")")),
    ("src/svc.ts", ("  // Users who never logged in have no session row.", "  if (!session) return null;")),
]


class TestRules(unittest.TestCase):
    def test_security_rules_find_each_case(self):
        for rel, line, expected in SECURITY_CASES:
            with self.subTest(line=line):
                found = review.check_line(rel, 1, line, [line])
                self.assertIsNotNone(found)
                self.assertEqual(found[0], "security")
                self.assertIn(expected, found[1])

    def test_safe_lines_do_not_flag(self):
        for rel, line in SAFE_LINES:
            with self.subTest(line=line):
                self.assertIsNone(review.check_line(rel, 1, line, [line]))

    def test_slop_rules_find_each_case(self):
        for rel, lines, expected in SLOP_CASES:
            at = 2 if lines[0].startswith("def ") else 1
            with self.subTest(line=lines[at - 1]):
                found = review.check_line(rel, at, lines[at - 1], list(lines))
                self.assertIsNotNone(found)
                self.assertEqual(found[0], "slop")
                self.assertIn(expected, found[1])

    def test_comments_that_say_why_do_not_flag(self):
        for rel, lines in CLEAN_COMMENTS:
            for at in range(1, len(lines) + 1):
                with self.subTest(line=lines[at - 1]):
                    self.assertIsNone(review.check_line(rel, at, lines[at - 1], list(lines)))

    def test_security_code_rules_skip_tests_and_prose_but_secrets_do_not(self):
        self.assertIsNone(review.check_line("tests/test_http.py", 1, "requests.get(u, verify=False)",
                                            [], is_test=True))
        self.assertIsNone(review.check_line("tests/test_web.js", 1, "cors({ origin: '*' })", [], is_test=True))
        self.assertIsNone(review.check_line("docs/x.md", 1, "never chmod 777 or allow origin: '*'", []))
        found = review.check_line("tests/test_k.py", 1, 'KEY = "AKIA' + 'IOSFODNN7EXAMPLE"', [], is_test=True)
        self.assertEqual(found[0], "security")

    def test_secrets_are_masked(self):
        line = 'DB = "postgres://admin:' + 'hunter22@db:5432/app"'
        shown = review.format_hit("a.py", 1, line, "security", "password inside a connection URL")
        self.assertNotIn("hunter22", shown)
        key = "AKIA" + "IOSFODNN7EXAMPLE"
        self.assertNotIn(key, review.format_hit("k.yml", 1, "key: " + key, "security",
                                                "hard-coded credential (cloud/API token)"))

    def test_markdown_heading_is_not_a_conflict_marker(self):
        self.assertIsNone(review.check_line("History.md", 2, "=======", ["Title", "======="]))
        self.assertEqual(review.check_line("a.py", 1, "=======", ["======="])[1], "merge conflict marker")


class TestAuditCli(TempProject):
    def test_audit_lists_findings_by_category_and_skips_tests(self):
        self.write("app/db.py", 'def find(cur, uid):\n    # Return the result\n'
                                '    return cur.execute(f"SELECT * FROM t WHERE id = {uid}")\n')
        self.write("tests/test_db.py", "import requests\nrequests.get('x', verify=False)\n")
        code, out, _ = run_main(review, ["--path", str(self.root)])
        self.assertEqual(code, 1)  # security findings fail the audit
        self.assertIn("Audit: 1 security, 1 slop, 0 leftover", out)
        self.assertIn("app/db.py:L3 security: SQL built from a string", out)
        self.assertNotIn("tests/test_db.py", out)
        code, out, _ = run_main(review, ["--path", str(self.root), "--only", "slop"])
        self.assertEqual(code, 0)
        self.assertIn("Audit: 1 slop", out)

    def test_clean_project_passes(self):
        self.write("app/ok.py", "def add(a, b):\n    return a + b\n")
        code, out, _ = run_main(review, ["--path", str(self.root)])
        self.assertEqual(code, 0)
        self.assertIn("Audit: 0 security, 0 slop, 0 leftover", out)


if __name__ == "__main__":
    unittest.main()

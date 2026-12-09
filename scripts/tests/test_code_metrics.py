"""门禁本身的回归：限定代码范围，区分状态写入与 WHERE 条件，并验证收紧方向。"""
import ast
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from code_metrics import ROOT, count_clicks, direct_db_calls, owned_python, regressions, ticket_write


class MetricsTests(unittest.TestCase):
    def test_inline_handlers_are_not_dom_assignments_or_text_searches(self):
        js = """btn.onclick = fn; const label = s.includes('onclick='); const onClick = item.onClick;
                const card = `<button onclick = "ok()" data-onclick="unused">OK</button>`;"""
        html = """<!-- onclick='no()' --><button ONCLICK=ok()>OK</button><script>btn.onclick = f;</script>"""
        self.assertEqual(count_clicks(Path("app.js"), js), 1)
        self.assertEqual(count_clicks(Path("index.html"), html), 1)

    def test_unimported_and_untracked_business_files_are_in_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init", "--quiet", tmp], check=True)
            (root / ".gitignore").write_text("backend/scratch.py\n", encoding="utf-8")
            for name in ("api/chat/__init__.py", "package/untested.py", "_probe.py", "scratch.py",
                         "tests/test_sample.py", "skills/marketplace/plugin.py", "scripts/dev/probe.py"):
                path = root / "backend" / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "backend/api"], cwd=root, check=True)
            self.assertEqual([p.as_posix() for p in owned_python(root, include_dev_scripts=False)],
                             ["api/chat/__init__.py", "package/untested.py"])
            self.assertIn(Path("_probe.py"), owned_python(root, include_dev_scripts=True))

    def test_database_module_and_singleton_aliases_count_as_direct_calls(self):
        tree = ast.parse("""import database as storage
from database import db as store
storage.db.update("projects", {}, "", ())
store.fetch_one("select 1")
other.update({})
project_repo.update_fields(store, project, {})
ctx.db.insert("artifacts", record)
""")
        self.assertEqual([n.lineno for n in direct_db_calls(tree)], [3, 4, 7])

    def test_ticket_updates_classify_known_dynamic_and_predicate_only(self):
        for source, expected in [
            ('db.update("tickets", {"status": new}, where, args)', "status"),
            ('db.update("tickets", {**patch, "updated_at": ts}, where, args)', "dynamic"),
            ('db.update("tickets", data=patch, where=where)', "dynamic"),
            ('db.update("tickets", {"updated_at": ts}, "status=?", args)', None),
            ('db.execute("UPDATE tickets SET updated_at=?, status=? WHERE id=?", args)', "status"),
            ('db.execute("UPDATE tickets SET updated_at=? WHERE status=?", args)', None),
            ('db.execute(f"UPDATE tickets SET {assignments} WHERE id=?", args)', "dynamic"),
            ('db.update("projects", {"status": new}, where, args)', None),
        ]:
            with self.subTest(source=source):
                self.assertEqual(ticket_write(ast.parse(source, mode="eval").body), expected)

    def test_lower_maximum_cannot_offset_another_regression(self):
        self.assertEqual(regressions({"lines": 10, "calls": 20}, {"lines": 9, "calls": 21}), ["calls: 20 -> 21"])
        with self.assertRaises(ValueError):
            regressions({"lines": 10}, {})

    def test_ci_rejects_a_relaxed_baseline_and_accepts_tightening(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init", "--quiet", tmp], check=True)
            for name in ("scripts/code_metrics.py", "scripts/check_layers.py", "backend/layers.toml"):
                (root / name).parent.mkdir(exist_ok=True)
                shutil.copyfile(ROOT / name, root / name)
            source = root / "backend" / "small.py"
            source.write_text("a = 1\nb = 2\n", encoding="utf-8")

            def cli(*args):
                return subprocess.run([sys.executable, "scripts/code_metrics.py", *args], cwd=root, capture_output=True)

            self.assertEqual(cli("--write-baseline").returncode, 0)
            subprocess.run(["git", "add", "."], cwd=root, capture_output=True, check=True)
            subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                            "-c", "commit.gpgsign=false", "commit", "-qm", "baseline"], cwd=root, check=True)
            revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
            source.write_text("a = 1\nb = 2\nc = 3\n", encoding="utf-8")
            self.assertEqual(cli("--check").returncode, 1)
            self.assertEqual(cli("--write-baseline").returncode, 1)
            baseline = root / "backend/metrics_baseline.json"
            original = baseline.read_bytes()
            altered = json.loads(original)
            altered["max_python_lines"] = 3
            baseline.write_text(json.dumps(altered), encoding="utf-8")
            self.assertEqual(cli("--check", "--previous-rev", revision).returncode, 1)
            baseline.write_bytes(original)
            source.write_text("a = 1\n", encoding="utf-8")
            self.assertEqual(cli("--check").returncode, 1)
            self.assertEqual(cli("--write-baseline").returncode, 0)
            self.assertEqual(cli("--check", "--previous-rev", revision).returncode, 0)

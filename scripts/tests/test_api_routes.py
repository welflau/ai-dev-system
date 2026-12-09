import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from check_api_routes import inspect_source
from code_metrics import ROOT
from check_layers import is_excluded, load_config


class ApiRouteTests(unittest.TestCase):
    def test_routes_not_ordinary_helpers_use_the_40_line_limit(self):
        source = "@router.api_route('/')\nasync def route():\n" + "    pass\n" * 40
        source += "def helper():\n" + "    pass\n" * 79
        count, size, issues = inspect_source(source, "api/sample.py")
        self.assertEqual((count, size, len(issues)), (1, 41, 1))
        self.assertIn("route has 41 lines", issues[0])

    def test_runtime_exclusion_does_not_hide_package_code(self):
        dirs = load_config(ROOT / "backend/layers.toml")["scan"]["exclude_dirs"]
        self.assertTrue(is_excluded("projects/example/generated.py", dirs))
        for source in ["api/projects/__init__.py", "api/projects/ue_config.py", "artifacts/store.py"]:
            self.assertFalse(is_excluded(source, dirs))

    def test_queries_with_parameters_are_flagged_but_docs_are_not(self):
        source = ('def service():\n    """SELECT notes FROM examples"""\n'
                  '    return f"SELECT {column} FROM records", "DELETE " "FROM records WHERE id=?"')
        _, _, issues = inspect_source(source, "api/sample.py")
        self.assertEqual(len(issues), 2)
        _, _, issues = inspect_source("q = 'WITH rows AS (SELECT 1) SELECT * FROM rows'", "services/sample.py")
        self.assertEqual(len(issues), 1)

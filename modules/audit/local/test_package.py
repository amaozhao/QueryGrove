"""Offline checks for a skill copied independently of the source checkout."""
from inspect import getfile
import importlib.util
import sys
from unittest.mock import patch
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]


GSC = ROOT.parents[1] / "scripts/gsc.py"

def load():
    spec = importlib.util.spec_from_file_location("audit_example", GSC)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

client = load()

class SkillPackageTests(unittest.TestCase):
    def test_resources_travel_with_skill(self):
        entry = (ROOT / "guide.md").read_text(encoding="utf-8")
        resources = re.findall(r"\]\(([^)#]+)\)", entry)
        for name in ["LICENSE", *resources]:
            if "://" in name:
                continue
            with self.subTest(resource=name):
                path = (ROOT / name).resolve(strict=True)
                self.assertTrue(path.is_relative_to(ROOT) and path.is_file())

    def test_report_uses_bundled_modules(self):
        self.assertEqual(Path(getfile(client.weekly().compute_linear_curve)).resolve().parent,ROOT/"scripts")
        self.assertEqual(Path(getfile(client.collect)).resolve(), GSC)
        self.assertEqual(Path(getfile(client.report)).resolve(), GSC)
        self.assertFalse((ROOT/"scripts/gsc.py").exists())
        self.assertFalse((ROOT/"local/search_report.py").exists())

    def test_report_does_not_shadow_offline_gsc(self):
        placeholder = object()
        original_path = sys.path[:]
        with patch.dict(sys.modules, {"gsc":placeholder}):
            report = load()
            self.assertIs(sys.modules["gsc"],placeholder)
            self.assertEqual(Path(getfile(report.report)).resolve(),GSC)
            self.assertEqual(report.SCOPE,"https://www.googleapis.com/auth/webmasters.readonly")
            self.assertEqual(sys.path,original_path)

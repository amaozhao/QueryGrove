"""Integration checks for audit resources and dependency-free command lines."""
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

AUDIT = Path(__file__).resolve().parents[1] / "modules" / "audit"


class AuditModuleTests(TestCase):
    def test_local_links_and_attribution(self):
        self.assertFalse(list(AUDIT.rglob("SKILL.md")))
        for name in ("LICENSE", "local/audit/LICENSE", "guide.md",
                     "automations/daily-autofix-rolling-draft.md",
                     "automations/weekly-four-track-scoreboard.md"):
            self.assertTrue((AUDIT / name).is_file(), name)
        for file in AUDIT.rglob("*.md"):
            # Some pages illustrate unrendered Markdown in code spans.
            body = re.sub(r"`[^`\n]*`", "", file.read_text(encoding="utf-8"))
            for link in re.findall(r"\]\(([^)#\s]+)", body):
                if "://" not in link:
                    target = (file.parent / link).resolve()
                    self.assertIn(AUDIT, target.parents)
                    self.assertTrue(target.is_file(), f"{file}: {link}")

    def run_offline(self, script, *args):
        with TemporaryDirectory() as work:
            result = subprocess.run(
                [sys.executable, "-B", str(AUDIT / "scripts" / script), *args],
                cwd=work, check=True, capture_output=True, text=True, timeout=15,
            )
        return json.loads(result.stdout)

    def test_weekly_from_an_unrelated_workspace(self):
        result = self.run_offline("weekly_scoreboard.py", "--brand-regex", "acme|akme",
                                  "--weeks", str(AUDIT / "fixtures/weeks_sample.json"))
        self.assertTrue(result["ok"])
        self.assertEqual([week["non_brand_clicks"] for week in result["weeks"]], [5, 20])
        self.assertEqual(result["headline_multiplier"], 4)
        self.assertEqual(result["tracks"]["site_total"]["pages"], 4)

    def test_watch_anomaly_and_missing_data_remain_distinct(self):
        result = self.run_offline("watch_guardrail.py", "--dry-run",
                                  "--baseline", str(AUDIT / "fixtures/watch_sample.json"))
        self.assertTrue(result["ok"])
        self.assertTrue(all(row["live_check"]["skipped"] for row in result["results"]))
        self.assertEqual([r["traffic_check"]["status"] for r in result["results"]],
                         ["ok", "anomaly", "waiting_for_data"])

from copy import deepcopy
from datetime import date, timedelta
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts.gsc import report
from scripts.opportunities import analyze


class WindowTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)

    def window(self, rows, past=False, daily=False, extra=()):
        path = self.folder / "report.csv"
        header = ("date," if daily else "") + "query,clicks,impressions,position"
        path.write_text(header + "\n" + "\n".join(rows))
        start, end = ("2026-10-11", "2026-11-07") if past else ("2026-11-08", "2026-12-05")
        return report([str(path), "--property", "sc-domain:site.example", "--country", "GB",
                       "--device", "desktop", "--start", start, "--end", end, *extra])

    def test_reference_ctr(self):
        rows = ["target,4,200,6"] + [f"control{i},3,50,5" for i in range(10)]
        labels = {q.split(",")[0]: dict(intent="technical", brand=False, group=str(i), alias=str(i))
                  for i, q in enumerate(rows)}
        def baseline():
            return analyze(self.window(rows), labels=labels, confirmed=True)["queries"][0]["ctr_comparison"]
        result = baseline()
        self.assertEqual((result["median"], result["actual"], result["gap_pp"], result["gap_clicks"]),
                         (.06, .02, 4, 8))
        self.assertTrue(result["low"])
        for field, new in [("brand", True), ("group", "0"), ("alias", "0"), ("alias", "2"),
                           ("intent", "unknown"), ("excluded", True)]:
            with self.subTest(field=field):
                original = labels["control0"].copy()
                labels["control0"][field] = new
                self.assertIsNone(baseline())
                labels["control0"] = original
        filtered = dict(self.window(rows), filtered=True)
        self.assertIsNone(analyze(filtered, labels=labels, confirmed=True)["queries"][0]["ctr_comparison"])
        rows.pop()
        self.assertIsNone(baseline())

    def test_thresholds_and_disappearance(self):
        now = self.window(["up,5,150,4","flat,14,149,15","new,1,2,14.5","small,1,99,16","zero,0,0,"])
        earlier = self.window(["up,10,120,3","flat,10,120,12","old,0,1,18","small,0,160,20","zero,0,10,16"], True)
        output = analyze(now, earlier, {"new":{"intent":"procurement"}}, confirmed=True)
        self.assertTrue(output["comparable"])
        q = {row["query"]: row for row in output["queries"]}
        self.assertEqual(q["up"]["change"]["direction"], "mixed")
        self.assertEqual(q["flat"]["change"]["direction"], "below_threshold")
        self.assertTrue(q["up"]["near_top"] and q["flat"]["near_top"])
        self.assertTrue(q["new"]["low_volume"])
        self.assertEqual(q["new"]["change"]["direction"], "new")
        self.assertEqual(q["old"]["change"]["direction"], "not_returned")
        for name in ("new","old","small","zero"):
            self.assertIsNone(q[name]["change"]["impressions_rate"])

    def test_scope_and_snapshot_validation(self):
        now = self.window(["a,0,200,5"])
        prior = self.window(["a,0,120,5"], True)
        self.assertFalse(analyze(now, prior)["comparable"])
        for key, value in (("property","sc-domain:other.example"), ("search_type","video"),
                           ("zone","UTC"), ("end","2026-11-08"), ("partial",True),
                           ("aggregation","byPage"),("filtered",True),("offset",1), ("filters",{"query":"a"})):
            with self.subTest(key=key):
                p = deepcopy(prior)
                p[key] = value
                self.assertFalse(analyze(now, p, confirmed=True)["comparable"])
        for name, value in (("device","mobile"), ("country","UNKNOWN")):
            p = deepcopy(prior)
            p["query"][0][name] = value
            self.assertFalse(analyze(now, p, confirmed=True)["comparable"])
        truncated = self.window(["a,0,200,5","b,1,200,3"], extra=["--limit","1"])
        self.assertFalse(analyze(truncated, prior, confirmed=True)["comparable"])

    def test_daily_gap(self):
        rows = [f"{date(2026,11,8) + timedelta(days=i)},a,0,10,12" for i in range(28)]
        for size in (27,28):
            result = analyze(self.window(rows[:size], daily=True), confirmed=True)
            self.assertIs(result["queries"][0]["near_top"], True if size == 28 else None)

    def test_cli(self):
        now = self.folder / "now.json"
        now.write_text(json.dumps(self.window(["a,5,200,14.3"])))
        script = Path(__file__).resolve().parents[1] / "scripts/opportunities.py"
        result = subprocess.run([sys.executable, "-B", str(script), str(now), "--confirmed"],
                                cwd=self.folder, check=True, capture_output=True)
        self.assertTrue(json.loads(result.stdout)["queries"][0]["near_top"])

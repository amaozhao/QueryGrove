import json
from copy import deepcopy
from pathlib import Path
import subprocess
import sys
import unittest

from scripts.impact import analyze

ROOT = Path(__file__).resolve().parents[1]


class ImpactTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((ROOT / "examples/impact.json").read_text())
        self.item = self.data["changes"][0]

    def row(self):
        return analyze(self.data)["results"][0]

    def test_pt_dst_and_hand_calculation(self):
        row = self.row()
        self.assertEqual(row["effective_pt"], "2026-11-01")
        self.assertEqual(
            [r["date"] for r in row["reminders"]], ["2026-11-08", "2026-11-29", "2026-12-27"]
        )
        self.assertTrue(all(r["due"] for r in row["reminders"]))
        self.assertEqual(row["status"], "comparable")
        self.assertEqual(
            row["comparison"],
            dict(
                impressions_delta=50,
                clicks_delta=10,
                ctr_delta_pp=3,
                position_improvement=4,
                impressions_growth_pct=25,
                clicks_growth_pct=100,
            ),
        )
        self.assertEqual(row["windows"]["before"]["start"], "2026-10-04")
        self.assertEqual(row["windows"]["after"]["start"], "2026-11-02")
        self.assertEqual(row["windows"]["followup"]["start"], "2026-11-30")
        self.assertEqual(row["windows"]["followup"]["end"], "2026-12-27")
        self.assertNotIn("metrics", row["windows"]["followup"])

    def test_draft_or_task_done_does_not_infer_live(self):
        for status in ("done", "pending", "draft", "published", "approved", None):
            self.item.update(status=status, queue_status="published", task="done")
            if status is None:
                self.item.pop("status")
            self.assertEqual(self.row()["status"], "not_confirmed")
            self.assertEqual(self.row()["reminders"], [])
        self.item["status"] = "live"
        for key in ("proof", "effective_at", "url"):
            saved = self.item.pop(key)
            self.assertEqual(self.row()["status"], "not_confirmed")
            self.item[key] = saved

    def test_incomplete_after_and_earliest_check(self):
        self.item.update(effective_at="2026-12-13T15:15:00+08:00")
        row = self.row()
        self.assertEqual(row["effective_pt"], "2026-12-12")
        self.assertEqual(row["available_after_days"], 13)
        self.assertEqual(row["windows"]["after"]["end"], "2027-01-09")
        self.assertEqual([r["due"] for r in row["reminders"]], [True, False, False])
        self.assertIsNone(row["comparison"])
        self.assertFalse(row["events"]["ga4"])
        self.assertNotIn("metrics", row["windows"]["after"])
        self.data.pop("final_through")
        self.assertIsNone(self.row()["available_after_days"])

    def test_mixed_dimensions_missing_or_partial_never_compared(self):
        for change in (
            {"start": "2026-11-01"},
            {"end": "2026-11-30"},
            {"complete": False},
            {"country": "AU"},
            {"device": "desktop"},
            {"scope": "different"},
            {"zone": "UTC"},
            {"search_type": "image"},
            {"aggregation": "byProperty"},
            {"grain": "query"},
            {"partial": True},
            {"missing_dates": ["2026-11-02"]},
            {"clicks": None},
            {"property": "sc-domain:elsewhere.example"},
            {"url": "https://books.example/other/"},
        ):
            with self.subTest(change=change):
                d = deepcopy(self.data)
                d["changes"][0]["windows"]["after"].update(change)
                result = analyze(d)["results"][0]
                self.assertEqual(result["status"], "waiting_for_data")
                self.assertIsNone(result["comparison"])
        self.data["country"] = "UNKNOWN"
        self.assertIsNone(self.row()["comparison"])

    def test_no_growth_percentage_for_low_sample_or_zero_base(self):
        before = self.item["windows"]["before"]
        before.update(impressions=99)
        row = self.row()
        self.assertEqual(row["status"], "low_sample")
        self.assertEqual(row["comparison"]["clicks_delta"], 10)
        self.assertIsNone(row["comparison"]["impressions_growth_pct"])
        self.assertIsNone(row["comparison"]["clicks_growth_pct"])
        before.update(impressions=200, clicks=0)
        self.assertIsNone(self.row()["comparison"]["clicks_growth_pct"])
        before.update(impressions=0)
        self.assertIsNone(self.row()["comparison"]["ctr_delta_pp"])
        self.assertIsNone(self.row()["comparison"]["position_improvement"])

    def test_no_guessed_position_or_baseline(self):
        self.item["windows"]["after"]["ranked_impressions"] = 100
        self.assertIsNone(self.row()["comparison"]["position_improvement"])
        self.item["kind"] = "new"
        row = self.row()
        self.assertEqual(row["status"], "new_page")
        self.assertNotIn("metrics", row["windows"]["before"])
        self.assertEqual(row["windows"]["after"]["metrics"]["clicks"], 20)
        self.assertIsNone(row["comparison"])

    def test_revisions_and_migration_keep_histories_separate(self):
        revised = dict(
            self.item,
            id="v3",
            effective_at="2026-11-12",
            kind="migration",
            previous_url=self.item["url"],
            url="https://books.example/new/",
        )
        self.data["changes"].append(revised)
        first, second = analyze(self.data)["results"]
        self.assertIn("v3", first["overlapping_changes"])
        self.assertIn("guide-v2", second["overlapping_changes"])
        self.assertNotEqual(first["windows"]["before"]["start"], second["windows"]["before"]["start"])
        self.assertIsNone(second["comparison"])
        self.assertEqual(second["previous_url"], self.item["url"])
        self.item["confounders"] = ["holiday"]
        self.assertIn("holiday", self.row()["confounders"])

    def test_manual_and_analytics_are_not_summed(self):
        events = self.item["events"]
        events += [
            dict(events[0]),
            dict(events[0], channel="Direct"),
            dict(events[1], confirmed=False),
            dict(events[0], url="https://books.example/elsewhere/"),
        ]
        row = self.row()
        self.assertEqual([r["count"] for r in row["events"]["ga4"]], [7])
        self.assertEqual([r["count"] for r in row["events"]["manual"]], [2])
        self.assertIn("event_timezone_differs", row["limits"])
        self.assertIn("events_not_keyword_attribution", row["limits"])

    def test_rejects_unsafe_inputs(self):
        for key, value in (
            ("url", "https://books.example.evil/"),
            ("url", "https://books.example/?key=secret"),
            ("effective_at", "2026-12-03T04:00:00"),
            ("kind", "draft"),
        ):
            with self.subTest(key=key):
                self.item[key] = value
                with self.assertRaises(ValueError):
                    self.row()
                self.setUp()
        self.item["windows"]["before"]["clicks"] = -1
        with self.assertRaises(ValueError):
            self.row()

    def test_cli_stdin_and_file(self):
        command = [sys.executable, "-B", str(ROOT / "scripts/impact.py")]
        for source in (str(ROOT / "examples/impact.json"), "-"):
            p = subprocess.run(
                [*command, source],
                input=json.dumps(self.data),
                text=True,
                check=True,
                capture_output=True,
            )
            self.assertEqual(json.loads(p.stdout), analyze(self.data))

    def test_utc_spring_boundary_and_day_56_followup(self):
        self.item.update(
            effective_at="2026-03-09T06:30:00Z",
            windows={
                "followup": {
                    "start": "2026-04-06",
                    "end": "2026-05-03",
                    "complete": True,
                    "clicks": 0,
                    "impressions": 10,
                }
            },
        )
        self.item.pop("events")
        row = self.row()
        self.assertEqual(row["effective_pt"], "2026-03-08")
        self.assertEqual(row["windows"]["before"]["start"], "2026-02-08")
        self.assertEqual(row["windows"]["after"]["end"], "2026-04-05")
        self.assertEqual(row["windows"]["followup"]["metrics"]["ctr"], 0)
        self.assertIsNone(row["comparison"])

    def test_missing_search_data_does_not_zero_manual_records(self):
        self.data.pop("final_through")
        self.item.pop("windows")
        self.assertEqual(self.row()["status"], "waiting_for_data")
        self.assertEqual(self.row()["events"]["manual"][0]["count"], 2)
        self.item["events"].append(dict(self.item["events"][1], count=1))
        with self.assertRaises(ValueError):
            self.row()

    def test_valid_migration_has_two_urls_not_a_growth_rate(self):
        self.item.update(kind="migration", previous_url="https://books.example/old/")
        row = self.row()
        self.assertEqual(row["status"], "migration")
        self.assertEqual(row["windows"]["before"]["url"], self.item["previous_url"])
        self.assertEqual(row["windows"]["after"]["url"], self.item["url"])
        self.assertIsNone(row["comparison"])

    def test_invalid_input_reports_no_private_details(self):
        error = subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts/impact.py"), "-"],
            input=json.dumps(dict(self.data, property="https://user:private@example.org/")),
            text=True,
            capture_output=True,
        )
        self.assertEqual(error.returncode, 2)
        self.assertNotIn("private", error.stderr)
        self.assertEqual(error.stdout, "")


class LandingPageTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((ROOT / "examples/landing-pages.json").read_text())
        self.visit = self.data["landings"][0]

    def result(self):
        from scripts.impact import landing_pages
        return landing_pages(self.data)

    def test_join_organic_only_with_missing_destinations(self):
        result = self.result()
        self.assertEqual(result["matched"], [
            dict(page="p1", clicks=15, sessions=18, key_event_sessions=3, session_rate=3/18)
        ])
        self.assertEqual(result["unmatched_clicks"], 4)
        self.assertEqual(result["unmatched_sessions"], 2)
        self.assertEqual(result["unmatched_share"], .1)
        self.assertFalse(result["review_mapping"])
        self.assertEqual(result["excluded_sessions"], 40)
        self.assertNotIn("sensitive", json.dumps(result))

    def test_preserve_identity_and_privacy(self):
        for suffix in ["?page=2", "/index.html", "/%2F", "/", "?token=sensitive", "?utm_product=1"]:
            with self.subTest(suffix=suffix):
                self.visit["url"] = "https://learn.example/课" + suffix
                row = self.result()
                self.assertTrue(row["review_mapping"])
                self.assertNotIn("sensitive", json.dumps(row))
                self.assertEqual(row["unmatched_sessions"], 14)

    def test_host_and_scope_conflicts(self):
        for key, value in [("url","https://other.example/课"), ("url","https://x:y@learn.example/课"),
                           ("start","2026-10-01"), ("device","desktop"), ("zone","Europe/Paris"),
                           ("ga4_property","different"), ("key_event_sessions",13), ("sessions",True)]:
            with self.subTest(key=key):
                self.visit[key] = value
                with self.assertRaises(ValueError):
                    self.result()
                self.setUp()

    def test_distinct_protocol_path_case_and_escaped_delimiters(self):
        for a,b in [("http://learn.example/x","https://learn.example/x"),
                    ("https://learn.example/A","https://learn.example/a"),
                    ("https://learn.example/a%2fb","https://learn.example/a/b")]:
            self.data["pages"][0]["url"] = a
            self.visit["url"] = b
            self.assertEqual(self.result()["matched"], [])

    def test_repeated_source_keys_and_ambiguous_page(self):
        for group in ["landings","pages"]:
            copy = dict(self.data[group][0], id="another")
            self.data[group].append(copy)
            with self.assertRaises(ValueError):
                self.result()
            self.setUp()

    def test_no_gsc_no_division_and_no_false_zeros(self):
        self.data["pages"] = []
        self.assertEqual(self.result()["unmatched_share"],1)
        self.data["landings"] = []
        result = self.result()
        self.assertIsNone(result["unmatched_share"])
        self.assertEqual(result["matched"],[])

    def test_mismatched_timezone_is_never_a_paired_rate(self):
        self.data["zone"] = "Asia/Tokyo"
        with self.assertRaises(ValueError):
            self.result()

    def test_cli(self):
        p = subprocess.run([sys.executable,"-B",str(ROOT/"scripts/run.py"),"impact",
                            "--landing-pages","-"],input=json.dumps(self.data),
                           text=True,capture_output=True,check=True)
        self.assertEqual(json.loads(p.stdout), self.result())

    def test_explicit_incomplete_or_wrong_grain_is_never_joined(self):
        for target in ("pages","landings","both"):
            for key, value in [("confirmed",False),("complete",False),("partial",True),
                               ("missing_dates", ["2026-11-02"]),("filtered",True),("query","x"),
                               ("truncated",True),("scope","other"),("search_type","image"),
                               ("aggregation","byProperty"),("grain","query")]:
                with self.subTest(target=target,key=key):
                    row = self.data if target=="both" else self.data[target][0]
                    row[key]=value
                    with self.assertRaises(ValueError):
                        self.result()
                    self.setUp()

    def test_unmatched_only_still_validates_resource(self):
        self.data["pages"] = []
        self.data["landings"] = [self.data["landings"][2]]
        for prop in ["sc-domain:wrong.example","https://other.example/", "https://learn.example/?q=bad"]:
            self.data["property"] = prop
            with self.subTest(prop=prop), self.assertRaises(ValueError):
                self.result()
        self.data["property"]="https://learn.example/courses/"
        self.assertEqual(self.result()["unmatched_sessions"],2)

    def test_tracking_and_missing_data_boundaries(self):
        self.visit["url"]="https://learn.example/课?utm_source=a&unit=2"
        self.assertEqual(self.result()["unmatched_sessions"],14)
        self.visit["url"]="https://learn.example/课?utm_source=a"
        self.visit.update(sessions=0,key_event_sessions=0)
        self.data["landings"]=[self.visit]
        self.assertIsNone(self.result()["matched"][0]["session_rate"])

    def test_organic_completions_remain_visible_without_search_console(self):
        self.data["pages"]=[]
        self.data.pop("property")
        self.data["zone"]="Asia/Shanghai"
        r=self.result()
        self.assertEqual(r["coverage"],"analytics_only")
        self.assertIsNone(r["unmatched_clicks"])
        self.assertFalse(r["review_mapping"])
        self.assertEqual(r["organic_sessions"],20)
        self.assertEqual(r["organic_key_event_sessions"],3)
        self.assertEqual(r["organic_session_rate"],.15)
        self.assertEqual(r["zone"],"Asia/Shanghai")
        self.assertNotIn("sensitive", json.dumps(r))
        self.assertNotIn("sc-domain:", json.dumps(r))

    def test_unmatched_sessions_count_toward_organic_only(self):
        self.data["landings"][2]["key_event_sessions"]=1
        self.data["landings"][3]["key_event_sessions"]=32
        r=self.result()
        self.assertEqual(r["coverage"],"both")
        self.assertEqual(r["matched"][0]["key_event_sessions"],3)
        self.assertEqual(r["organic_key_event_sessions"],4)
        self.assertEqual(r["organic_session_rate"],.2)

    def test_absent_analytics_distinguished_from_measured_zero(self):
        self.data["landings"]=[]
        r=self.result()
        self.assertEqual(r["coverage"],"search_only")
        self.assertIsNone(r["organic_key_event_sessions"])
        self.assertIsNone(r["organic_sessions"])
        self.data["landings"]=[dict(self.visit,sessions=7,key_event_sessions=0)]
        self.assertEqual(self.result()["organic_session_rate"],0)

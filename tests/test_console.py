import json
from pathlib import Path
import subprocess
import sys
from unittest import TestCase
from unittest.mock import Mock
from scripts import gsc

ROOT = Path(__file__).resolve().parents[1]


class UnifiedConsole(TestCase):
    def test_exactly_one_client_and_no_deps_for_exports(self):
        self.assertEqual(list(ROOT.glob("modules/**/gsc.py")), [])
        self.assertFalse(list(ROOT.glob("modules/**/search_report.py")))
        for cmd in ["login","query","sites","inspect","report","review","export"]:
            result = subprocess.run([sys.executable,"-B","-S",str(ROOT/"scripts/gsc.py"),cmd,"--help"],
                                    capture_output=True,text=True)
            self.assertEqual(result.returncode,0,cmd+result.stderr)
        self.assertTrue(gsc.SCOPE.endswith("webmasters.readonly"))

    def test_boundary_before_network(self):
        s = Mock()
        for url in ("https://example.test.evil/a","https://me@example.test/", "https://example.test/a#f"):
            with self.assertRaises(ValueError):
                gsc.inspect(s, "sc-domain:example.test", url)
        s.post.assert_not_called()

    def test_offline_join_only_attributes_true_pairs(self):
        base = dict(complete=True,missing_dates=[],days_returned=28,
                    queries=[dict(query="first",clicks=1,impressions=25,position=8.3),
                             dict(query="second",clicks=0,impressions=4,position=15)],
                    pages=[dict(page="https://example.test/b",impressions=14,clicks=3,position=3)],
                    pairs=[dict(page="https://example.test/a",query="second",impressions=1,clicks=0,position=5)],
                    property_total=dict(impressions=75,clicks=5,position=3),
                    row_counts=dict(queries=2,pages=1,pairs=1))
        data = dict(property="sc-domain:example.test",host="example.test",dataState="final",
                    type="web",timezone="America/Los_Angeles",comparable=True,
                    current=dict(base,start="2026-10-29",end="2026-11-25"),
                    previous=dict(base,start="2026-10-01",end="2026-10-28"))
        result=gsc.review(data, "example.test")
        self.assertEqual(result["current"]["property_total"]["impressions"],75)
        self.assertEqual(result["current"]["visible_impressions"],29)
        self.assertEqual(result["terms"][0]["observed"],[])
        self.assertEqual(result["terms"][1]["observed"][0]["page"],"https://example.test/a")
        self.assertIsNone(result["terms"][0]["near_top"])
        confirmed=gsc.review(data,"example.test",confirmed=True)
        self.assertTrue(confirmed["terms"][0]["near_top"])
        self.assertTrue(confirmed["comparable"])
        self.assertFalse(result["comparable"])
        with self.assertRaises(ValueError):
            gsc.review(data,"different.example")
        data["current"]["complete"]=False
        self.assertFalse(gsc.review(data,"example.test",confirmed=True)["comparable"])

    def test_index_date_is_not_proof_of_text(self):
        page = "https://example.test/original/"
        prop = "sc-domain:example.test"
        row = dict(url=page,verdict="PASS",index_status_available=True, googleCanonical=page,
                   lastCrawlTime="2026-12-13T05:00:00Z",pageFetchState="SUCCESSFUL")
        check = dict(property=prop,inspections=[row])
        update = dict(url=page,status="live",effective_at="2026-12-13T13:39:00+08:00",proof="readback")
        def state():
            return gsc.page_review("example.test",prop,[],check,dict(site="example.test",changes=[update]))[0]
        self.assertEqual(state()["recrawl"],"before_change")
        row["lastCrawlTime"]="2026-12-13T06:00:00Z"
        self.assertEqual(state()["recrawl"],"after_change")
        self.assertIsNone(state()["content_version_verified"])
        update["effective_at"]="2026-12-12"
        self.assertEqual(state()["recrawl"],"same_pt_day")
        update["status"]="draft"
        self.assertEqual(state()["recrawl"],"no_confirmed_change")
        update["status"]="live"
        row["pageFetchState"]="BLOCKED_ROBOTS_TXT"
        self.assertEqual(state()["recrawl"],"not_confirmed")
        check["property"]="sc-domain:other.test"
        with self.assertRaises(ValueError): state()

    def test_sample_does_not_invent_index_or_page_metrics(self):
        page="https://example.test/p/"
        row=gsc.page_review("example.test","sc-domain:example.test",[],crawl=[
            {"url":page,"initial_status":200,"html_checked":True,"h1_count":1}])[0]
        self.assertIsNone(row["performance"])
        self.assertIsNone(row["verdict"])
        self.assertEqual(row["http"],200)
        with self.assertRaises(ValueError):
            gsc.page_review("example.test","sc-domain:example.test",[],crawl=[{"url":"https://attacker.test/x"}])

    def test_url_prefix_and_raw_query_offset(self):
        from unittest.mock import Mock
        self.assertFalse(gsc.in_property("https://example.test/docs","https://example.test/docstore/"))
        self.assertTrue(gsc.in_property("https://example.test/docs/","https://example.test/docs/focus/"))
        self.assertFalse(gsc.in_property("https://example.test/docs/","https://example.test/docs"))
        s=Mock()
        s.post.return_value.json.return_value={"rows":[]}
        gsc.request_page(s,"sc-domain:example.test","2026-01-01","2026-01-31",["page","query"],25,75)
        self.assertIn("sc-domain%3Aexample.test",s.post.call_args.args[0])
        self.assertEqual(s.post.call_args.kwargs["json"],{
            "type":"web","dataState":"final","startDate":"2026-01-01","endDate":"2026-01-31",
            "dimensions":["page","query"],"rowLimit":25,"startRow":75})

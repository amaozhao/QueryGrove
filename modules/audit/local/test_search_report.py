"""Run offline with the local GSC venv from this directory."""
import unittest
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch
import re

import importlib.util
from pathlib import Path
spec = importlib.util.spec_from_file_location("querygrove_gsc", Path(__file__).resolve().parents[3]/"scripts/gsc.py")
report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report)


class SearchReportTests(unittest.TestCase):
    def test_partial_window(self):
        self.assertFalse(report.coverage({"2026-11-09"}, date(2026,10,16), date(2026,11,12))["complete"])
        self.assertTrue(report.coverage({"2026-11-09"}, date(2026,11,9), date(2026,11,9))["complete"])

    def test_coverage_counts_only_distinct_calendar_days_in_window(self):
        days = ["2026-11-09", "2026-11-09", "2026-11-09-extra", "2026-11-12"]
        window = report.coverage(days, date(2026, 11, 9), date(2026, 11, 11))
        self.assertEqual(window["days_returned"], 1)
        self.assertEqual(window["missing_dates"], ["2026-11-10", "2026-11-11"])
        self.assertFalse(window["complete"])

    def test_property_boundary(self):
        for url in ["https://example.org.other/p", "https://example.org@other.com/", "javascript:x"]:
            self.assertFalse(report.in_property("sc-domain:example.org", url))
        self.assertTrue(report.in_property("sc-domain:example.org","https://www.example.org/a"))
        self.assertFalse(report.in_property("https://example.org/a/","https://example.org/abc/"))

    def test_overlay_and_host(self):
        def page(url):
            return {"page":url, "clicks":1, "impressions":5, "position":4}
        pages = [page("https://test/book/a"), page("https://test/blog/z"), page("https://other/blog/x")]
        segments = report.split_pages(pages, "test", {"product":re.compile("^/book/"),"guide":re.compile("^/blog/")})
        self.assertEqual([(segments[k] or {}).get("rows") for k in ("product","guide","opportunity","outside_host")], [1,1,2,1])
        self.assertIsNone(segments["category"])

    @patch.object(report, "LIMIT", 1)
    def test_pages_and_dimensions(self):
        session = Mock()
        offsets = []
        def post(url, json, timeout):
            offsets.append(json["startRow"])
            self.assertEqual(json["dataState"], "final")
            result = Mock()
            result.json.return_value = {"rows":[{"keys":["/p","term"],"clicks":0}]} if offsets == [0] else {}
            return result
        session.post.side_effect = post
        rows = report.rows(session, "sc-domain:test", "2026-11-01", "2026-11-28", ["page","query"])
        self.assertEqual(offsets,[0,1])
        self.assertEqual(rows,[{"page":"/p","query":"term","clicks":0}])

    def test_inspection_keeps_urls_with_no_index_status(self):
        session = Mock()
        missing, present = Mock(), Mock()
        missing.json.return_value = {"inspectionResult": {}}
        present.json.return_value = {"inspectionResult": {"indexStatusResult": {"verdict": "PASS"}}}
        session.post.side_effect = [missing, present]
        urls = ["https://example.org/book/a", "https://example.org/book/b"]

        results = [report.inspect(session, "sc-domain:example.org", url) for url in urls]

        self.assertEqual([result["url"] for result in results], urls)
        self.assertFalse(results[0]["index_status_available"])
        self.assertIsNone(results[0]["verdict"])
        self.assertTrue(results[1]["index_status_available"])
        self.assertEqual(results[1]["verdict"], "PASS")

    def test_invalid_scope_or_brand_stops_before_requests(self):
        for override in ({"host": "www.example.org:443"}, {"host": "www.example.org/books"},
                         {"host": "www.example.org@outside.org"}, {"brand": ""}, {"brand": "  "}):
            with self.subTest(override=override):
                session = Mock()
                with self.assertRaises(ValueError):
                    report.collect(session, report_args(**override))
                session.post.assert_not_called()

    def test_property_scope_and_target_host_are_distinct(self):
        result = collect_example()
        scope = result["data_scope"]
        self.assertTrue(result["comparable"])
        self.assertEqual(scope["comparable"], "property_total")
        self.assertEqual(scope["queries"]["scope"], "property")
        self.assertEqual(scope["pairs"]["coverage"], "returned_rows_only")
        self.assertEqual(scope["segments"]["scope"], "target_host_except_outside_host")
        self.assertEqual(result["current"]["row_counts"]["target_host_pages"], 1)
        self.assertEqual(result["current"]["segments"]["product"]["clicks"], 10)
        self.assertEqual(result["current"]["segments"]["outside_host"]["clicks"], 40)
        self.assertEqual(result["current"]["visible_nonbrand"]["non_brand_clicks"], 40)
        self.assertTrue(result["scoreboard"]["ok"])
        self.assertEqual(result["scoreboard"]["scope"], "property")
        self.assertEqual(result["scoreboard"]["coverage"], "returned_visible_queries_only")
        self.assertEqual(result["date_probe"]["latest_returned"], "2026-11-09")
        self.assertEqual(result["date_probe"]["days_since_latest"], 3)

    def test_missing_date_and_empty_query_sample_do_not_pass_scoreboard(self):
        for kwargs, complete in (({"missing_date": date(2026, 11, 6)}, False),
                                 ({"weekly_rows": []}, True)):
            with self.subTest(kwargs=kwargs):
                result = collect_example(**kwargs)
                self.assertEqual(result["current"]["complete"], complete)
                self.assertEqual(result["comparable"], complete)
                self.assertFalse(result["scoreboard"]["ok"])
                self.assertNotIn("headline_multiplier", result["scoreboard"])


def report_args(**overrides):
    return SimpleNamespace(**({
        "site": "sc-domain:example.org",
        "host": "WWW.example.org",
        "brand": "sample brand",
        "category": "^/category/",
        "product": "^/book/",
        "guide": "^/blog/",
    } | overrides))


def collect_example(missing_date=None, weekly_rows=None):
    one_day = timedelta(days=1)
    final_date = date(2026, 11, 9)
    queries = [{"query": "sample topic", "clicks": 40, "impressions": 400}]

    def query(session, site, start, end, dims):
        if dims == ["date"]:
            dates = [start + one_day * n for n in range((end - start).days + 1)]
            return [{"date": str(day)} for day in dates if day <= final_date and day != missing_date]
        if dims == []:
            return [{"clicks": 50, "impressions": 500, "ctr": 0.1, "position": 8}]
        if dims == ["query"]:
            return weekly_rows if (end - start).days == 6 and weekly_rows is not None else queries
        if dims == ["page"]:
            return [
                {"page": "https://www.example.org/book/a", "position": 8, "clicks": 10, "impressions": 100},
                {"page": "https://other.example.org/book/b", "position": 8, "clicks": 40, "impressions": 400},
            ]
        return [{"page": "https://other.example.org/book/b", **queries[0]}]

    with patch.object(report, "datetime") as clock, patch.object(report, "rows", side_effect=query):
        clock.now.return_value = datetime(2026, 11, 12)
        return report.collect(Mock(), report_args())


if __name__ == "__main__":
    unittest.main()

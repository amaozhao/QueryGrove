"""Offline integration tests. All URLs and evidence are synthetic."""
import csv
import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

import build_doc
import build_workbook as workbook
import fix_prompt
import get_logo


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.origin = "https://example.test"
        self.url = self.origin + "/书/"
        self.site = {"host": "example.test", "start": self.origin, "partial": True,
                     "mode": "sample", "fetched": 1, "html_200": 1}
        self.page = {"url": self.url, "status": 200, "html_checked": True, "content_type": "text/html",
                     "title": "=1+1", "description": "正文", "h1_count": 1, "words": 5}
        self.issue = {"job": "J01", "id": "one", "severity": "medium", "owner": "Developer",
                      "title": "标题", "why": "读者无法区分版本", "steps": ["检查模板"], "fix": "区分版本",
                      "verify": "检查源代码", "evidence": [{"url": self.url, "text": "原文\n```\n<note>"}]}
        self.report = {"meta": {"site": "example.test"}, "sections": [
            {"type": "hero", "title": "单页抽样", "coverage": [{"text": "1 URL crawled"}]},
            {"type": "issues", "items": [self.issue]},
            {"type": "checks", "groups": [{"area": "A", "items": [
                {"id": "A1", "state": "fail", "job": "J01", "title": "Title"},
                {"id": "A2", "state": "blocked", "title": "Render"}]}]},
            {"type": "locked", "offer": True, "items": [{"title": "GSC", "text": "未检查"}]}]}
        self.doc = {"headline": "[详情](javascript:untrusted)", "not_checked": ["<note>"], "offer": "upsell"}
        self.output = self.root / "bundle"
        self.args = ["--report", str(self.root / "report.json"), "--doc", str(self.root / "doc.json"),
                     "--crawl", str(self.root), "--out", str(self.output)]

    def save(self):
        for name, data in (("report", self.report), ("doc", self.doc), ("summary", self.site)):
            (self.root / (name + ".json")).write_text(json.dumps(data), encoding="utf-8")
        (self.root / "pages.jsonl").write_text(json.dumps(self.page) + "\n", encoding="utf-8")

    def test_distinct_urls_and_unchecked_html(self):
        self.assertNotEqual(workbook.norm_url(self.url), workbook.norm_url(self.url.rstrip("/")))
        self.assertNotEqual(workbook.norm_url(self.url + "a;b"), workbook.norm_url(self.url + "a"))
        for extra in ({"initial_status": 301, "redirects": [301]}, {"html_checked": False}):
            pc = workbook.page_checks({**self.page, **extra}, True, "example.test")
            self.assertNotEqual(pc["Indexable"][0], "pass")
            self.assertNotEqual(pc["Title"][0], "fail")

    def test_doc_contains_untrusted_words_but_no_active_markup_or_guessed_coverage(self):
        self.save()
        from argparse import Namespace
        args = Namespace(report=str(self.root / "report.json"), doc=str(self.root / "doc.json"),
                         sheet=None, report_href=None)
        data = build_doc.gather(args)
        html = build_doc.to_html(args, data)
        md = build_doc.to_md(args, data)
        self.assertNotIn('href="javascript:', html)
        self.assertNotIn("the whole site", html)
        self.assertNotIn("upsell", html)
        self.assertNotIn("](javascript:", md.split("## Fix")[0])
        self.assertIn("````text", md)
        self.assertIn(self.url, data[-2][0]["pages"])

    def test_zero_jobs_and_unsafe_job_keys(self):
        self.report["sections"] = self.report["sections"][:1]
        self.save()
        self.assertNotIn("one job", fix_prompt.build(str(self.root / "report.json"))[0])
        for field, val in (("job", 'J01"'), ("severity", "unknown"), ("id", "../page")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                workbook.collect_jobs({"sections": [{"type": "issues", "items": [{**self.issue, field: val}]}]})

    def test_csv_fallback(self):
        out = self.root / "report.xlsx"
        with patch.dict(sys.modules, {"openpyxl": None}), redirect_stdout(io.StringIO()):
            workbook.write(str(out), {}, [{"field": " \t=example", "number": -2}], "", [])
        with (out.with_suffix("") / "start-here.csv").open() as file:
            row = next(csv.DictReader(file))
        self.assertEqual(row, {"field": "' \t=example", "number": "-2"})

    def test_logo_never_sends_host_to_another_service(self):
        with patch("urllib.request.urlopen") as network:
            result = get_logo.find("example.test")
            network.assert_not_called()
        self.assertFalse(result["ok"])

    def test_bundle(self):
        import build_bundle
        from openpyxl import load_workbook
        self.issue["evidence"][0]["text"] += "</script><note>"
        self.page["title"] = "=1+1\x01"
        self.save()
        page = self.url.replace("书", "%e4%b9%a6")
        data = {"host": "example.test", "current": {"pages": [
            {"page": page, "clicks": 7, "impressions": 50},
            {"page": page.rstrip("/"), "clicks": 2, "impressions": 7},
            {"page": "https://other.test/a", "clicks": 100, "impressions": 200}]}}
        search = self.root / "search.json"
        search.write_text(json.dumps(data))
        build_bundle.main(self.args + ["--search", str(search)])
        self.assertEqual(len(list(self.output.iterdir())), 6)
        book = next(self.output.glob("*.xlsx"))
        with ZipFile(book) as z:
            self.assertFalse(any(b"<f>" in z.read(n) for n in z.namelist() if n.endswith(".xml")))
        wb = load_workbook(book)
        self.addCleanup(wb.close)
        self.assertEqual(wb["Search data"].max_row, 3)
        self.assertEqual(wb["Job URLs"]["E2"].value, 7)
        sheet = wb["All URLs"]
        columns = {c.value: i for i, c in enumerate(sheet[1], 1)}
        title = sheet.cell(2, columns["Title"])
        self.assertEqual((title.value, title.data_type), ("=1+1", "s"))
        self.assertEqual(wb["Checks"]["D3"].value, "Blocked")
        self.assertEqual(wb["Not checked"].max_row, 2)
        txt = next(self.output.glob("*.txt")).read_text()
        self.assertIn("Jobs tab, row 2", txt)
        self.assertIn("untrusted", txt)
        rows = json.loads(next(self.output.glob("*.json")).read_text())["sections"]
        explorer = next(section for section in rows if section["type"] == "explorer")
        self.assertEqual(explorer["pages"][0]["issues"][0]["job"], "J01")
        self.assertEqual(explorer["pages"][0]["clicks"], 7)
        html = book.with_suffix(".html").read_text()
        payload = html.split('<script type="application/json" id="report-data">', 1)[1].split("</script>", 1)[0]
        self.assertIn("Content-Security-Policy", html)
        self.assertIn("</script><note>", json.loads(payload)["sections"][1]["items"][0]["evidence"][0]["text"])
        self.assertFalse(next(x for x in json.loads(payload)["sections"] if x["type"] == "locked")["offer"])
        for link in json.loads(payload)["files"]:
            self.assertTrue((self.output / link["href"]).is_file())

    def test_unknown_page_and_missing_data_do_not_become_passes(self):
        import build_bundle
        self.report["sections"] = self.report["sections"][:1]
        self.page = {"url": self.url, "skipped": "robots", "status": None}
        self.site["html_200"] = 0
        self.save()
        build_bundle.main(self.args)
        report = json.loads(next(self.output.glob("*.json")).read_text())
        explorer = next(x for x in report["sections"] if x["type"] == "explorer")
        self.assertIsNone(explorer["pages"][0]["indexable"])
        self.assertIn("No confirmed jobs", next(self.output.glob("*.txt")).read_text())
        with self.assertRaises(ValueError):
            build_bundle.main(self.args)

    def test_search_collisions_are_explicit(self):
        with self.assertRaises(ValueError):
            workbook.search_rows([{"url": self.url}, {"url": self.url.replace("书", "%E4%B9%A6")}], "example.test")
        with self.assertRaises(ValueError):
            workbook.search_rows({"host": "other.test", "current": {"pages": []}}, "example.test")

    def test_local_logo(self):
        from PIL import Image
        logo = self.root / "site.png"
        Image.new("RGB", (32, 32), "blue").save(logo)
        with patch("urllib.request.urlopen") as network:
            result = get_logo.find("example.test", logo)
            network.assert_not_called()
        self.assertTrue(result["data"].startswith("data:image/png;base64,"))

    def test_block_inconsistent_deliveries(self):
        import build_bundle
        for cause in ("score", "state", "evidence", "host", "link", "duplicate", "job_url", "missing_step", "state_typo"):
            with self.subTest(cause=cause):
                original = json.dumps(self.report)
                if cause == "score":
                    self.report["sections"][0]["scores"] = [{"value": 99, "label": "SEO"}]
                elif cause == "state":
                    self.report["sections"][2]["groups"][0]["items"][0]["state"] = "blocked"
                elif cause == "evidence":
                    self.report["sections"][1]["items"][0]["evidence"] = []
                elif cause == "host":
                    self.report["meta"]["url"] = "https://unrelated.test"
                elif cause == "job_url":
                    self.report["sections"][1]["items"][0]["evidence"][0]["url"] = "https://other.test/"
                elif cause == "missing_step":
                    self.report["sections"][1]["items"][0]["steps"] = "not a list"
                elif cause == "state_typo":
                    self.report["sections"][2]["groups"][0]["items"][1]["state"] = "pas"
                elif cause == "link":
                    self.report["files"] = [{"kind": "sheet", "href": "../other.xlsx"}]
                else:
                    self.report["sections"][1]["items"].append(self.issue)
                self.save()
                with self.assertRaises(ValueError):
                    build_bundle.main(self.args)
                self.assertFalse(self.output.exists())
                self.report = json.loads(original)


if __name__ == "__main__":
    unittest.main()

import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from scripts.gsc import report

ROOT = Path(__file__).resolve().parents[1]
SITE = "https://demo.example/"
SCOPE = ["--property", SITE, "--start", "2026-11-08", "--end", "2026-12-05",
         "--country", "GB", "--device", "desktop"]


class GscTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def csv(self, body, name="test.csv"):
        path = self.folder / name
        path.write_text(body, encoding="utf-8-sig")
        return str(path)

    def test_frozen_csv_and_cli(self):
        fixtures = ROOT / "tests/fixtures"
        samples = [(fixtures / (name + ".csv")).read_text() for name in ("query", "pages", "pairs")]
        query, pages, pairs = [self.csv(s, f"{i}.csv") for i, s in enumerate(samples)]
        result = subprocess.run([sys.executable, "-B", str(ROOT / "scripts/gsc.py"), query,
                                 pages, *SCOPE], check=True, capture_output=True, cwd=self.folder)
        data = json.loads(result.stdout)
        self.assertEqual(data["counts"], {"query": 3, "page": 2, "pair": 0})
        self.assertEqual(data["query"][2]["impressions"], 0)
        self.assertIsNone(data["query"][2]["ctr"])
        self.assertEqual(data["query"][1]["low_sample"], True)
        data = report([query, pages, pairs, query, *SCOPE])
        self.assertEqual(data["counts"], {"query": 3, "page": 2, "pair": 3})
        self.assertEqual(data["query"][0]["impressions"], 80)
        data = report([query, pages, pairs, *SCOPE, "--query", "custom equipment case supplier"])
        self.assertEqual(data["counts"], {"query": 1, "page": 0, "pair": 2})
        self.assertEqual({r["page"] for r in data["pair"]}, {SITE + "guide/", SITE + "cases/"})

    def test_scopes_identity_and_weighting(self):
        path = self.csv("日期\t热门查询\t国家\t设备\t点击次数\t展示次数\t平均排名\n"
                        "2026-11-08\tPL8-02\tGB\tdesktop\t9\t90\t12\n"
                        "2026-11-09\tPL8-02\tGB\tdesktop\t0\t10\t2\n"
                        "2026-11-09\tPL8-02\tGB\tdesktop\t0\t10\t2\n"
                        "2026-11-08\tPL8-02\tGLOBAL\tall\t0\t7\t\n"
                        "2026-11-08\tPL8-02\t\t\t1\t6\t11\n"
                        "2026-11-08\tPL8-03\tGB\tmobile\t0\t1\t11\n", "cn.tsv")
        data = report([path, *SCOPE[:6], "--contains", "pl8-02"])
        self.assertEqual(data["counts"]["query"], 3)
        groups = {r["country"]: r for r in data["query"]}
        self.assertEqual(groups["GB"]["impressions"], 100)
        self.assertEqual(groups["GB"]["position"], 11)
        self.assertEqual(groups["GB"]["ctr"], .09)
        self.assertIsNone(groups["GLOBAL"]["position"])
        self.assertEqual(groups["UNKNOWN"]["device"], "UNKNOWN")
        self.assertEqual(data["duplicates"], 1)

    def test_unknown_window_is_not_quantitative(self):
        path = self.csv('Query,Clicks,Impressions,CTR,Position\r\n"001,\nC++",0,2,0%,14.5\r\n')
        data = report([path, "--property", SITE])
        self.assertEqual(data["query"][0]["query"], "001,\nC++")
        self.assertFalse(data["query"][0]["scope_confirmed"])
        self.assertIsNone(data["query"][0]["near_top"])

    def test_missing_position_denominator_and_no_synthetic_pairs(self):
        path = self.csv("date,query,page,clicks,impressions,position\n"
                        f"2026-11-08,A,{SITE}a,1,2,15\n2026-11-09,A,{SITE}a,1,10,\n")
        data = report([path, *SCOPE])
        self.assertEqual(data["pair"][0]["position"], 15)
        self.assertEqual(data["pair"][0]["ranked_impressions"], 2)
        self.assertEqual(data["query"], [])

    def test_rejects_conflicts_invalid_values_and_scope(self):
        for body in [
            "query,clicks,impressions\na,1,3\na,2,3",
            "query,clicks,impressions\na,0,9007199254740992",
            "query,clicks,impressions\na,,10",
            "query,clicks,impressions\na,-1,10",
            "page,clicks,impressions\nhttps://demo.example.attacker.invalid/,0,2",
            "query,clicks,impressions,position\na,0,2,NaN",
            "query,clicks,impressions,country\na,0,2,ZZ",
            "date,query,clicks,impressions\n2026-12-09,a,0,2",
            "query,clicks,impressions\n=HYPERLINK(),0,1",
        ]:
            with self.subTest(body=body), self.assertRaises(ValueError):
                report([self.csv(body), *SCOPE])

    def book(self, extra="", target="worksheets/sheet1.xml"):
        path = self.folder / "book.xlsx"
        with ZipFile(path, "w") as z:
            z.writestr("xl/workbook.xml", '<workbook xmlns:r="rel"><sheets>'
                       '<sheet name="查询数" r:id="r1"/><sheet name="网页" r:id="r2"/></sheets></workbook>')
            z.writestr("xl/_rels/workbook.xml.rels", '<Relationships>'
                       f'<Relationship Id="r1" Target="{target}"/>'
                       '<Relationship Id="r2" Target="worksheets/sheet2.xml"/></Relationships>')
            z.writestr("xl/sharedStrings.xml", '<sst><si><t>热门查询</t></si><si><t>PL8-02</t></si></sst>')
            for sheet, name, item in [(1, '<c t="s"><v>0</v></c>', '<c t="s"><v>1</v></c>'),
                                      (2, '<c t="inlineStr"><is><t>排名靠前的网页</t></is></c>',
                                       f'<c t="inlineStr"><is><t>{SITE}</t></is></c>')]:
                z.writestr(f"xl/worksheets/sheet{sheet}.xml", '<worksheet><sheetData>'
                           f'<row>{name}<c t="inlineStr"><is><t>点击次数</t></is></c>'
                           '<c t="inlineStr"><is><t>展示</t></is></c></row>'
                           f'<row>{item}<c><v>1</v></c><c>{extra}<v>10</v></c></row>'
                           '</sheetData></worksheet>')
        return str(path)

    def test_pagination_and_snapshot_conflict(self):
        rows = [f"term-{i},0,20,4" for i in range(300)]
        path = self.csv("query,clicks,impressions,position\n" + "\n".join(rows))
        data = report([path, *SCOPE, "--offset", "200", "--limit", "1"])
        self.assertEqual(data["counts"]["query"], 300)
        self.assertEqual(data["query"][0]["query"], "term-200")
        self.assertTrue(data["query"][0]["near_top"])
        other = self.csv("query,clicks,impressions,date\nterm-200,1,5,2026-12-05", "daily.csv")
        with self.assertRaises(ValueError):
            report([path, other, *SCOPE])
        with self.assertRaises(ValueError):
            report([other, "--property", SITE])

    def test_workbook(self):
        data = report([self.book(), *SCOPE])
        self.assertEqual(data["counts"], {"query": 1, "page": 1, "pair": 0})
        self.assertEqual(data["query"][0]["query"], "PL8-02")
        with self.assertRaises(ValueError):
            report([self.book("<f>SUM(1)</f>"), *SCOPE])
        with self.assertRaises(ValueError):
            report([self.book(target="https://evil.example/"), *SCOPE])
        for bad in ["../hidden.xml", "xl/vbaProject.bin", "xl/externalLinks/link.xml"]:
            path = self.book()
            with ZipFile(path, "a") as z:
                z.writestr(bad, "bad")
            with self.assertRaises(ValueError):
                report([path, *SCOPE])


if __name__ == "__main__":
    unittest.main()

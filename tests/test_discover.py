import json
from pathlib import Path
import subprocess
import sys
import unittest
from scripts.discover import discover


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.seed = {"site":"new.example", "country":"GB", "language":"en", "as_of":"2026-12-27",
                     "roots":[{"term":"sample vial rack", "lenses":["sourcing","fit"],
                               "uses":["shared labs"],"models":["K-02"]}]}

    def test_empty_site(self):
        draft = discover(self.seed)
        self.assertGreaterEqual(len(draft["probes"]), 3)
        self.assertIn("K-02 dimensions", [r["query"] for r in draft["candidates"]])
        self.assertTrue(all(r["verified_demand"] is False for r in draft["candidates"]))
        self.assertFalse(draft["tasks"])
        self.assertNotIn("US", draft["scope"].values())

    def test_two_stage_evidence_and_deduplication(self):
        self.seed["records"] = [
            dict(id="R",kind="question",url="https://public.example/help",date="2026-12-20",country="GB",summary="Will it fit the drawer?"),
            dict(id="S",kind="question",url="https://public.example/help?utm_source=a#reply",date="2026-12-20",country="GB",summary="Paraphrase"),
            dict(id="B",kind="vendor",url="https://catalog.example/p1",summary="Table of drawer sizes"),
        ]
        self.seed["tasks"] = [dict(root="sample vial rack",task="fit",need="Check the drawer",
            queries=["rack for shallow drawers","rack for shallow  drawers"], refs=["R","S","B"],
            coverage="partial",proof="Table A",next="check depth")]
        result=discover(self.seed)
        self.assertEqual(result["tasks"][0]["question_count"],1)
        self.assertEqual(result["tasks"][0]["route"],"review_section")
        self.assertEqual(len([r for r in result["candidates"] if 'shallow' in r["query"]]),1)
        self.assertEqual(result["tasks"][0]["references"],["R","S","B"])
        self.assertFalse(result["candidates"][0]["verified_demand"])

    def test_no_vendor_promotion_or_wrong_scope(self):
        for kind,country,day in [("vendor","GB","2026-12-01"),("question","GB","2025-02-01"),
                                 ("question","US","2026-12-05"),("question","GB","2027-01-01")]:
            self.seed.update(records=[dict(id="s",kind=kind,country=country,date=day,
                       url="https://shop.example/review",summary="dimensions")],
                       tasks=[dict(root="sample vial rack",task="fit",need="Does it fit?",
                                   queries=["drawer clearance"],refs=["s"],coverage="absent",proof="A",next="read samples")])
            row=discover(self.seed)["tasks"][0]
            self.assertEqual(row["current_questions"],0)
            self.assertEqual(row["route"],"verify")

    def test_no_transmission_or_cross_site(self):
        self.seed["roots"][0]["term"]="private@client.example"
        with self.assertRaises(ValueError):
            discover(self.seed)
        self.seed["roots"][0].update(term="pump",public=False)
        self.assertEqual(discover(self.seed)["probes"],[])
        self.seed["roots"][0]["site"]="other.example"
        with self.assertRaises(ValueError):
            discover(self.seed)

    def test_unknown_references_and_bad_urls(self):
        self.seed.update(tasks=[dict(root="sample vial rack",task="fit",need="Can I fit it?",
                                 queries=["rack dimensions"],refs=["missing"],coverage="partial",next="check")])
        with self.assertRaises(ValueError):
            discover(self.seed)
        self.seed["records"]=[dict(id="missing",kind="question",summary="size",url="file:///private")]
        with self.assertRaises(ValueError):
            discover(self.seed)

    def test_rotation_and_scope(self):
        self.seed["roots"].append({"term":"holder","lenses":["sourcing","kit"]})
        a=discover(self.seed,limit=2)
        b=discover(self.seed,limit=2,offset=a["next_offset"])
        self.assertEqual(len({r["paths"][0]["root"] for r in a["candidates"]}),2)
        self.assertFalse({r["query"] for r in a["candidates"]}&{r["query"] for r in b["candidates"]})
        self.assertEqual(discover(self.seed),discover(self.seed))

    def test_chinese(self):
        script=Path(__file__).resolve().parents[1]/"scripts/discover.py"
        r=subprocess.run([sys.executable,"-B",str(script),"--seed","检索增强生成","--language","zh-Hans",
                          "--lens","reading"],text=True,capture_output=True,check=True)
        data=json.loads(r.stdout)
        self.assertEqual(data["scope"]["country"],"UNKNOWN")
        from scripts.intent import classify
        self.assertTrue(any("先读" in x["query"] for x in data["candidates"]))
        self.assertFalse(any("招标" in row["search"] for row in data["probes"]))
        for q in ("入门 AI 智能体选哪本","程序设计先读哪一本","分布式系统入门先读哪本"):
            self.assertEqual(classify(q)["intent"],"selection")

    def test_new_site_review_needs_a_specific_recent_question(self):
        row = dict(id="U", kind="inquiry",country="GB",summary="Does it fit a narrow drawer?",
                   reference="ticket-7",date="2026-12-12",verified=True,task="fit")
        self.seed.update(records=[row],tasks=[dict(task="fit",root="sample vial rack",need="drawer fit",
             queries=["vial rack drawer dimensions"],refs=["U"],coverage="absent",proof="owner checked",next="check proof")])
        self.assertEqual(discover(self.seed)["tasks"][0]["route"],"review_article")
        row.update(task="ordering")
        self.assertEqual(discover(self.seed)["tasks"][0]["route"],"verify")
        row.update(kind="question",task="fit",url="https://new.example/help")
        self.assertEqual(discover(self.seed)["tasks"][0]["current_questions"],0)

    def test_no_analytics_and_no_search_device(self):
        from scripts.score import evaluate
        example = Path(__file__).resolve().parents[1]/"examples/decisions.json"
        item = json.loads(example.read_text())[0]
        item.update(device="UNKNOWN")
        item["review"]["observed"] = [dict(id="fake",url="https://cases.example/a",date=item["as_of"],
                                           impressions=90,kind="pair")]
        item["evidence"].append(dict(id="G",kind="gsc",date=item["as_of"],impressions=90,position=5,
                                     start="2026-11-08",complete=True))
        scored = evaluate(item)
        self.assertEqual((scored["decision"],scored["confidence"],scored["parts"]["O"],scored["observed"]),
                         ("article","medium",8,[]))
        item["country"]="UNKNOWN"
        self.assertEqual(evaluate(item)["decision"],"verify")

    def test_reader_without_a_sales_signal(self):
        from scripts.score import evaluate
        self.seed.update(records=[dict(id="r1",kind="reader",country="GB",reference="interview-7",
           summary="Which resource should I read first?",date="2026-12-17",task="reading",verified=True)])
        record = discover(self.seed)["sources"][0]
        self.assertEqual(record["kind"],"reader")
        score = evaluate(dict(site="new.example",query="reading list",country="GB",device="UNKNOWN",
             language="en",task="reading",fit="family",intent="selection",as_of="2026-12-27",evidence=[record]))
        self.assertEqual(score["base"],48)

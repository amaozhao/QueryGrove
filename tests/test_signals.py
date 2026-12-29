import json
from copy import deepcopy
from pathlib import Path
from unittest import TestCase
from scripts.signals import audit, searches
from scripts.score import evaluate


class SignalTests(TestCase):
    def setUp(self):
        self.first = dict(id="n1",event="A-01",country="GB",
                          kind="rfq",access="original",date="2026-12-02",
                          url="https://a.example/notices/1",task="handover",
                          locator="Lot 3",text="List per-station parts separately",
                          verified=True,match="direct",checked="2026-12-27")
        self.second=dict(self.first,id="n2",event="B-01",
                         url="https://b.example/buy",text="Separate shared items from each station",date="2026-10-22")
        self.topic=dict(task="handover",need="Separate shared equipment from individual kits",coverage="gap",
                        inventory="owner checked the catalog",difference="The old page covers a single unit",
                        deliverable="Two completed line lists for a class set")
        self.input=dict(site="kits.example",as_of="2026-12-27",markets=["GB","AU"],
                        topics=[self.topic],records=[self.first,self.second])

    def test_real_project_and_notices_count_once(self):
        self.input["records"].append(dict(self.first,id="n3",kind="award",url="https://a.example/result",date="2026-12-20"))
        out=audit(self.input)
        self.assertEqual(out["recent_events"],2)
        self.assertEqual(out["last_30"],1)
        self.assertEqual(out["topics"][0]["route"],"investigate_article")
        self.assertEqual(len(out["topics"][0]["markets"]["GB"]),2)
        self.assertNotIn("article",out["topics"][0].get("decision",""))

    def test_boundaries_not_crawl_dates_or_deadlines(self):
        for value,expected in [("2026-09-28",0),("2026-09-29",1),("2026-12-28",0),(None,0)]:
            self.input.update(records=[dict(self.first,date=value,deadline="2027-01-31")])
            self.assertEqual(audit(self.input)["recent_events"],expected)
        for value,expected in [("2026-11-27",0),("2026-11-28",1)]:
            self.input.update(records=[dict(self.first,date=value)])
            self.assertEqual(audit(self.input)["last_30"],expected)
        self.input.update(records=[dict(self.first,date="2026-08-31"),
                                   dict(self.first,id="r",kind="award",date="2026-12-25")])
        self.assertEqual(audit(self.input)["recent_events"],0)

    def test_missing_or_irrelevant_proof_never_promotes(self):
        for change in [dict(kind="vendor"),dict(kind="award"),dict(kind="amendment"),dict(kind="grant"),
                       dict(verified=False),dict(access="index"),dict(country="UNKNOWN"),dict(country="US"),
                       dict(country="GLOBAL"),dict(url="https://sub.kits.example/a"),dict(url="file:///x"),
                       dict(match="adjacent"),dict(checked="2026-08-04"),dict(locator=""),
                       dict(site="other.example"),dict(task="other"),dict(revoked=True)]:
            self.input["records"]=[dict(self.first,**change)]
            with self.subTest(change=change):
                self.assertEqual(audit(self.input)["recent_events"],0)

    def test_same_event_or_url_and_no_duplicates_by_relabelling(self):
        for change in [dict(url=self.first["url"]+"?utm_source=repost"),
                       dict(text=self.first["text"]),dict(event="A-01")]:
            self.input["records"]=[self.first,dict(self.second,**change)]
            self.assertNotEqual(audit(self.input)["topics"][0]["route"],"investigate_article")
        self.input["records"]=[self.first,dict(self.first,id="n2",revoked=True)]
        self.assertEqual(audit(self.input)["recent_events"],0)

    def test_country_and_coverage_separation(self):
        self.second["country"]="AU"
        t=audit(self.input)["topics"][0]
        self.assertEqual(set(t["markets"]),{"GB","AU"})
        self.assertEqual(t["route"],"cross_market_review")
        self.second["country"]="GB"
        for coverage,route in [("partial","review_section"),("complete","hold"),("scheduled","hold"),
                               ("unknown","verify"),("excluded","exclude")]:
            self.topic["coverage"]=coverage
            self.assertEqual(audit(self.input)["topics"][0]["route"],route)
        self.topic.update(coverage="gap",inventory="")
        self.assertEqual(audit(self.input)["topics"][0]["route"],"verify")

    def test_market_ledger_to_score(self):
        article=json.loads((Path(__file__).resolve().parents[1]/"examples/decisions.json").read_text())[0]
        article.update(site="kits.example",country="GB",device="UNKNOWN",task="handover",as_of="2026-12-27",
                       query="what comes in a class set",intent="procurement")
        article["review"].update(history="clear",question="n1",next="https://kits.example/contact",
                                 applicable=True,pages=[],inventory="confirmed empty site")
        asset=dict(article["evidence"][2],task="handover")
        article["evidence"]=audit(self.input)["evidence"]+[asset]
        result=evaluate(article)
        self.assertEqual((result["parts"]["D"],result["parts"]["I"],result["confidence"]),(5,20,"low"))
        self.assertEqual(result["decision"],"verify")
        self.second.update(kind="question")
        article["evidence"]=audit(self.input)["evidence"]+[asset]
        self.assertEqual(evaluate(article)["decision"],"article")
        for key,value in [("country","US"),("access","index"),("task","other"),("verified",False)]:
            bad=deepcopy(article)
            bad["evidence"][0][key]=value
            self.assertNotEqual(evaluate(bad)["decision"],"article")
        article["review"]["applicable"]=False
        self.assertEqual(evaluate(article)["decision"],"verify")

    def test_search_windows_and_private_inputs(self):
        rows=searches("sample kits","2026-12-27",["en","es"],"business")
        self.assertEqual({r["days"] for r in rows},{30,90})
        self.assertTrue(any("licitación" in r["search"] for r in rows))
        self.assertTrue(any("after:2026-11-27" in r["search"] for r in rows))
        self.assertFalse(searches("secret@example.org","2026-12-27",["en"]))

    def test_anonymous_general_question_without_location(self):
        self.input.pop("markets")
        self.topic["location_independent"]=True
        for row in self.input["records"]:
            for k in ("event","country"):
                row.pop(k)
            row["kind"]="question"
        result=audit(self.input)
        self.assertEqual(result["unlocated"],["n1","n2"])
        self.assertFalse(result["evidence"])
        self.assertEqual(result["topics"][0]["route"],"review_general_topic")
        self.topic.pop("location_independent")
        self.assertEqual(audit(self.input)["topics"][0]["route"],"verify")

    def test_repeated_question_needs_no_user_or_organization(self):
        for row in self.input["records"]:
            row.pop("event")
            row.update(kind="request")
        r=audit(self.input)
        self.assertEqual(r["recent_events"],2)
        self.assertEqual(r["topics"][0]["route"],"investigate_article")
        self.assertTrue(all(x["kind"]=="public" for x in r["evidence"]))

    def test_sector_queries_stay_on_topic(self):
        from scripts.discover import discover
        for term,lens,expects in [("CRM","software","迁移"),("清洁服务","local","预约"),
                                  ("古典诗词","reading","读"),("护肤霜","selection","回购"),
                                  ("正则表达式","learning","练习")]:
            row=dict(term=term,lenses=[lens],models=["Pro"])
            result=discover(dict(as_of="2026-12-27",roots=[row],language="zh-Hans"))
            probes=str(result["probes"])
            self.assertNotIn("招标",probes)
            self.assertIn(expects,probes)
            self.assertNotIn("Pro尺寸",str(result["candidates"]))
        plan=searches("thé","2026-12-27",["fr"],"consumer",{"fr":{"choice":"comparatif dégustation"}})
        self.assertIn("dégustation",plan[0]["search"])

    def test_review_does_not_automatically_mean_purchase_intent(self):
        self.input["records"]=[dict(self.first,kind="review")]
        self.assertEqual(audit(self.input)["recent_events"],0)
        self.input["records"][0]["decision_context"]="cannot transfer old records"
        self.assertEqual(audit(self.input)["recent_events"],1)

    def test_general_editorial_topic_without_region_or_transaction(self):
        a = json.loads((Path(__file__).resolve().parents[1]/"examples/decisions.json").read_text())[0]
        a.update(country="UNKNOWN",device="UNKNOWN",intent="learning",location_independent=True)
        a["evidence"][1].update(kind="reader")
        a["review"].update(history="clear",cta="indirect")
        result=evaluate(a)
        self.assertEqual((result["decision"],result["parts"]["I"],result["observed"]),("article",6,[]))
        a["evidence"][1].update(kind="inquiry")
        self.assertEqual(evaluate(a)["decision"],"verify")
        a["evidence"][1].update(kind="reader")
        a.update(intent="procurement")
        self.assertEqual(evaluate(a)["decision"],"verify")

    def test_no_duplicate_credits_from_copies_and_results(self):
        self.input["records"]=[self.first,dict(self.second,lineage="n1")]
        self.assertEqual(audit(self.input)["recent_events"],1)
        self.input["records"]=[self.first,dict(self.second,kind="cancelled",event="A-01")]
        self.assertEqual(audit(self.input)["recent_events"],0)

    def test_software_and_local_services_do_not_require_an_article(self):
        item=json.loads((Path(__file__).resolve().parents[1]/"examples/decisions.json").read_text())[0]
        for form in ("service","landing","feature"):
            item["review"].update(format=form, history="clear")
            self.assertEqual(evaluate(item)["decision"],form)

    def test_packaged_example_and_non_english_prompts(self):
        example=Path(__file__).resolve().parents[1]/"examples/signals.json"
        result=audit(json.loads(example.read_text()))
        self.assertEqual(result["recent_events"],3)
        self.assertEqual(result["last_30"],2)
        self.assertEqual([x["route"] for x in result["topics"]],["investigate_article","review_section"])
        self.assertEqual(len(searches("photos","2026-12-27",["fr"],"reader")),2)

    def test_already_qualified_roots(self):
        from scripts.discover import discover
        for term,lens,lang,bad in [
            ("science kit","kit","en","kit kit"), ("入门套装","kit","zh","套装套装"),
            ("text editor subscription","software","en","migrate from"),
            ("排课软件许可证","software","zh","迁移"),
            ("calipers dimensions","fit","en","dimensions dimensions"),
            ("paper sizes","learning","en","how does paper sizes"),
        ]:
            r=discover(dict(as_of="2026-12-27",language=lang,roots=[dict(term=term,lenses=[lens])]))
            self.assertNotIn(bad,str([v["query"] for v in r["candidates"]]))

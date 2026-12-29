import json
from copy import deepcopy
from pathlib import Path
import unittest

from scripts.score import evaluate, tier


class ScoreTest(unittest.TestCase):
    def setUp(self):
        data = Path(__file__).resolve().parents[1] / "examples/decisions.json"
        self.article, self.section, self.fiction, self.notes = json.loads(data.read_text())
        self.review = self.section["review"]

    def test_worked_examples(self):
        a, b = map(evaluate, (self.article, self.section))
        self.assertEqual((a["decision"], a["priority"], a["topicScore"]), ("article",88,88))
        self.assertEqual(a["pages"][0]["score"],45)
        self.assertEqual((b["decision"], b["priority"], b["topicScore"]), ("section",89,81))
        self.assertEqual(b["pages"][0]["score"],90)
        self.review.pop("observed")
        b = evaluate(self.section)
        self.assertEqual((b["pages"][0]["score"], b["observed"], b["decision"]), (75, [], "section"))
        self.section["evidence"].pop()
        self.assertEqual(evaluate(self.section)["decision"], "verify")

    def test_no_demand_and_low_sample(self):
        e = evaluate(self.notes)
        self.assertEqual((e["priority"],e["confidence"],e["decision"],e["topicScore"]), (46,"none","verify",None))
        self.notes.update(intent="procurement", evidence=[dict(self.section["evidence"][0],impressions=2,position=14.5)])
        self.notes["review"].update(self.review,missing="补一份清单")
        self.notes.update(site="tubes.example", country="GB", language="en")
        e = evaluate(self.notes)
        self.assertEqual((e["priority"], e["confidence"], e["decision"]), (64,"low","verify"))

    def test_decisions(self):
        self.assertEqual(evaluate(self.fiction)["decision"],"hold")
        for form in ("product","category"):
            self.article["review"]["format"] = form
            self.assertEqual(evaluate(self.article)["decision"],form)
        self.review.update(gap="core")
        self.assertEqual(evaluate(self.section)["decision"], "refresh")
        self.review.update(gap="duplicate",duplicate_proof="D2")
        self.review["pages"].append(dict(self.review["pages"][0],url="https://tubes.example/other/"))
        self.assertEqual(evaluate(self.section)["decision"], "consolidate")
        self.review.update(history="scheduled")
        self.assertEqual(evaluate(self.section)["decision"],"hold")
        self.review.update(eligibility="excluded")
        self.assertEqual(evaluate(self.section)["decision"],"exclude")

    def test_unknown_stale_and_partial(self):
        self.article["country"]="UNKNOWN"
        self.assertEqual(evaluate(self.article)["decision"],"verify")
        self.section["evidence"]=[dict(self.section["evidence"][0],date="2026-07-05")]
        e=evaluate(self.section)
        self.assertEqual((e["parts"]["D"],e["confidence"],e["parts"]["P"]),(0,"low",10))
        self.review["pages"][0].pop("proof")
        e=evaluate(self.section)
        self.assertIsNone(e["pages"][0]["score"])
        self.assertEqual(e["decision"],"verify")
        self.section.pop("review")
        self.assertIsNone(evaluate(self.section)["priority"])

    def test_duplicates_and_independence(self):
        q=self.article["evidence"][1]
        self.article["evidence"] += [dict(q),dict(q,id="copy",lineage="Q1")]
        e=evaluate(self.article)
        self.assertEqual((e["parts"]["D"],e["parts"]["V"]),(10,5))
        self.assertEqual(e["decision"], "article")
        self.article["evidence"] = [dict(q,kind="public",reference="https://forum.example/topic/1"),
                                    dict(q,kind="suggest",id="S",reference="suggestion-1")]
        e=evaluate(self.article)
        self.assertEqual((e["parts"]["D"],e["confidence"],e["decision"]),(10,"medium","verify"))
        self.article["review"].update(history="rejected")
        self.assertEqual(evaluate(self.article)["decision"],"hold")

    def test_different_scope_or_missing_checks(self):
        self.section["evidence"][1]["country"]="AU"
        self.assertEqual(evaluate(self.section)["confidence"],"low")
        self.review["observed"][0]["device"]="mobile"
        self.assertFalse(evaluate(self.section)["observed"])
        self.review.pop("inventory")
        self.assertIsNone(evaluate(self.section)["priority"])

    def test_numeric_boundaries(self):
        self.assertEqual([tier(x) for x in (54,55,74,75)],["hold","reserve","reserve","priority"])
        row=self.section["evidence"][0]
        row["impressions"]=20
        for pos, expected in [(4,15),(15,15),(15.01,10),(30,10),(30.01,4)]:
            row["position"]=pos
            self.assertEqual(evaluate(self.section)["parts"]["O"],expected)

    def test_no_demand_transfer_between_tasks(self):
        inquiry = self.article["evidence"][1]
        inquiry["query"] = "custom hard case supplier"
        e = evaluate(self.article)
        self.assertEqual((e["confidence"], e["parts"]["I"], e["decision"]), ("none",10,"verify"))
        self.assertTrue(e["warnings"])
        inquiry.update(query="how to fit a gimbal and camera together", same_task="Q1 核实为同一分仓决策")
        self.assertEqual(evaluate(self.article)["priority"], 88)
        inquiry["task"] = "quotation"
        self.article["task"] = "layout"
        self.assertEqual(evaluate(self.article)["decision"],"verify")

    def test_observations_require_actual_evidence(self):
        row = self.review["observed"][0]
        for change in ({"impressions":0}, {"query":"unrelated"}, {"kind":"rank","position":None}):
            self.review["observed"] = [dict(row,**change)]
            self.assertEqual(evaluate(self.section)["observed"],[])
        self.review["observed"] = [dict(row,url="https://tubes.example/unread")]
        self.assertEqual(evaluate(self.section)["decision"], "verify")

    def test_no_new_page_until_existing_task_and_rejection_checked(self):
        r = self.article["review"]
        r["pages"][0]["task"] = "same"
        self.assertEqual(evaluate(self.article)["decision"],"verify")
        r.pop("reopened_by")
        self.assertEqual(evaluate(self.article)["decision"],"hold")
        r.update(history="scheduled")
        self.assertEqual(evaluate(self.article)["parts"]["P"],20)

    def test_equal_pages_and_mismatched_material(self):
        page = self.review["pages"][0]
        page["interchangeable"] = True
        self.review["pages"].append(dict(page,url="https://tubes.example/second/"))
        self.review["observed"] = []
        self.assertEqual(evaluate(self.section)["decision"],"verify")
        self.review.update(assignment="owner confirmed original comparison", conflict=True)
        self.assertEqual(evaluate(self.section)["decision"],"verify")
        self.review.update(conflict=False)
        self.assertEqual(evaluate(self.section)["decision"],"section")

    def test_no_traffic_can_pass_with_a_real_problem_and_first_party_assets(self):
        a = self.article
        a["review"].update(history="clear", pages=[], inventory="站主核实该区域新站尚无文章")
        self.assertFalse(any(r["kind"] == "gsc" for r in a["evidence"]))
        self.assertEqual(evaluate(a)["article_checks"]["missing"], [])
        self.assertEqual(evaluate(a)["decision"], "article")
        a["evidence"][1]["kind"] = "reader"
        self.assertEqual(evaluate(a)["decision"], "article")
        self.assertEqual(evaluate(a)["parts"]["I"], 10)

    def test_an_article_requires_traceable_checks_not_just_flags(self):
        for key in ("plans", "drafts", "rejections", "checked", "cta"):
            with self.subTest(key=key):
                a = deepcopy(self.article)
                a["review"]["checks"].pop(key)
                result = evaluate(a)
                self.assertEqual(result["decision"], "verify")
                self.assertIsNone(result["topicScore"])
                self.assertTrue(result["article_checks"]["missing"])
        for changes in ({"distinct_proof":""}, {"material":"a claimed file"}, {"question":"K1"},
                        {"question":"missing"}, {"next":"https://outside.example/"},
                        {"independent":False}, {"checks":{"checked":"2026-12-10"}}):
            with self.subTest(changes=changes):
                a = deepcopy(self.article)
                a["review"].update(changes)
                self.assertNotEqual(evaluate(a)["decision"],"article")
        self.article["review"]["checks"]["checked"] = "2026-12-06"
        self.assertEqual(evaluate(self.article)["decision"], "verify")

    def test_independent_question_must_match_and_be_current(self):
        for bad in ({"task":"pricing"}, {"task":None}, {"verified":False}, {"date":"2026-02-01"},
                    {"text":""}, {"reference":""}, {"country":"US"}, {"revoked":True}):
            a = deepcopy(self.article)
            a["evidence"][1].update(bad)
            a["evidence"].append(dict(self.section["evidence"][0], impressions=35))
            with self.subTest(change=bad):
                result = evaluate(a)
                self.assertEqual(result["decision"],"verify")
                self.assertIsNone(result["topicScore"])

    def test_evidence_cannot_authorize_an_unrelated_or_unlicensed_asset(self):
        for bad in ({"task":"other"}, {"rights":"pending"}, {"origin":"competitor"},
                    {"site":"wrong.example"}, {"difference":""}, {"reference":""},
                    {"verified":False}, {"revoked":True}):
            a = deepcopy(self.article)
            a["evidence"][2].update(bad)
            with self.subTest(change=bad):
                result = evaluate(a)
                self.assertEqual(result["decision"],"verify")
                self.assertIsNone(result["topicScore"])
                self.assertEqual(result["parts"]["U"],0)

    def test_coverage_beats_new_angle_claim(self):
        self.article["review"]["pages"][0].update(task="same",object="exact",coverage="complete")
        e = evaluate(self.article)
        self.assertEqual(e["decision"],"hold")
        self.assertIsNone(e["topicScore"])

    def test_public_rewrites_and_competitor_cannot_manufacture_evidence(self):
        q = self.article["evidence"][1]
        q.update(kind="public", reference="https://forum.example/topic/1#question")
        self.article["review"]["applicable"] = True
        self.article["evidence"].extend([
            dict(q, id="copy", kind="suggest", reference="https://forum.example/topic/1?utm_source=x"),
            dict(q, id="mirror", kind="reader", lineage="Q1"),
            dict(q, id="rival", kind="competitor", reference="https://rival.example/entry")
        ])
        e = evaluate(self.article)
        self.assertEqual((e["parts"]["D"],e["confidence"],e["decision"]), (5,"low","verify"))
        self.assertIsNone(e["topicScore"])
        self.article["evidence"] = [dict(q,kind="competitor")]
        self.assertEqual(evaluate(self.article)["confidence"],"none")

    def test_external_only_needs_two_distinct_sources_and_applicability(self):
        q = self.article["evidence"][1]
        q.update(kind="public", reference="https://forum.example/thread/1")
        self.article["evidence"].append(dict(q,id="s1",kind="suggest",reference="approved-feed-21"))
        self.assertEqual(evaluate(self.article)["decision"],"verify")
        self.article["review"]["applicable"] = True
        result = evaluate(self.article)
        self.assertEqual(result["decision"],"article")
        self.assertEqual((result["confidence"], result["parts"]["O"]), ("medium",0))

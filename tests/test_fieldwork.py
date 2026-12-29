"""Public discovery and editorial experiments, without analytics or commercial identity."""

from unittest import TestCase
from scripts.signals import audit
from scripts.discover import discover


class Fieldwork(TestCase):
    def setUp(self):
        self.one = dict(
            id="q1",
            kind="question",
            task="reading",
            url="https://forum.alpha.example/topics/31",
            publisher="alpha.example",
            channel="forum",
            date="2026-12-11",
            checked="2026-12-28",
            access="original",
            verified=True,
            country="UNKNOWN",
            match="direct",
            locator="Opening post",
            text="Low contrast prevents reading musical scores",
            public_title="How to read low contrast scores",
        )
        self.two = dict(
            self.one,
            id="q2",
            publisher="beta.example",
            channel="support",
            url="https://beta.example/help/2",
            text="Cannot distinguish the staves on a small display",
            public_title="Reading staves on a small display",
            date="2026-10-12",
        )
        self.topic = dict(
            task="reading",
            need="make music legible",
            root="sheet music",
            location_independent=True,
            coverage="gap",
            inventory="empty library, drafts and plans checked",
            difference="compare accessible views",
            deliverable="annotated reading test",
            criteria=["contrast", "staff spacing"],
            format="article",
            history="clear",
            next_step="try both versions",
            asset_plan="original score rendered two ways",
        )
        self.other = dict(
            task="reading",
            url="https://guide.example/contrast",
            locator="Contrast section",
            proof="Shows the contrast slider; no spacing example",
            covers=["contrast"],
            missing=["staff spacing"],
            checked="2026-12-24",
            access="original",
            verified=True,
        )
        self.data = dict(
            site="new.example",
            as_of="2026-12-28",
            topics=[self.topic],
            records=[self.one, self.two],
            alternatives=[self.other],
        )

    def plan(self):
        return audit(self.data)["topics"][0]["plan"]

    def test_no_analytics_or_country_required_for_local_pilot(self):
        out = audit(self.data)
        self.assertEqual(out["evidence"], [])
        self.assertEqual(len(out["general_evidence"]), 2)
        self.assertEqual(self.plan()["action"], "draft_pilot")
        self.assertEqual(self.plan()["events"], 2)
        self.assertEqual(self.plan()["last_30"], 1)
        self.assertEqual(self.plan()["gaps"], ["staff spacing"])
        self.assertNotIn("article_checks", self.plan())

    def test_unknown_and_conflicting_markets(self):
        self.topic["location_independent"] = False
        self.assertEqual(self.plan()["events"], 0)
        self.data.update(markets=["GB", "AU"])
        self.one.update(country="GB")
        self.two.update(country="AU")
        self.assertNotEqual(self.plan()["action"], "draft_pilot")
        self.two.update(country="GB")
        self.assertEqual(self.plan()["action"], "draft_pilot")

    def test_publication_source_lineage_and_task(self):
        for change in [
            dict(url="https://forum.alpha.example/c"),
            dict(lineage="q1"),
            dict(text=self.one["text"]),
            dict(match="adjacent"),
            dict(access="index"),
            dict(date="2026-09-29"),
            dict(country="US"),
            dict(verified=False),
            dict(kind="vendor"),
            dict(verified="yes"),
            dict(task="elsewhere"),
        ]:
            self.data["records"] = [self.one, dict(self.two, **change)]
            with self.subTest(change=change):
                self.assertNotEqual(self.plan()["action"], "draft_pilot")

    def test_no_subdomain_inflation_and_channel_ablation(self):
        self.two.update(url="https://help.alpha.example/thread", publisher="alpha.example")
        self.assertEqual(self.plan()["action"], "build_sample")
        self.data["exclude_domains"] = ["alpha.example"]
        self.assertEqual(self.plan()["events"], 0)
        self.assertEqual(audit(self.data)["general_evidence"], [])

    def test_one_real_question_can_start_research(self):
        self.data["records"] = [self.one]
        self.assertEqual(self.plan()["action"], "build_sample")
        self.data["records"] = []
        self.assertEqual(self.plan()["action"], "seek_evidence")

    def test_competitor_evidence_is_not_demand(self):
        for change in [
            dict(verified=False),
            dict(access="index"),
            dict(url="https://new.example/page"),
            dict(checked="2026-09-01"),
            dict(proof=""),
            dict(locator=""),
            dict(task="not-this"),
        ]:
            self.data["alternatives"] = [dict(self.other, **change)]
            with self.subTest(change=change):
                self.assertEqual(self.plan()["gaps"], [])
                self.assertEqual(self.plan()["events"], 2)
                self.assertEqual(self.plan()["action"], "check_answers")

    def test_another_source_answers_missing_step(self):
        self.data["alternatives"].append(
            dict(
                self.other,
                url="https://other.example/a",
                covers=["staff spacing"],
                missing=[],
                proof="Interactive spacing example",
            )
        )
        self.assertEqual(self.plan()["gaps"], [])
        self.assertEqual(self.plan()["action"], "differentiate")
        self.data["alternatives"] = [dict(self.other, missing=[])]
        self.assertEqual(self.plan()["action"], "check_answers")

    def test_content_and_history_guards(self):
        for key, val, expected in [
            ("coverage", "partial", "extend"),
            ("coverage", "complete", "hold"),
            ("coverage", "scheduled", "hold"),
            ("coverage", "excluded", "exclude"),
            ("history", "rejected", "hold"),
            ("format", "tool", "route_existing"),
            ("inventory", "", "check_inventory"),
            ("asset_plan", "", "plan_material"),
        ]:
            with self.subTest(change=key):
                before = self.topic[key]
                self.topic[key] = val
                self.assertEqual(self.plan()["action"], expected)
                self.topic[key] = before

    def test_public_only_followup_and_novel_terms(self):
        brief = dict(self.data, roots=[dict(term="sheet music", lenses=["learning"])], language="en")
        result = discover(brief)
        mined = result["mined"]
        self.assertTrue(any("contrast" in x["term"] and "q1" in x["refs"] for x in mined))
        self.assertTrue(any(p["purpose"] == "counterexample" for p in result["probes"]))
        self.assertTrue(all(not x["verified_demand"] for x in result["candidates"]))
        brief["roots"][0]["public"] = False
        self.assertFalse(discover(brief)["mined"])
        self.assertFalse(discover(brief)["probes"])

    def test_invalid_fragments_and_non_english(self):
        brief = dict(self.data, roots=[dict(term="sheet music")], language="zh")
        self.one["public_title"] = "如何看懂古典乐谱？"
        self.two["public_title"] = "owner@private.example"
        result = discover(brief)
        self.assertTrue(any("乐谱" in x["term"] for x in result["mined"]))
        self.assertNotIn("private.example", str(result["probes"]))
        self.assertNotIn("采购", str(result["probes"]))

    def test_discovery_channel_plan(self):
        result = discover(
            dict(
                site="a.example",
                roots=[dict(term="plant care")],
                language="en",
                as_of="2026-12-28",
                exclude_domains=["unwanted.example"],
            )
        )
        purposes = {p["purpose"] for p in result["probes"]}
        self.assertTrue({"community", "support", "alternative_answer", "counterexample"} <= purposes)
        self.assertTrue(all("-site:unwanted.example" in p["search"] for p in result["probes"]))
        self.assertNotIn("notice", purposes)
        with self.assertRaises(ValueError):
            discover(dict(roots=[dict(term="a")], as_of="2026-12-28", exclude_domains=["bad/path"]))

    def test_sibling_hosts_and_explicit_exclusions(self):
        self.one.update(publisher="forum.alpha.example")
        self.two.update(url="https://help.alpha.example/2", publisher="help.alpha.example")
        self.assertEqual(self.plan()["independent_publishers"], 1)
        self.data["exclude_domains"] = ["www.alpha.example", "www.guide.example"]
        self.assertEqual(self.plan()["events"], 0)
        self.assertEqual(self.plan()["checked_answers"], 0)

    def test_sensitive_urls_never_become_evidence(self):
        for arg in ("secret", "phone", "access_token", "api_key", "access%5Ftoken", "email"):
            for r in (self.other, self.one):
                r.update(url=f"https://partner.example/in?{arg}=private")
            self.assertEqual(self.plan()["events"], 1)
            self.assertEqual(self.plan()["checked_answers"], 0)
            self.assertNotIn("private", str(audit(self.data)))

    def test_exclude_unusable_answers_and_respect_veto(self):
        for flag in (dict(revoked=True), dict(match="adjacent"), dict(country="AU")):
            self.data["alternatives"] = [dict(self.other, **flag)]
            self.assertEqual(self.plan()["checked_answers"], 0)
        self.topic.update(history="rejected")
        self.assertEqual(audit(self.data)["topics"][0]["route"], "hold")

    def test_no_pii_as_search_cues(self):
        from scripts.signals import searches

        for number in ("212-555-0100", "(212) 555 0100", "+86 188 0000 0000"):
            self.one["public_title"] = "Contact " + number + " for support"
            brief = dict(self.data, roots=[dict(term="sheet music")], language="en")
            self.assertNotIn(number, str(discover(brief)))
            self.assertFalse(searches(number, "2026-12-28", ["en"]))
        self.one.update(public=False, public_title="private test field")
        self.assertNotIn("private test field", str(discover(brief)))

    def test_no_domain_pollution_with_same_url(self):
        self.other["url"] = self.one["url"]
        self.assertNotEqual(self.plan()["action"], "draft_pilot")

    def test_research_inherits_scope_without_crossing_markets(self):
        for row in [self.one, self.two]:
            row.update(country="GB")
        brief = dict(self.data, roots=[dict(term="sheet music")], country="GB")
        self.assertEqual(len(discover(brief)["fieldwork"]["evidence"]), 2)
        with self.assertRaises(ValueError):
            discover(dict(brief, markets=["AU"]))
        self.assertTrue(discover(dict(brief, topics=[], records=[], markets=[]))["candidates"])

    def test_nonprofit_and_software_do_not_force_purchase(self):
        for language, root, title in [
            ("zh", "博物馆", "如何预约无障碍参观"),
            ("en", "file export", "Recover missing attachments"),
        ]:
            self.topic["root"] = root
            self.one["public_title"] = title
            result = discover(dict(self.data, language=language, roots=[dict(term=root)]))
            self.assertTrue(result["mined"])
            self.assertEqual(result["fieldwork"]["topics"][0]["plan"]["action"], "draft_pilot")
            self.assertTrue(all("notice" != p["purpose"] for p in result["probes"]))

    def test_fresh_probes_seek_independent_answers(self):
        self.data["records"] = [self.one]
        result = discover(dict(self.data, roots=[dict(term="sheet music")]))
        for p in result["probes"]:
            if p.get("refs") and p["channel"] == "support":
                self.assertIn("-site:alpha.example", p["search"])
        self.assertTrue(result["followups"])
        self.assertTrue(all(r["refs"] for r in result["followups"]))
        self.assertTrue(all(p["days"] == 30 for p in result["followups"]))
        self.topic["coverage"] = "excluded"
        self.assertEqual(discover(dict(self.data, roots=[dict(term="sheet music")]))["mined"], [])

    def test_language_plans_and_private_opt_out(self):
        for lang in ["de", "fr", "es", "pt", "cs", "pl"]:
            result = discover(dict(as_of="2026-12-28", language=lang, roots=[dict(term="abcd")]))
            self.assertIn("alternative_answer", {p["purpose"] for p in result["probes"]})
            self.assertNotIn("not supported", str(result["probes"]))
        result = discover(
            dict(as_of="2026-12-28", language="zh", roots=[dict(term="入门阅读", public=False)])
        )
        self.assertEqual(result["followups"], [])

    def test_private_sibling_never_adds_host_to_followups(self):
        self.two.update(public=False)
        result = discover(dict(self.data, roots=[dict(term="sheet music")]))
        self.assertNotIn("beta.example", str(result))
        self.assertEqual(result["fieldwork"]["topics"][0]["plan"]["action"], "build_sample")
        self.other.update(public=False)
        self.assertEqual(self.plan()["checked_answers"], 0)

    def test_preserve_noun_phrases_and_anchor_ambiguous_terms(self):
        self.one["public_title"] = "Table of contents | shared tools"
        r = discover(dict(self.data, roots=[dict(term="sheet music")]))
        self.assertIn("Table of contents", [v["term"] for v in r["mined"]])
        self.assertTrue(
            any("shared tools" in p["search"] and "sheet music" in p["search"] for p in r["probes"])
        )
        self.assertTrue(
            any(
                p["purpose"] == "broaden"
                and "shared tools" in p["search"]
                and '"shared tools"' not in p["search"]
                for p in r["probes"]
            )
        )

    def test_do_not_split_whole_product_or_learner_names(self):
        for label in ("linear equations", "screen reader", "公立图书馆"):
            self.one["public_title"] = label
            r = discover(dict(self.data, roots=[dict(term="sheet music")]))
            self.assertIn(label, [term["term"] for term in r["mined"]])

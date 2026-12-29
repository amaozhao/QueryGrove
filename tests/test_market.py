import json
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest import TestCase

from scripts.market import assess, import_metrics
from scripts.signals import audit
from scripts.score import evaluate
from scripts.discover import discover


class MarketTests(TestCase):
    def setUp(self):
        self.target = dict(country="DE", language="de", engine="google", device="all")
        self.task = dict(
            task="lesson",
            need="Learn notation",
            root="Noten",
            format="article",
            coverage="gap",
            location_independent=True,
            history="clear",
            inventory="checked all",
            criteria=["practice"],
            deliverable="worksheet",
            asset_plan="original exercise",
            next_step="play",
            difference="worked examples",
        )
        self.question = dict(
            id="A",
            task="lesson",
            kind="question",
            country="DE",
            country_basis="explicit_location",
            country_proof="Post explicitly names Germany",
            channel="question",
            date="2026-11-30",
            checked="2026-12-28",
            access="original",
            verified=True,
            match="direct",
            publisher="lessons.example",
            locator="question",
            text="How to read clefs?",
            url="https://lessons.example/q",
        )
        self.metric = dict(
            **self.target,
            query="Noten lesen",
            provider="study A",
            reference="export 1",
            checked="2026-12-28",
            verified=True,
            snapshot="2026-11",
            match="exact",
            period="last 12 months",
            volume=120,
            kd=37,
            kd_scale=100,
            kd_kind="organic",
        )
        self.data = dict(
            site="learn.example",
            as_of="2026-12-28",
            targets=[self.target],
            topics=[self.task],
            records=[self.question],
            keywords=[dict(query="Noten lesen", task="lesson")],
            metrics=[self.metric],
        )

    def row(self):
        return assess(self.data)["markets"][0]["keywords"][0]

    def test_exact_scope_and_zero(self):
        self.metric.update(volume=0, kd=0)
        r = self.row()
        self.assertEqual(r["volume"][0]["low"], 0)
        self.assertEqual(r["difficulty"][0]["value"], 0)
        self.assertEqual(r["events"], ["A"])
        self.assertFalse(r["positive_volume"])

    def test_no_cross_country_or_language_or_intent(self):
        for patch in [
            dict(country="CN"),
            dict(country="GLOBAL"),
            dict(language="fr"),
            dict(engine="bing"),
            dict(device="mobile"),
            dict(query="Noten lesen lernen"),
            dict(match="parent"),
            dict(verified=False),
            dict(checked="2026-12-29"),
            dict(snapshot="2026-02"),
            dict(snapshot="2027-01"),
            dict(reference=""),
        ]:
            with self.subTest(patch=patch):
                self.data["metrics"] = [dict(self.metric, **patch)]
                self.assertFalse(self.row()["volume"])
                self.assertFalse(self.row()["difficulty"])

    def test_ads_trends_and_site_impressions_are_never_organic_metrics(self):
        self.metric.update(kd_kind="advertising", volume=None, ad_competition=100, trends=73)
        self.data["visibility"] = [
            dict(
                country="DE",
                query="Noten lesen",
                site="learn.example",
                device="all",
                engine="google",
                verified=True,
                start="2026-11-28",
                end="2026-12-25",
                impressions=80,
                clicks=0,
                position=11,
            )
        ]
        r = self.row()
        self.assertFalse(r["volume"] or r["difficulty"])
        self.assertEqual(r["visibility"][0]["impressions"], 80)
        self.data["visibility"][0].update(country="GLOBAL")
        self.assertFalse(self.row()["visibility"])

    def test_conflicting_providers_and_grouped_ranges(self):
        self.data["metrics"] += [
            dict(self.metric, provider="study B", reference="export 2", volume=340, kd=72)
        ]
        r = self.row()
        self.assertTrue(r["volume_disagreement"])
        self.assertEqual(len(r["volume"]), 2)
        self.assertEqual([x["value"] for x in r["difficulty"]], [37, 72])
        self.metric.update(volume="100 – 1K", match="close_variants")
        r = self.row()
        self.assertEqual((r["volume"][0]["low"], r["volume"][0]["high"]), (100, 1000))
        self.assertFalse(r["volume_disagreement"])

    def test_partial_context_cannot_validate_exact_phrase(self):
        self.metric.update(language="all", period="unknown", match="grouped")
        r = self.row()
        self.assertTrue(r["volume"])
        self.assertEqual(r["volume"][0]["scope"], "reference")
        self.assertFalse(r["positive_volume"])

    def test_invalid_numbers(self):
        for v in [True, -3, "20-5", "12,34", float("nan")]:
            with self.subTest(v=v), self.assertRaises(ValueError):
                self.metric.update(volume=v)
                self.row()
        self.metric.update(volume=None, kd=101)
        with self.assertRaises(ValueError):
            self.row()

    def test_unsupported_country_and_empty_scope(self):
        for c in ["GLOBAL", "UNKNOWN", "XX", ""]:
            self.target.update(country=c)
            with self.assertRaises(ValueError):
                self.row()

    def test_and_no_local_question_by_default(self):
        self.data["metrics"] = []
        for change in [
            dict(country="CN"),
            dict(country="UNKNOWN"),
            dict(country_proof=""),
            dict(country_basis="language"),
            dict(country_basis="domain"),
            dict(country_basis="currency"),
            dict(country_basis="delivery_only"),
            dict(match="adjacent"),
            dict(kind="vendor"),
            dict(verified=False),
        ]:
            with self.subTest(change=change):
                self.data["records"] = [dict(self.question, **change)]
                self.assertFalse(self.row()["events"])
                self.assertEqual(self.row()["action"], "seek_evidence")

    def test_same_input_results_split_by_market(self):
        self.data["targets"].append(dict(self.target, country="AT"))
        self.data["records"].append(
            dict(
                self.question,
                id="B",
                country="AT",
                country_proof="Explicit Austrian request",
                text="Practice clefs",
                url="https://other.example/b",
            )
        )
        a, b = assess(self.data)["markets"]
        self.assertEqual(a["keywords"][0]["events"], ["A"])
        self.assertEqual(b["keywords"][0]["events"], ["B"])
        self.assertEqual(b["keywords"][0]["volume"], [])

    def test_signals_and_discover_cannot_mix_markets(self):
        self.data["target_market"] = "DE"
        self.data["markets"] = ["DE", "CN"]
        self.data["records"] = [
            dict(self.question, country="CN"),
            dict(
                self.question, id="B", url="https://b.example/a", text="question two", country="UNKNOWN"
            ),
        ]
        r = audit(self.data)
        self.assertEqual(r["topics"][0]["plan"]["events"], 0)
        self.assertEqual(r["general_evidence"], [])
        r = discover(dict(self.data, roots=[dict(term="Noten")]))
        self.assertEqual(r["fieldwork"]["topics"][0]["plan"]["events"], 0)

    def test_score_market_guard(self):
        item = dict(
            query="lesson",
            site="learn.example",
            country="DE",
            target_market="DE",
            device="all",
            language="de",
            task="lesson",
            intent="learning",
            fit="direct",
            as_of="2026-12-28",
        )
        for ev in [
            dict(kind="reader", verified=True),
            dict(kind="planner", value=100, verified=True),
            dict(kind="gsc", impressions=120),
            dict(kind="public", country="DE", verified=True),
            dict(kind="reader", country="CN", verified=True),
        ]:
            result = evaluate(dict(item, evidence=[dict(ev, id="e", date="2026-12-25")]))
            self.assertEqual(result["parts"]["D"], 0)
        with self.assertRaises(ValueError):
            evaluate(dict(item, country="CN"))

    def test_import_official_and_tool_csv(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "export.csv"
            f.write_text(
                "Keyword Stats\nKeyword\tAvg. monthly searches\tCompetition\tCompetition (indexed value)\nNoten lesen\t100 - 1K\tHigh\t88\n",
                encoding="utf-16",
            )
            meta = {
                **self.target,
                "provider": "planner",
                "verified": True,
                "checked": "2026-12-28",
                "snapshot": "2026-11",
                "period": "last 12 months",
                "reference": "download-1",
            }
            self.data["metrics"] = import_metrics(f, meta)
            self.assertEqual(self.row()["volume"][0]["match"], "close_variants")
            self.assertFalse(self.row()["difficulty"])
            f.write_text("Keyword,Volume,KD %,Country\nNoten lesen,100,25,AT\n", encoding="utf-8-sig")
            self.data["metrics"] = import_metrics(f, dict(meta, provider="Semrush", match="exact"))
            self.assertFalse(self.row()["volume"])

    def test_cli(self):
        p = subprocess.run(
            [sys.executable, "-B", str(Path(__file__).parents[1] / "scripts/run.py"), "market", "-"],
            input=json.dumps(self.data),
            capture_output=True,
            text=True,
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout), assess(self.data))

    def test_csv_region_overrides_and_conflicting_columns(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "source.csv"
            for field in ["Country/Region", "Location", "Database", "Region", "国家/地区"]:
                f.write_text(f"Keyword,Volume,KD %,{field}\nNoten lesen,100,7,CN\n")
                self.data["metrics"] = import_metrics(f, self.metric)
                self.assertFalse(self.row()["volume"])
            f.write_text("Keyword,Volume,Country,Location\nNoten lesen,100,DE,CN\n")
            with self.assertRaises(ValueError):
                import_metrics(f, self.metric)

    def test_wrong_market_cannot_take_legacy_discovery_path(self):
        r = dict(self.question, summary="student music question", country_basis="currency")
        d = dict(
            roots=[dict(term="Noten")],
            as_of="2026-12-28",
            target_market="DE",
            records=[r],
            tasks=[
                dict(
                    task="lesson",
                    root="Noten",
                    refs=["A"],
                    queries=["Noten lesen"],
                    coverage="absent",
                    need="Read music",
                    proof="checked",
                    next="write",
                )
            ],
        )
        self.assertEqual(discover(d)["tasks"][0]["current_questions"], 0)
        self.assertEqual(
            discover(
                dict(self.data, roots=d["roots"], seed_sources=[r], tasks=d["tasks"], target_market="DE")
            )["tasks"][0]["current_questions"],
            0,
        )

    def test_score_direct_and_mismatched_source(self):
        item = dict(
            query="lesson",
            site="learn.example",
            country="DE",
            target_market="DE",
            device="all",
            language="de",
            task="lesson",
            intent="learning",
            fit="direct",
            as_of="2026-12-28",
        )
        for row in [
            dict(kind="direct"),
            dict(kind="gsc", engine="bing", country_basis="provider_filter"),
            dict(kind="gsc", country_basis="provider_filter", verified=False),
            dict(kind="planner", country_basis="provider_filter", value=200, match="grouped"),
        ]:
            record = dict(
                id="x", country="DE", date="2026-12-25", verified=True, reference="R", impressions=50
            )
            record.update(row)
            self.assertEqual(evaluate(dict(item, evidence=[record]))["parts"]["D"], 0)

    def test_grouped_estimate_not_compared_to_exact(self):
        self.data["metrics"].append(dict(self.metric, language="all", match="grouped", volume=2400))
        self.assertTrue(self.row()["positive_volume"])
        self.assertFalse(self.row()["volume_disagreement"])

    def test_visibility_and_serp_privacy(self):
        self.data["visibility"] = [
            dict(
                **self.target,
                query="Noten lesen",
                site="learn.example",
                impressions=4,
                clicks=0,
                verified=True,
                revoked=True,
                start="2026-11-28",
                end="2026-12-25",
            )
        ]
        sr = dict(
            **self.target,
            query="Noten lesen",
            country_basis="provider_filter",
            verified=True,
            checked="2026-12-15",
            reference="https://vendor.example/results?token=private",
            results=[],
        )
        self.data["serps"] = [sr]
        self.assertFalse(self.row()["serp"])
        self.assertFalse(self.row()["visibility"])
        self.target["api_token"] = "private"
        self.assertNotIn("private", json.dumps(assess(self.data)))

    def test_serp_requires_distinct_organic_pages(self):
        self.data["metrics"] = []
        sr = dict(
            **self.target,
            query="Noten lesen",
            country_basis="provider_filter",
            verified=True,
            checked="2026-12-16",
            reference="export-A",
            results=[],
        )
        self.data["serps"] = [sr]
        for i in range(1, 7):
            sr["results"].append(
                dict(
                    rank=i,
                    type="organic",
                    url="https://examples.test/" + str(i),
                    match="direct",
                    proof="checked same task",
                    verified=True,
                )
            )
        sr["results"].append(dict(sr["results"][0], rank=7, type="ad"))
        sr["results"].append(dict(sr["results"][0], rank=8))
        self.assertEqual(self.row()["serp"][0]["reviewed"], 6)
        self.assertIsNone(self.row()["serp"][0]["direct_share"])
        self.assertFalse(self.row()["difficulty"])

    def test_kd_metadata_cannot_be_overridden_by_column(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "public.csv"
            path.write_text("Keyword,Volume,KD\nNoten lesen,0,8\n")
            self.data["metrics"] = import_metrics(
                path, dict(self.metric, kd_kind="advertising", kd_scale=10)
            )
            self.assertFalse(self.row()["difficulty"])

    def test_model_identity_and_measurement_timing(self):
        self.metric.update(snapshot="2026-12-21", checked="2026-12-01")
        self.assertFalse(self.row()["volume"])
        self.metric.update(checked="2026-12-28", query="AB-32")
        self.data["keywords"][0]["query"] = "ab-32"
        self.assertFalse(self.row()["volume"])

    def test_serp_per_task(self):
        self.data["serps"] = [
            dict(
                **self.target,
                task="other",
                query="Noten lesen",
                country_basis="provider_filter",
                verified=True,
                checked="2026-12-11",
                reference="example",
                results=[],
            )
        ]
        self.assertFalse(self.row()["serp"])

    def test_series_and_missing_months(self):
        month_rows = {f"2026-{i:02}": i for i in range(1, 12)}
        month_rows["2025-12"] = 0
        self.metric.update(volume=None, months=month_rows)
        r = self.row()
        self.assertEqual(r["series"][0]["average"], 5.5)
        self.assertEqual(r["series"][0]["active_months"], 11)
        month_rows.pop("2026-05")
        self.assertFalse(self.row()["series"])
        self.assertFalse(self.row()["volume"])

    def test_reviewed_domain_support_not_filled_by_unread_results(self):
        self.data["serps"] = [
            dict(
                **self.target,
                query="Noten lesen",
                country_basis="provider_filter",
                verified=True,
                checked="2026-12-05",
                reference="export-1",
                results=[
                    dict(
                        type="organic",
                        rank=i,
                        url=f"https://{'one' if i < 6 else str(i)}.example/{i}",
                        verified=i < 6,
                        match="direct",
                        proof="intent checked" if i < 6 else "",
                    )
                    for i in range(1, 9)
                ],
            )
        ]
        self.assertIsNone(self.row()["serp"][0]["direct_share"])

    def test_finite_position_and_suppressed_rows(self):
        item = dict(
            **self.target,
            query="Noten lesen",
            site="learn.example",
            impressions=20,
            clicks=1,
            verified=True,
            start="2026-11-01",
            end="2026-11-28",
            position=15,
        )
        for field in [dict(complete=False), dict(language="fr"), dict(truncated=True)]:
            self.data["visibility"] = [dict(item, **field)]
            self.assertFalse(self.row()["visibility"])
        self.data["visibility"] = [dict(item, position=-1)]
        with self.assertRaises(ValueError):
            self.row()

    def test_csv_scope_and_snapshot_cannot_be_inherited_over_columns(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "export.csv"
            for col, value in [
                ("Market", "CN"),
                ("国家或地区", "CN"),
                ("Snapshot", "2020-11"),
                ("Match Type", "grouped"),
            ]:
                p.write_text(f"Keyword,Volume,{col}\nNoten lesen,100,{value}\n")
                self.data["metrics"] = import_metrics(p, self.metric)
                self.assertFalse(self.row()["positive_volume"])
            p.write_text("Keyword,Volume,Land\nNoten lesen,100,CN\n")
            with self.assertRaises(ValueError):
                import_metrics(p, self.metric)

    def test_provider_must_identify_country(self):
        for basis in ["language", "currency", "domain", "delivery_only"]:
            self.metric.update(country_basis=basis)
            self.data["visibility"] = [
                dict(
                    self.metric,
                    impressions=100,
                    clicks=0,
                    site="learn.example",
                    start="2026-11-28",
                    end="2026-12-25",
                )
            ]
            self.assertFalse(self.row()["visibility"])
            self.assertFalse(self.row()["volume"])
        self.target["language"] = "unreported"
        with self.assertRaises(ValueError):
            self.row()

    def test_provider_engine_and_known_period(self):
        item = dict(
            query="lesson",
            site="learn.example",
            country="DE",
            target_market="DE",
            device="all",
            language="de",
            task="lesson",
            intent="learning",
            fit="direct",
            as_of="2026-12-28",
        )
        for kind in ("bing_site", "bing_market", "planner"):
            row = dict(
                kind=kind,
                verified=True,
                reference="sample",
                country="DE",
                id="r",
                date="2026-12-22",
                country_basis="provider_filter",
                impressions=120,
                value=100,
                match="exact",
                volume_kind="monthly_searches",
                period="unknown" if kind == "planner" else "12m",
            )
            if kind != "bing_site":
                row.update(engine="google")
            self.assertEqual(evaluate(dict(item, evidence=[row]))["parts"]["D"], 0)

    def test_local_competitors_visible_without_demand(self):
        self.data["records"] = []
        alt = dict(
            task="lesson",
            country="DE",
            market_proof="Site lists German curriculum",
            url="https://library.example/scores",
            locator="Lesson",
            proof="No worked solutions",
            access="original",
            verified=True,
            checked="2026-12-22",
            covers=[],
            missing=["practice"],
        )
        self.data["alternatives"] = [
            alt,
            dict(alt, country="AT", url="https://a.example/scores"),
            dict(alt, country="UNKNOWN", url="https://b.example/scores"),
            dict(alt, market_proof="", url="https://c.example/scores"),
        ]
        p = assess(self.data)["markets"][0]["fieldwork"]["topics"][0]["plan"]
        self.assertEqual(p["checked_answers"], 1)
        self.assertEqual(p["gaps"], ["practice"])
        self.assertEqual(p["action"], "seek_evidence")

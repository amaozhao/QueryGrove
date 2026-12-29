"""Check reproducibility of the recorded reviews, without emulating the reviewers."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from tools import evals, parity


class ArchiveTests(TestCase):
    def test_every_record_and_report(self):
        totals, rows = [0]*7, []
        for topic, digest, cases in evals.suite():
            doc = evals.read(evals.ARCHIVE / (topic + ".json"))
            counts = evals.verification(doc, digest, cases)
            totals = [a+b for a,b in zip(totals, counts)]
            rows.extend(evals.detail(topic,i,c,doc["cases"][i]) for i,c in cases.items())
        self.assertEqual(totals[:6], [90, 21, 90, 555, 455, 555])
        self.assertGreaterEqual(totals[6], 10)
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"report.html"
            evals.report(path,rows,totals)
            self.assertEqual(path.read_bytes(),(evals.ARCHIVE.parent/"scenarios.html").read_bytes())

    def test_incomplete_evidence_never_counts(self):
        topic, digest, cases = next(evals.suite())
        doc = evals.read(evals.ARCHIVE / (topic+".json"))
        for mutation in ["drop","repeat","premature","stale","unchanged","different","blank"]:
            broken = deepcopy(doc)
            record = broken["cases"]["1"]
            if mutation == "drop":
                record["blind"]["checks"].pop()
            elif mutation == "repeat":
                record["revision"]["checks"].append("P surplus check")
            elif mutation == "premature":
                record.pop("revision")
            elif mutation == "stale":
                broken["source_sha256"] = ""
            elif mutation == "different":
                record["blind"]["answer"] = "unrelated answer"
            elif mutation == "unchanged":
                record["revision"]["answer"] = record["blind"]["answer"]
            else:
                record["revision"]["expected"] = "P "
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                evals.verification(broken, digest, cases)

    def test_expected_output_required_even_without_assertions(self):
        topic, digest, cases = next(evals.suite())
        self.assertEqual(topic,"ai-seo")
        doc = evals.read(evals.ARCHIVE / (topic+".json"))
        item = doc["cases"]["10"]
        self.assertEqual(item["blind"]["checks"],[])
        self.assertFalse(evals.passed(item["blind"]))
        self.assertTrue(evals.passed(item["revision"]))

    def test_duplicate_ids_and_unsafe_rendering(self):
        with self.assertRaises(ValueError):
            json.loads('{"1":1,"1":2}',object_pairs_hook=evals.unique)
        answer = {"expected":"P clear evaluation", "checks":[], "answer":"<script>bad()</script>"}
        markup = evals.detail("demo","1",dict(prompt="<b>",expected_output="<b>"),{"blind":answer})
        self.assertNotIn("<script>",markup)
        self.assertNotIn("<b>",markup)

    def test_all_installed_destinations(self):
        records = evals.read(parity.ARCHIVE)
        self.assertEqual(len(records),164)  # Public resources only.
        for name,row in records.items():
            with self.subTest(name=name):
                self.assertEqual(parity.digest(parity.ROOT / row["destination"]),row.get("public_sha256", row["installed_sha256"]))
                if row["mode"]=="same":
                    self.assertEqual(row["source_sha256"], row["installed_sha256"])

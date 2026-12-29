from unittest import TestCase
from pathlib import Path
import json
from scripts.planning import plan


class PlanTests(TestCase):
    def setUp(self):
        self.data=json.loads((Path(__file__).resolve().parents[1]/"examples/plan.json").read_text())
        self.rows=self.data["candidates"]

    def test_capacity_and_replay(self):
        self.data["committed"]*=2
        result=plan(self.data)
        self.assertEqual((result["committed"],result["added"],result["remaining"]),(120,240,0))
        self.assertEqual([r["id"] for r in result["selected"]],["guide","booking","import"])
        self.assertEqual(result["deferred"][0]["reason"],"capacity")
        self.assertEqual(plan(self.data),result)
        self.data["committed"]+=result["selected"]
        self.assertEqual(plan(self.data)["selected"],[])

    def test_find_shorter_and_guard_scope(self):
        self.data["minutes"]=160
        self.assertEqual([r["id"] for r in plan(self.data)["selected"]],["import"])
        self.assertEqual(plan(self.data)["remaining"],10)
        self.rows[2]["target"]="https://other.example/wrong"
        self.assertFalse(plan(self.data)["selected"])

    def test_no_approval_no_booking(self):
        self.rows[0]["article_checks"]["status"]="verify"
        self.rows[1]["accepted"]=False
        self.rows[2]["brief"]=None
        self.rows[3]["status"]="skipped"
        self.assertFalse(plan(self.data)["selected"])

    def test_merge_related_edits(self):
        self.data["candidates"]=[self.rows[2],dict(self.rows[2],id="export",target="https://docs.example/help/")]
        result=plan(self.data)
        self.assertEqual(len(result["selected"]),1)
        self.assertEqual(result["added"],60)
        self.assertEqual(set(result["selected"][0]["items"]),{"import","export"})

    def test_invalid_budget_and_duplicate_conflict(self):
        self.data["committed"].append({"id":"existing","minutes":30})
        with self.assertRaises(ValueError): plan(self.data)
        self.data["committed"]=[{"id":"x"}]
        with self.assertRaises(ValueError): plan(self.data)
        self.data["committed"]=[]
        self.data["week"]="2026-11-01"
        with self.assertRaises(ValueError): plan(self.data)

    def test_reserve_never_displaces_priority(self):
        self.data.update(minutes=180,include_reserve=True)
        self.rows[0].update(priority=70,minutes=60)
        self.assertEqual(plan(self.data)["selected"][0]["id"],"booking")

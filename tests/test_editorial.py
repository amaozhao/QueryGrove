"""Stage-specific, offline evidence and batch recovery checks."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import unittest

from scripts.editorial import audit

ROOT = Path(__file__).resolve().parents[1]


class EditorialTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((ROOT / "examples/editorial.json").read_text(encoding="utf-8"))
        self.item = self.data["items"][0]

    def report(self):
        return audit(self.data)["items"][0]

    def stored(self, stage="draft"):
        i = self.item
        i.update(stage=stage, id=13, readback=dict(id=13, revision=i["revision"], state=stage,
                                                   site=self.data["site"], url=i["url"]))
        for rule, layer, evidence in [
            ("S11","saved",{"body":"对照稿件首尾与两节正文","fields":"保存的 slug 和摘要与工作稿一致"}),
            ("S12","preview" if stage=="draft" else "public",{"head":"单一标题和描述","render":"首尾段与标题层级一致"}),
            ("S13","saved",{"state":"重读状态对应所请求阶段"})]:
            i["checks"][rule] = dict(status="pass",layer=layer,evidence=evidence)
        if stage=="published":
            for rule, evidence in [
                ("S14",{"http":"匿名请求返回 200","robots":"页面和响应头均允许索引"}),
                ("S15",{"canonical":"head 自引用且 HTTP 无冲突"}),
                ("S16",{"discovery":"书目目录已链接，站点地图已核对"})]:
                i["checks"][rule]=dict(status="pass",layer="public",evidence=evidence)
            i.update(public=dict(url=i["url"],http=200,visible=True,indexable=True,anonymous=True,
                                 soft_404=False,canonical=i["url"],schema=False))
            i["checks"]["S17"]=dict(status="na",reason="已核查渲染输出，未使用结构化数据",layer="public")

    def test_local_stage_and_no_site(self):
        r = self.report()
        self.assertTrue(r["complete"])
        self.assertEqual(len(r["rules"]),17)
        self.assertEqual(r["rules"]["S11"],"unknown")
        self.assertEqual(r["rules"]["S14"],"pending")
        self.data.pop("site")
        self.item.pop("url")
        self.item.update(hrefs=[],links=[])
        self.item["checks"]["S07"]["evidence"]["context"]="未上线站点，完整稿件中尚无内链"
        self.assertTrue(self.report()["complete"])

    def test_required_evidence_and_conditional_na(self):
        original = deepcopy(self.item)
        for rule, bad in [("S01",{"status":"pass"}),("S02",{"status":"na","reason":"无法访问"}),
                          ("S03",{"status":"pass","evidence":{"topic":"OK","wording":"通过"}}),
                          ("S10",{"status":"pass","evidence":{"social":"标题一致"}}),
                          ("S08",{"status":"na"}),("S11",{"status":"fix"})]:
            with self.subTest(rule=rule):
                self.data["items"]=[deepcopy(original)]
                self.data["items"][0]["checks"][rule]=bad
                self.assertFalse(self.report()["complete"])
        self.data["items"]=[deepcopy(original)]
        self.data["items"][0]["images"]["required"]=True
        self.assertFalse(self.report()["complete"])

    def test_draft_requires_real_readback_and_defers_public(self):
        self.stored()
        self.assertTrue(self.report()["complete"])
        self.item["checks"]["S12"]={"status":"pending","reason":"草稿预览不渲染最终 head","layer":"preview","evidence":{"render":"预览正文与稿件一致"}}
        self.assertTrue(self.report()["complete"])
        self.item["checks"]["S12"].pop("evidence")
        self.assertFalse(self.report()["complete"])
        self.item["readback"]["id"]=14
        self.assertEqual(self.report()["rules"]["S11"],"fix")
        self.item["readback"]["state"]="published"
        self.assertEqual(self.report()["rules"]["S13"],"fix")

    def test_published_needs_anonymous_public_evidence(self):
        self.stored("published")
        self.assertTrue(self.report()["complete"])
        original=deepcopy(self.item)
        for changes in [dict(http=404), dict(indexable=False), dict(anonymous=False), dict(soft_404=True), dict(schema=True),
                        dict(url="https://example.org/library/?preview=true"),dict(canonical="https://wrong.example/")]:
            with self.subTest(changes=changes):
                item=deepcopy(original)
                item["public"].update(changes)
                self.data["items"]=[item]
                self.assertFalse(self.report()["complete"])
        self.data["items"]=[original]
        original["checks"]["S14"]["layer"]="preview"
        self.assertFalse(self.report()["complete"])

    def test_links_count_occurrences_fragments_and_restrictions(self):
        original=deepcopy(self.item)
        for change in [dict(fragment_found=False),dict(matches=False),dict(http=403),
                       dict(soft_404=True),dict(final="https://example.org/library/catalog/"),
                       dict(final="https://foreign.example/#editions"),
                       dict(final="https://example.org/wp-admin/#editions")]:
            item=deepcopy(original)
            item["links"][0].update(change)
            self.data["items"]=[item]
            self.assertFalse(self.report()["complete"])
        self.data["items"]=[original]
        original["hrefs"]*=2
        self.assertFalse(self.report()["complete"])

    def test_duplicate_ids_urls_and_intent_including_previous_records(self):
        self.stored()
        extra=deepcopy(self.item)
        extra["key"]="other"
        self.data["items"].append(extra)
        result=audit(self.data)
        self.assertFalse(result["complete"])
        self.assertTrue(all({"id","url","intent"} <= set(r["conflicts"]) for r in result["items"]))
        self.data["items"].pop()
        self.data["previous"]=[dict(key="old",url=self.item["url"].rstrip("/")+"?utm_source=duplicate")]
        self.assertIn("url",self.report()["conflicts"])

    def test_resume_uncertain_before_reuse(self):
        self.stored()
        self.data["previous"]=[dict(key=self.item["key"], id=13,write="uncertain")]
        self.assertEqual(self.report()["resume"],"reconcile")
        self.assertFalse(self.report()["complete"])
        self.data["previous"][0]["write"]="verified"
        self.assertTrue(self.report()["complete"])
        self.item["readback"]["revision"]="old-revision"
        self.assertFalse(self.report()["complete"])
        self.assertEqual(self.report()["resume"],"recheck_existing")
        self.data["previous"][0]["id"]=12
        self.assertIn("id",self.report()["conflicts"])

    def test_cli_rejects_secrets_and_foreign_site(self):
        self.item["url"]="https://other.example/library/editions/?token=private"
        proc=subprocess.run([sys.executable,"-B",str(ROOT/"scripts/editorial.py"),"-"],
                            input=json.dumps(self.data),capture_output=True,text=True)
        self.assertNotIn("private",proc.stdout+proc.stderr)
        self.assertEqual(proc.returncode,1)
        self.assertFalse(json.loads(proc.stdout)["complete"])

    def test_preserves_subdirectory_and_requires_matching_revisions(self):
        self.stored("published")
        self.item["links"][0]["final"]="https://example.org/catalog/#editions"
        self.assertEqual(self.report()["rules"]["S07"], "fix")
        self.data["previous"]=[dict(key=self.item["key"],revision="v1",id=13)]
        self.assertIn("revision",self.report()["conflicts"])
        for check in self.item["checks"].values():
            check["revision"]=self.item["revision"]
        self.assertNotIn("revision",self.report()["conflicts"])

    def test_indexable_and_canonical_do_not_imply_anonymous_access(self):
        self.stored("published")
        del self.item["public"]["anonymous"]
        self.assertEqual(self.report()["rules"]["S14"], "unknown")

    def test_source_link_requires_evidence_even_when_internal_links_pass(self):
        external = "https://publisher.example/reference"
        self.item["hrefs"].append(external)
        self.item["links"].append(dict(self.item["links"][0], href=external, final=external))
        self.assertEqual(self.report()["rules"]["S08"],"fix")
        self.item["checks"]["S08"] = dict(status="pass", evidence={"sources":"出版社书目确认版次"})
        self.assertTrue(self.report()["complete"])

"""Offline routing and package parity. No plugin network tools are invoked."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless

from modules.marketing.locate import LIBRARY, TOPICS, locate

# Each scenario exercises routing to a different original evaluation and its
# reference material. These are contract tests, not simulated LLM evaluations.
CASES = {
    "seo-audit": (3, "migrated", "redirect", "technical-seo.md"),
    "ai-seo": (2, "robots.txt", "training", "agent-readiness.md"),
    "programmatic-seo": (4, "500", "indexation", "playbooks.md"),
    "schema": (4, "physical products", "Product", "schema-examples.md"),
    "link-building": (2, "guest post", "link spam", "risk-policy.md"),
    "site-architecture": (5, "visual sitemap", "Mermaid", "mermaid-templates.md"),
    "content-strategy": (4, "50 blog post", "resources", "content-distribution.md"),
    "competitors": (2, "Salesforce", "pricing", "templates.md"),
    "cro": (6, "signup", "registration", "form.md"),
    "analytics": (3, "duplicate events", "deduplication", "ga4-implementation.md"),
}


def case_test(name, scenario, prompt, check, required):
    def run(self):
        skill = locate(name, bundled=True)["skills"][0]
        self.assertEqual((skill["name"],skill["status"]), (name,"bundled"))
        self.assertIn(required, [Path(ref).name for ref in skill["references"]])
        task = Path(skill["entry"]).parent / "evals/evals.json"
        scenarios = json.loads(task.read_text(encoding="utf-8"))
        self.assertEqual(scenarios["skill_name"],name)
        a = next(x for x in scenarios["evals"] if x["id"] == scenario)
        self.assertIn(prompt, a["prompt"])
        self.assertIn(check, a["expected_output"])
        self.assertTrue(a["assertions"])
    return run


class MarketingRoutes(TestCase):
    for name, args in CASES.items():
        locals()["test_" + name.replace("-","_")] = case_test(name,*args)


class MarketingPackage(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.cache = self.home / "plugins/cache/marketingskills/marketing-skills"

    def build_plugin(self, version, directory=None):
        root = (directory or self.cache) / version
        meta = root / ".codex-plugin"
        meta.mkdir(parents=True)
        (meta/"plugin.json").write_text(json.dumps({"name":"marketing-skills","version":version,"skills":"./skills/"}))
        target = root/"skills/schema"
        target.mkdir(parents=True)
        (target/"SKILL.md").write_text("---\nname: schema\ndescription: test\n---\n# Test")
        return root

    def toggle(self,active):
        (self.home/"config.toml").write_text(
            '[plugins."marketing-skills@marketingskills"]\nenabled = '+str(active).lower()+'\n')

    def test_full_inventory(self):
        self.assertEqual(set(TOPICS),set(CASES))
        self.assertFalse(list(LIBRARY.rglob("SKILL.md")))
        manifest = json.loads((LIBRARY/"manifest.json").read_text())
        self.assertEqual(len(manifest["files"]),81)
        cases = 0
        for original, checksum in manifest["files"].items():
            asset=LIBRARY/original.replace("/SKILL.md","/guide.md")
            content=asset.read_bytes()
            if original in manifest["link_updates"]:
                link=manifest["link_updates"][original]
                self.assertEqual(content.count(link["installed"].encode()),1)
                content=content.replace(link["installed"].encode(),link["source"].encode())
            self.assertEqual(hashlib.sha256(content).hexdigest(), checksum, original)
            if asset.name=="evals.json":
                cases+=len(json.loads(asset.read_text())["evals"])
            if asset.suffix==".md":
                for rel in re.findall(r'\]\(((?:[.][.]/|references/|scripts/|assets/)[^ #)]+)',asset.read_text()):
                    self.assertTrue((asset.parent/rel).is_file(),rel)
        self.assertEqual(cases,90)
        self.assertIn("Corey Haines",(LIBRARY/"LICENSE").read_text())

    def test_disabled_missing_and_temporary_plugin(self):
        self.assertEqual(locate("cro",home=self.home)["skills"][0]["status"],"bundled")
        self.toggle(False)
        self.build_plugin("3.0.0")
        self.assertEqual(locate("schema",home=self.home)["source"],"not_enabled")
        self.toggle(True)
        stale=self.build_plugin("9.0.0",self.cache.parent/"plugin-install-temp/marketing-skills")
        self.assertEqual(locate("schema",home=self.home)["version"],"3.0.0")
        self.assertEqual(locate("schema",root=stale,home=self.home)["source"],"invalid_root")

    def test_version_upgrade_and_host_selection(self):
        self.toggle(True)
        old=self.build_plugin("3.9.0")
        new=self.build_plugin("3.10.0")
        self.assertEqual(locate("schema",home=self.home)["source"],"multiple_versions")
        self.assertEqual(locate("schema",root=new/"skills",home=self.home)["skills"][0]["version"],"3.10.0")
        old.rename(self.home/"previous")
        self.assertEqual(locate("schema",home=self.home)["version"],"3.10.0")
        self.assertEqual(locate("cro",home=self.home)["skills"][0]["status"],"bundled")
        entry = new / "skills/schema/SKILL.md"
        entry.write_text(entry.read_text()+"\n[doc](references/missing.md)")
        self.assertEqual(locate("schema",home=self.home)["skills"][0]["reason"],"incomplete_entry")
        outside = self.home/"external"
        outside.mkdir()
        (outside/"missing.md").write_text("not part of this release")
        (entry.parent/"references").symlink_to(outside, target_is_directory=True)
        self.assertEqual(locate("schema",home=self.home)["skills"][0]["status"],"bundled")

    def test_disabled_plugin_topic_uses_bundled_guide(self):
        self.toggle(True)
        root = self.build_plugin("3.0.0")
        config = self.home / "config.toml"
        with config.open("a") as file:
            file.write('\n[[skills.config]]\nname = "marketing-skills:schema"\nenabled = false\n')
        for target in [None, root]:
            row = locate("schema", root=target, home=self.home)["skills"][0]
            self.assertEqual(row["status"], "bundled")
            self.assertEqual(row["reason"], "disabled_topic")
            self.assertEqual(Path(row["entry"]), LIBRARY / "skills/schema/guide.md")
        config.write_text(config.read_text().replace("marketing-skills:schema", "marketing-skills:cro"))
        self.assertEqual(locate("schema",home=self.home)["skills"][0]["status"],"plugin")

    def test_disabled_entry_by_path(self):
        self.toggle(True)
        root = self.build_plugin("3.0.0")
        entry = root / "skills/schema/SKILL.md"
        with (self.home/"config.toml").open("a") as file:
            file.write(f'\n[[skills.config]]\nenabled = false\npath = "{entry}"\n')
        self.assertEqual(locate("schema",home=self.home)["skills"][0]["status"],"bundled")

    def test_arbitrary_path_is_rejected(self):
        with self.assertRaises(ValueError):
            locate("../other")
        wrong=self.build_plugin("4.0.0")
        (wrong/".codex-plugin/plugin.json").write_text('{}')
        self.assertEqual(locate("schema",root=wrong,home=self.home)["source"],"invalid_root")
        result=subprocess.run([sys.executable,"-B",str(LIBRARY.parent/"locate.py"),"schema","--bundled"],
                              cwd=self.home,capture_output=True,check=True)
        self.assertEqual(json.loads(result.stdout)["skills"][0]["status"],"bundled")

    @skipUnless(shutil.which("node"),"Node needed to exercise the upstream offline helpers")
    def test_robots_and_copy_helpers_offline(self):
        robots=self.home/"robots.txt"
        robots.write_text("User-agent: GPTBot\nDisallow: /\nUser-agent: OAI-SearchBot\nAllow: /\n")
        command=LIBRARY/"skills/ai-seo/scripts/check-ai-crawlers.mjs"
        data=subprocess.run(["node",str(command),"--robots-file",str(robots),"--json"],
                            capture_output=True,check=True)
        report=json.loads(data.stdout)
        self.assertIsNone(report["probeUrl"])
        rules={r["token"]:r["robots"]["status"] for r in report["results"]}
        self.assertEqual(rules["OAI-SearchBot"],"allowed")
        self.assertEqual(rules["GPTBot"],"disallowed")
        before,after=self.home/"old.txt",self.home/"new.txt"
        before.write_text("Read a worked example\nLearn more")
        after.write_text("Read the example")
        counter=LIBRARY/"skills/cro/scripts/screen-counts.mjs"
        result=subprocess.run(["node",str(counter),str(before),str(after)],text=True,
                              capture_output=True,check=True)
        self.assertIn("1 weak button label",result.stdout)
        self.assertIn("PASS",result.stdout)


class ProjectContext(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.project = Path(folder.name).resolve()
        self.command = [sys.executable, "-B", str(LIBRARY.parent / "locate.py"), "analytics",
                        "--bundled", "--project", str(self.project)]

    def context(self, *args):
        run = subprocess.run([*self.command, *args], capture_output=True, text=True, check=True)
        self.assertNotIn("confidential", run.stdout)
        return json.loads(run.stdout)["context"]

    def test_absent_context_never_blocks_work(self):
        result = self.context()
        self.assertEqual(result["found"], [])
        self.assertIn(".agents/product-marketing.md", result["missing"])

    def test_specific_project_first_and_no_cross_site_listing(self):
        for name in ("docs/seo/a.example/seo-context.md", "docs/seo/b.example/seo-context.md",
                     ".claude/product-marketing-context.md", ".agents/product-marketing.md"):
            file = self.project / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("confidential")
        result = self.context("--site", "A.example")
        self.assertEqual(result["found"], ["docs/seo/a.example/seo-context.md",
                                         ".agents/product-marketing.md",
                                         ".claude/product-marketing-context.md"])
        self.assertNotIn("b.example", str(result))

    def test_external_symlink_reported_without_reading(self):
        with TemporaryDirectory() as external:
            (Path(external) / "product-marketing.md").write_text("confidential")
            (self.project / ".agents").symlink_to(external)
            result = self.context()
            self.assertIn(".agents/product-marketing.md", result["unverified"])
            self.assertNotIn(external, str(result))

    def test_no_path_injection(self):
        for site in ("../other", "faß.example", "a"*64+".example", "a.example:443", "a..com", "https://a.example/", "."):
            p = subprocess.run([*self.command, "--site", site],capture_output=True)
            self.assertNotEqual(p.returncode,0)
            self.assertFalse(p.stdout)

    def test_decision_guidance_visible_with_both_sources(self):
        result = json.loads(subprocess.check_output(self.command, text=True))
        item = result["skills"][0]
        self.assertEqual(item["name"],"analytics")
        self.assertTrue(item["delivery"].strip())
        self.assertIn("product-marketing.md",result["context"]["summary"])
        self.assertEqual(result["context"]["status"],"not_found")
        local = self.project/".agents/product-marketing.md"
        local.parent.mkdir()
        local.write_text("confidential")
        self.assertEqual(self.context()["status"],"needs_review")
        self.assertNotIn("confidential",self.context()["summary"])

    def test_deliverables_are_scoped_to_the_selected_topic(self):
        index = locate(bundled=True)
        self.assertEqual(len({entry["delivery"] for entry in index["skills"]}),len(TOPICS))
        for entry in index["skills"]:
            self.assertEqual(locate(entry["name"],bundled=True)["skills"][0]["delivery"],
                             entry["delivery"])


class DeliveryReview(TestCase):
    def warnings(self, topic, content):
        from modules.marketing.locate import review_text
        return review_text(topic, content)

    def test_event_table_corruption(self):
        table = """| internal event | GA4 event | trigger |
|---|---|---|
|exercise_completed|exercise_viewed|saved|
|exercise_started|open|
|exercise_started|exercise_started|user input|"""
        notes = self.warnings("analytics",table)
        self.assertTrue(any("GA4" in note for note in notes))
        self.assertTrue(any("4" in note for note in notes))
        self.assertTrue(any("5" in note for note in notes))

    def test_ordinary_tables_and_fenced_code(self):
        text = """| left | right |
|:---|---:|
| a | b |
```
|a|b|c|d|
```"""
        self.assertEqual(self.warnings("analytics", text), [])

    def test_bot_evidence_review_works_in_two_languages(self):
        for text in ["Check PerplexityBot access and CDN logs.", "检查爬虫访问和 CDN 拒绝记录。"]:
            self.assertTrue(any("robots.txt" in x for x in self.warnings("ai-seo", text)))
            self.assertEqual(self.warnings("ai-seo", text+" Verify robots.txt."), [])

    def test_review_input_does_not_echo_private_material(self):
        p=subprocess.run([sys.executable,"-B",str(LIBRARY.parent/"locate.py"),"analytics","--review","-"],
                         input='{"private-id": "confidential"}',capture_output=True,text=True)
        self.assertEqual(p.returncode,0)
        self.assertNotIn("confidential",p.stdout+p.stderr)
        self.assertEqual(json.loads(p.stdout),{"private-id":[]})

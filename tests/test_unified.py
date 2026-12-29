import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

ROOT=Path(__file__).resolve().parents[1]


class UnifiedTests(TestCase):
    def cli(self,*args, success=True):
        with TemporaryDirectory() as tmp:
            r=subprocess.run([sys.executable,"-B",str(ROOT/"scripts/run.py"),*args],cwd=tmp,
                             text=True,capture_output=True,timeout=20)
        self.assertEqual(r.returncode==0,success,r.stderr)
        return r.stdout

    def test_one_entry_and_all_module_paths(self):
        targets=json.loads(self.cli("list"))
        for group in targets.values():
            self.assertTrue(all(row["present"] for row in group.values()))
        for name,record in targets["guides"].items():
            self.assertEqual(self.cli("guide",name).strip(),Path(record["path"]).read_text().strip())
        self.assertFalse(list((ROOT/"modules").rglob("SKILL.md")))
        self.assertFalse(list((ROOT/"modules").rglob("gsc.py")))

    def test_no_network_or_automatic_writes(self):
        for argv in [("crawl","https://example.org/"),("gsc","sites"),("gsc","login","account"),
                     ("gsc","inspect","sc-domain:example.org"),("watch","--baseline","watch.json"),
                     ("publish",),("wordpress","apply","--execute"),("../scripts/login",)]:
            with self.subTest(argv=argv): self.cli(*argv,success=False)

    def test_local_delivery(self):
        for tool,name in [("discover","start"),("score","decisions"),("signals","signals"),
                          ("editorial","editorial"),("planning","plan"),("impact","impact")]:
            with self.subTest(tool=tool):
                self.assertTrue(json.loads(self.cli(tool,str(ROOT/"examples"/(name+".json")))))

    def test_preserved_page_and_blog_resources(self):
        blog = ROOT/"modules/blog"
        self.assertEqual(len(list((blog/"assets").glob("*"))),3)
        self.assertEqual(len(list((blog/"references").glob("*"))),4)
        self.assertTrue((ROOT/"modules/page/references/native-cms.md").is_file())
        rules=(blog/"references/seo-checklist.md").read_text()
        self.assertEqual(set(re.findall(r"^\| (S\d+) ",rules,re.M)), {f"S{i:02d}" for i in range(1,18)})
        policy=(blog/"assets/seo-policy-template.yaml").read_text()
        self.assertEqual(ROOT/re.search(r'checklist: "([^"]+)"',policy)[1],blog/"references/seo-checklist.md")

    def test_workflow_and_supplementary_routes(self):
        workflow = self.cli("guide","operations")
        for name in ("competitor-profiling","free-tools","directory-submissions",
                     "marketing-loops","conversion-tracking","attribution"):
            with self.subTest(topic=name):
                item = json.loads(self.cli("marketing",name,"--bundled"))["skills"][0]
                self.assertIn(name,workflow)
                self.assertEqual(item["name"],name)
                self.assertEqual(item["status"],"bundled")
                self.assertEqual(Path(item["entry"]),ROOT/"references/operations.md")
                self.assertGreater(len(item["delivery"]),100)
                self.assertNotIn("evals",item["entry"])

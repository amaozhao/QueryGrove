"""Exercise the installed layout without the development documents or network."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class SkillTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.work = Path(d.name)
        self.skill = self.work / "querygrove"
        for name in ("agents","examples","references","scripts","modules"):
            shutil.copytree(ROOT/name, self.skill/name)
        shutil.copyfile(ROOT/"SKILL.md", self.skill/"SKILL.md")

    def run_script(self, name, *args, data=""):
        completed = subprocess.run([sys.executable, "-B", str(self.skill / "scripts" / (name+".py")), *args],
                                   cwd=self.work, input=data, text=True, capture_output=True)
        self.assertEqual(completed.returncode,0,completed.stderr)
        return json.loads(completed.stdout)

    def test_references_and_examples(self):
        for doc in self.skill.rglob("*.md"):
            markdown = re.sub(r"`[^`\n]*`", "", doc.read_text())
            for ref in re.findall(r"\]\(([^)]+)\)",markdown):
                # Plugin guides contain sample website root-relative hrefs.
                if ref.startswith("/") and (self.skill/"modules/marketing/library") in doc.parents:
                    self.assertIn(ref, {"/features/analytics","/alternatives/notion",
                                        "/alternatives/airtable","/alternatives/monday"})
                    continue
                if not ref.startswith(("https://","http://","#")):
                    self.assertTrue((doc.parent/ref.split("#")[0]).is_file(),(doc,ref))
        results = self.run_script("score", "querygrove/examples/decisions.json")
        self.assertEqual([row["decision"] for row in results],["article","section","hold","verify"])

    def test_query_to_opportunity_to_review(self):
        q = "custom hard case supplier"
        raw = f"Query,Clicks,Impressions,Position\n{q},0,2,14.5\n"
        (self.work/"query.csv").write_text(raw)
        (self.work/"page.csv").write_text("Page,Clicks,Impressions,Position\nhttps://pack.example/cases/,1,80,10\n")
        report = self.run_script("gsc","query.csv","page.csv","--property","https://pack.example/",
                                 "--start","2026-11-08","--end","2026-12-05","--country","GB","--device","desktop")
        self.assertEqual(report["pair"],[])
        row = report["query"][0]
        label = self.run_script("intent","--json",data=json.dumps([row["query"]]))[0]
        self.assertEqual(label["intent"],"procurement")
        (self.work/"current.json").write_text(json.dumps(report))
        (self.work/"labels.json").write_text(json.dumps({q:label}))
        opportunity = self.run_script("opportunities","current.json","--labels","labels.json","--confirmed")
        self.assertTrue(opportunity["queries"][0]["low_volume"])
        item = dict(query=q,site="pack.example",country=row["country"],device=row["device"],language="en",
                    as_of=report["end"], intent=label["intent"],fit="family",
                    evidence=[dict(kind="gsc",id=row["evidence"][0]["ref"],start=report["start"],
                                   date=report["end"],complete=True,impressions=row["impressions"],position=row["position"])])
        result = self.run_script("score","-",data=json.dumps(item))
        self.assertEqual((result["confidence"], result["decision"], result["priority"]), ("low","verify",None))
        self.assertEqual(result["observed"],[])
        self.assertEqual((self.work/"query.csv").read_text(),raw)

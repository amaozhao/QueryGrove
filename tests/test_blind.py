"""Check isolation, whole-run sealing and changed-answer detection on synthetic submissions."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from tools import blind


class BlindTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.work = self.root / "round"
        self.source = self.root / "source"
        self.library = self.source / "modules/marketing/library"
        self.library.mkdir(parents=True)
        (self.library/"manifest.json").write_text('{"version":"example","files":{"private":"hidden"}}')
        (self.source/"SKILL.md").write_text("test skill")
        tasks = self.library / "skills/example/evals"
        tasks.mkdir(parents=True)
        self.cases = {str(i):dict(id=i, prompt=f"Question {i}") for i in range(90)}
        (tasks/"evals.json").write_text('{"expected_output":"hidden"}')
        for key, value in [("suite",lambda:iter([("example","hash",self.cases)])), ("LIBRARY",self.library)]:
            override = patch.object(blind.evals,key,value)
            override.start()
            self.addCleanup(override.stop)
        blind.prepare(self.work,self.source)
        self.out = self.work / "out/example.json"
        self.responses = {i:"Response "+i for i in self.cases}

    def test_no_scores_or_prior_artifacts(self):
        self.assertEqual(len(blind.evals.read(self.work/"prompts/example.json")),90)
        self.assertFalse((self.work/"keys").exists())
        self.assertFalse(list(self.work.rglob("evals.json")))
        for f in self.work.rglob("*"):
            if f.is_file():
                self.assertNotIn("hidden", f.read_text())

    def test_partial_submission_never_releases_keys(self):
        self.responses.pop("0")
        blind.write_once(self.out,self.responses)
        with self.assertRaises(ValueError):
            blind.seal(self.work)
        self.assertFalse((self.work/"keys").exists())

    def test_evidence_is_bound_to_full_submission(self):
        blind.write_once(self.out,self.responses)
        blind.seal(self.work)
        self.assertTrue((self.work/"keys/example.json").is_file())
        self.out.chmod(0o600)
        self.responses["1"]="edited later"
        self.out.write_text(json.dumps(self.responses))
        with self.assertRaises(ValueError):
            blind.check(self.work)

    def test_runtime_drift_is_rejected(self):
        blind.write_once(self.out,self.responses)
        (self.work/"skill/SKILL.md").write_text("changed")
        with self.assertRaises(ValueError):
            blind.seal(self.work)

    def test_no_overwriting_prior_run(self):
        with self.assertRaises(FileExistsError):
            blind.prepare(self.work,self.source)

    def test_archive_detects_edits_and_includes_failures(self):
        blind.write_once(self.out,self.responses)
        blind.seal(self.work)
        data = {i:{"marks":"P","note":"case reviewed"} for i in self.cases}
        data["1"]["marks"]="F"
        blind.write_once(self.work/"grade/example.json",data)
        target = self.root / "archive"
        blind.archive(self.work,target)
        self.assertEqual(blind.check(target), [89,90,0,0])
        data["1"]["marks"]="P"
        (target/"grade/example.json").write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            blind.check(target)

    def test_fresh_round_requires_changed_skill_and_answers(self):
        blind.write_once(self.out,self.responses)
        blind.seal(self.work)
        for i in (1,2):
            folder = self.root / str(i)
            if i == 2:
                (self.source/"SKILL.md").write_text("revised workflow")
            blind.prepare(folder,self.source)
            blind.write_once(folder/"out/example.json",self.responses)
            with self.assertRaises(ValueError):
                blind.seal(folder,self.work)
            self.assertFalse((folder/"keys").exists())

    def test_project_source_does_not_copy_acceptance_records(self):
        records = self.source / "docs/acceptance"
        records.mkdir(parents=True)
        (records/"scenarios.html").write_text("answers")
        work = self.root/"fresh"
        blind.prepare(work,self.source)
        self.assertFalse((work/"skill/docs").exists())
        self.assertFalse(list(work.rglob("scenarios.html")))

    def test_symbolic_links_are_not_dereferenced(self):
        (self.source/"references").mkdir()
        (self.source/"references/history.md").symlink_to(self.source/"SKILL.md")
        with self.assertRaises(ValueError):
            blind.prepare(self.root/"fresh",self.source)

    def test_draft_and_submission_kept_separate(self):
        (self.work/"draft").mkdir()
        blind.write_once(self.work/"draft/example.json", self.responses)
        self.responses["1"]="extra evidence"
        blind.write_once(self.out,self.responses)
        blind.seal(self.work)
        grades={i:{"marks":"P","note":"case reviewed"} for i in self.cases}
        blind.write_once(self.work/"grade/example.json", grades)
        folder=self.root/"reviewed"
        blind.archive(self.work,folder)
        self.assertNotEqual((folder/"draft/example.json").read_bytes(),(folder/"out/example.json").read_bytes())
        (folder/"draft/example.json").write_text("{}")
        with self.assertRaises(ValueError):
            blind.check(folder)

"""Prepare answer-only sessions, seal the whole run, then release questions for review."""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import shutil

if __package__:
    from . import evals
else:
    import evals


def write_once(file, data):
    with file.open("x", encoding="utf-8") as out:
        json.dump(data, out, indent=2, ensure_ascii=False)
        out.write("\n")


def version(work):
    digest = sha256()
    for f in sorted((work / "skill").rglob("*")):
        if f.is_symlink() or "evals" in f.parts:
            raise ValueError("Unexpected file in isolated skill")
        if f.is_file():
            digest.update(f.relative_to(work).as_posix().encode())
            digest.update(f.read_bytes())
    return digest.hexdigest()


def prepare(work, source):
    work.mkdir(exist_ok=False)
    for folder in ("project","out","prompts"):
        (work / folder).mkdir()
    # A repository also contains prior acceptance records. Only copy runtime resources.
    allowed = {"SKILL.md","LICENSE","agents","examples","scripts","references","modules"}

    def exclude(folder, names):
        omitted = set(names) - allowed if Path(folder) == source else set()
        omitted.update({"evals", "__pycache__", ".DS_Store"})
        if any((Path(folder)/name).is_symlink() for name in set(names)-omitted):
            raise ValueError("Refuse symlinked resources in an isolated session")
        return omitted

    shutil.copytree(source, work/"skill", ignore=exclude)
    manifest = work / "skill/modules/marketing/library/manifest.json"
    manifest.write_text(json.dumps({"version":evals.read(manifest)["version"]}), encoding="utf-8")
    for topic, _, cases in evals.suite():
        write_once(work/"prompts"/(topic+".json"),
                   [dict(id=row["id"],prompt=row["prompt"]) for row in cases.values()])
    (work/"version").write_text(version(work))
    print("Ready", version(work))


def submitted(work):
    current = version(work)
    if current != (work/"version").read_text():
        raise ValueError("Runtime changed while answering")
    receipt = {"runtime":current, "topics":{}}
    if (work/"draft").is_dir():
        receipt["drafts"] = {}
    total = 0
    for topic, digest, cases in evals.suite():
        name = topic+".json"
        if evals.read(work/"prompts"/name) != [dict(id=row["id"],prompt=row["prompt"]) for row in cases.values()]:
            raise ValueError("Unexpected prompt data")
        if "drafts" in receipt:
            draft = work/"draft"/name
            data = evals.read(draft)
            if not isinstance(data,dict) or data.keys()!=cases.keys() or any(
                    not isinstance(text,str) or not text.strip() for text in data.values()):
                raise ValueError("Incomplete initial drafts for "+topic)
            receipt["drafts"][topic] = sha256(draft.read_bytes()).hexdigest()
        f = work/"out"/name
        answers = evals.read(f)
        if not isinstance(answers,dict) or answers.keys()!=cases.keys() or any(
                not isinstance(text,str) or not text.strip() for text in answers.values()):
            raise ValueError("Missing or unexpected responses for "+topic)
        receipt["topics"][topic] = {"original":digest,"answers":sha256(f.read_bytes()).hexdigest()}
        total += len(answers)
    if total != 90:
        raise ValueError("Incomplete run")
    return receipt


def seal(work, previous=None):
    receipt = submitted(work)
    if previous:
        previous_receipt = evals.read(previous/"receipt.json")
        if previous_receipt["runtime"] == receipt["runtime"]:
            raise ValueError("No runtime change since the failed round")
        for topic in receipt["topics"]:
            name = topic+".json"
            old = evals.read(previous/"out"/name)
            new = evals.read(work/"out"/name)
            repeated = [i for i,text in new.items() if text.strip() == old[i].strip()]
            if repeated:
                raise ValueError(f"Review exact repetitions in {topic}: {repeated}")
        receipt["previous_runtime"] = previous_receipt["runtime"]
    receipt["sealed_utc"] = datetime.now(timezone.utc).isoformat()
    write_once(work/"receipt.json",receipt)
    for folder in ("keys","grade"):
        (work/folder).mkdir()
    for topic in receipt["topics"]:
        f = work/"out"/(topic+".json")
        f.chmod(0o400)
        shutil.copyfile(evals.LIBRARY/"skills"/topic/"evals/evals.json",work/"keys"/f.name)
    print("Responses sealed", receipt["sealed_utc"])


def check(work):
    receipt = evals.read(work/"receipt.json")
    if (work/"skill").exists():
        current = submitted(work)
        if any(receipt[key]!=value for key,value in current.items()):
            raise ValueError("Submission changed after review began")
    elif not (work/"reviews.json").exists():
        raise ValueError("No sealed archive or runtime")
    totals = [0,0,0,0]
    for topic, digest, cases in evals.suite():
        name = topic+".json"
        if receipt["topics"][topic] != {"original":digest, "answers":sha256((work/"out"/name).read_bytes()).hexdigest()}:
            raise ValueError("Submission changed after review began")
        if "drafts" in receipt and receipt["drafts"][topic] != sha256((work/"draft"/name).read_bytes()).hexdigest():
            raise ValueError("Draft changed after sealing")
        if (work/"reviews.json").exists() and evals.read(work/"reviews.json")[topic] != sha256((work/"grade"/name).read_bytes()).hexdigest():
            raise ValueError("Assessment changed after archiving")
        answers = evals.read(work/"out"/name)
        grades = evals.read(work/"grade"/name)
        if grades.keys()!=cases.keys():
            raise ValueError("Missing or unexpected grades for "+topic)
        failed = []
        checked = good = 0
        for i, case in cases.items():
            row = grades[i]
            marks, note = row["marks"], row["note"]
            if (len(marks)!=1+len(case.get("assertions",[])) or set(marks)-set("PF")
                    or not isinstance(note,str) or not note.strip()):
                raise ValueError(f"Invalid review {topic} {i}")
            if "F" in marks:
                failed.append(i)
            checked += len(marks)-1
            good += marks[1:].count("P")
        counts = [len(answers)-len(failed), len(answers), good, checked]
        totals = [n+m for n,m in zip(totals,counts)]
        print(topic,*counts,"failed",",".join(failed) or "—")
    print("Total",*totals)
    return totals


def archive(work, destination):
    check(work)
    destination.mkdir(parents=True,exist_ok=False)
    hashes = {}
    folders = ["out","grade"]
    if "drafts" in evals.read(work/"receipt.json"):
        folders.append("draft")
    for folder in folders:
        (destination/folder).mkdir()
    for topic, _, _ in evals.suite():
        for folder in folders:
            f = work/folder/(topic+".json")
            shutil.copyfile(f, destination/folder/f.name)
        hashes[topic] = sha256((work/"grade"/(topic+".json")).read_bytes()).hexdigest()
    shutil.copyfile(work/"receipt.json",destination/"receipt.json")
    write_once(destination/"reviews.json",hashes)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("prepare","seal","check"))
    cli.add_argument("work", type=Path)
    cli.add_argument("--skill", type=Path, default=Path.home()/".codex/skills/querygrove")
    cli.add_argument("--archive", type=Path, help="Save a new round with checksums")
    cli.add_argument("--previous", type=Path, help="Compare the new submission with a previous round when sealing")
    opts = cli.parse_args()
    if opts.action == "prepare":
        prepare(opts.work,opts.skill)
    elif opts.action == "seal":
        seal(opts.work, opts.previous)
    elif opts.archive:
        archive(opts.work,opts.archive)
    elif check(opts.work)!=[90,90,555,555]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

"""Check original skill resources against the reviewed local migration inventory."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "docs/acceptance/parity.json"
SOURCES = {
    "add-blog": "blog", "optimize-site-page": "page",
    "wp-content-api": "wordpress", "self-driving-seo": "audit",
}
ADAPTED = {
    "blog": {"assets/seo-policy-template.yaml"},
    "page": set(),
    "wordpress": {"SKILL.md"},
    "audit": {"SKILL.md", "local/audit/guide.md", "local/audit/references/data-recipes.md",
              "local/audit/references/full-report.md", "local/test_package.py",
              "local/test_search_report.py"},
}


def digest(file):
    if file.is_symlink() or not file.is_file():
        raise ValueError("Missing or linked resource: " + file.name)
    return hashlib.sha256(file.read_bytes()).hexdigest()


def files(directory):
    if not directory.is_dir():
        raise ValueError("Missing source: " + directory.name)
    for file in sorted(directory.rglob("*")):
        if file.name == ".DS_Store" or "__pycache__" in file.parts:
            continue
        if file.is_symlink():
            raise ValueError("Review link in " + directory.name)
        if file.is_file():
            yield file.relative_to(directory).as_posix()


def inventory(codex, agents, plugin):
    rows = {}
    archived = json.loads(ARCHIVE.read_text())

    def compare(key, source, dest, mode):
        before, after = digest(source), digest(ROOT / dest)
        previous = archived.get(key, {})
        if "public_sha256" in previous:
            if before != previous["source_sha256"] or after != previous["public_sha256"]:
                raise ValueError("Review public adaptation: " + key)
            rows[key] = previous
            return
        if mode == "same" and before != after:
            raise ValueError("Unexpected content change: " + key)
        rows[key] = dict(destination=dest, mode=mode, source_sha256=before, installed_sha256=after)

    for skill, module in SOURCES.items():
        base = (agents if module == "audit" else codex) / skill
        for name in files(base):
            dest = "modules/" + module + "/" + name.replace("SKILL.md", "guide.md")
            if module == "wordpress" and name.startswith("references/") and not (ROOT/dest).exists():
                raise ValueError("Use a public-only source tree for the comparison")
            mode = "same"
            if name == "agents/openai.yaml":
                mode, dest = "shared_entry", "agents/openai.yaml"
            elif module == "audit" and name in {"local/search_report.py", "scripts/gsc.py"}:
                mode, dest = "unified_gsc", "scripts/gsc.py"
            elif name in ADAPTED[module]:
                mode = "adapted"
            compare(skill + "/" + name, base / name, dest, mode)

    library = "modules/marketing/library/"
    manifest = json.loads((ROOT / library / "manifest.json").read_text())
    for name, expected in manifest["files"].items():
        if digest(plugin / name) != expected:
            raise ValueError("Source differs from pinned plugin: " + name)
        dest = library + name.replace("/SKILL.md", "/guide.md")
        mode = "link" if name in manifest["link_updates"] else "same"
        compare("marketing/" + name, plugin / name, dest, mode)
    for topic in (ROOT / library / "skills").iterdir():
        for name in files(plugin / "skills" / topic.name):
            if "skills/" + topic.name + "/" + name not in manifest["files"]:
                raise ValueError("Missing plugin resource: " + name)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex", type=Path, default=Path.home()/".codex/skills")
    parser.add_argument("--agents", type=Path, default=Path.home()/".agents/skills")
    parser.add_argument("--plugin", type=Path, default=Path.home()/".codex/plugins/cache/marketingskills/marketing-skills/2.14.65")
    parser.add_argument("--backup", type=Path, help="Read migrated originals from a verified codex/ and agents/ backup")
    parser.add_argument("--snapshot", type=Path, help="Write a new inventory for review without overwriting an existing one")
    args = parser.parse_args()
    if args.backup:
        args.codex, args.agents = args.backup/"codex", args.backup/"agents"
    rows = inventory(args.codex, args.agents, args.plugin)
    if args.snapshot:
        with args.snapshot.open("x",encoding="utf-8") as fp:
            json.dump(rows,fp,indent=2,sort_keys=True)
            fp.write("\n")
    else:
        saved = json.loads(ARCHIVE.read_text())
        changes = [k for k in rows.keys() | saved.keys() if rows.get(k) != saved.get(k)]
        if changes:
            raise SystemExit("Recheck migration: " + ", ".join(sorted(changes)))
    for name in [*SOURCES, "marketing"]:
        print(name, dict(Counter(r["mode"] for k,r in rows.items() if k.startswith(name+"/"))))
    print(len(rows), "source files")


if __name__ == "__main__":
    main()

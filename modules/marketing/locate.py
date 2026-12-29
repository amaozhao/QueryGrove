"""Resolve marketing guides without importing, installing or running plugin code."""
import argparse
import json
import os
from pathlib import Path
import re
import sys

TOPICS = ("seo-audit", "ai-seo", "programmatic-seo", "schema", "link-building",
          "site-architecture", "content-strategy", "competitors", "cro", "analytics")
SUPPORT = ("competitor-profiling", "free-tools", "directory-submissions",
           "marketing-loops", "conversion-tracking", "attribution")
OPERATIONS = Path(__file__).resolve().parents[2] / "references/operations.md"
LIBRARY = Path(__file__).resolve().parent / "library"
PLUGIN = "marketing-skills@marketingskills"
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")


def settings(home):
    """Read plugin state and individual Codex skill exclusions in one pass."""
    try:
        cfg = (home / "config.toml").read_text(encoding="utf-8")
        if sys.version_info >= (3, 11):
            import tomllib
            parsed = tomllib.loads(cfg)
            active = parsed.get("plugins", {}).get(PLUGIN, {}).get("enabled") is True
            selectors = parsed.get("skills", {}).get("config", [])
        else:
            # Python 3.9/3.10 can read the canonical sections emitted by Codex.
            active, section, selectors = False, "", []
            for line in cfg.splitlines():
                value = line.partition("#")[0].strip()
                if value.startswith("["):
                    section = value
                    if section == "[[skills.config]]":
                        selectors.append({})
                    continue
                if section in (f'[plugins."{PLUGIN}"]', f"[plugins.'{PLUGIN}']"):
                    if re.fullmatch(r"enabled\s*=\s*true", value):
                        active = True
                elif section == "[[skills.config]]":
                    key, _, raw = value.partition("=")
                    key, raw = key.strip(), raw.strip()
                    if key in ("name", "path", "enabled"):
                        selectors[-1][key] = raw[1:-1] if raw.startswith("'") else json.loads(raw)
        disabled = {rule[k] for rule in selectors if rule.get("enabled") is False
                    for k in ("name", "path") if isinstance(rule.get(k), str)}
        return active, disabled
    except (OSError, ValueError, AttributeError, TypeError):
        return False, set()


def manifest_version(root):
    try:
        if any(part.startswith("plugin-install-") for part in root.resolve().parts):
            return None
        path = root / ".codex-plugin/plugin.json"
        if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
            return None
        doc = json.loads(path.read_text(encoding="utf-8"))
        if (doc.get("name") == "marketing-skills" and VERSION.fullmatch(str(doc.get("version")))
                and doc.get("skills", "./skills/") in ("./skills/", "./skills", "skills", "skills/")):
            return doc["version"]
    except (OSError, ValueError, AttributeError):
        return None
    return None


def plugin_root(home, root, active):
    if root is not None:
        path = root.expanduser().resolve()
        path = path.parent if path.name == "skills" else path
        version = manifest_version(path)
        return (path, version, "explicit") if version else (None, None, "invalid_root")
    if not active:
        return None, None, "not_enabled"
    cache = home / "plugins/cache/marketingskills/marketing-skills"
    versions = [p for p in cache.glob("*") if VERSION.fullmatch(p.name) and not p.is_symlink()
                and p.is_dir() and manifest_version(p) == p.name]
    if len(versions) == 1:
        return versions[0], versions[0].name, "enabled"
    # More than one cached release does not tell us which is active.
    return None, None, "multiple_versions" if versions else "not_installed"


def entry_metadata(directory, filename, name):
    """An entry and all of its local references must belong to this release."""
    path = directory / filename
    try:
        root = directory.parent.parent.resolve()
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            return None
        text = path.read_text(encoding="utf-8")
        front = text.split("---", 2)
        if (len(front) != 3 or front[0].strip() or not front[2].strip() or
                not re.search(rf"^name:\s*{re.escape(name)}\s*$", front[1], re.M)):
            return None
        refs = re.findall(r'\]\(((?:references/|scripts/|assets/|\.\./)[^ )#]+)', text)
        files = [path] + [directory / rel for rel in refs]
        metadata = {"entry": str(path)}
        for group in ("references", "scripts", "assets"):
            folder = directory / group
            if folder.is_symlink():
                return None
            resources = sorted(f for f in folder.rglob("*") if f.is_file())
            files.extend(resources)
            metadata[group] = [str(p) for p in resources]
        if any(not f.is_file() or f.is_symlink() or not f.resolve().is_relative_to(root) for f in files):
            return None
        return metadata
    except (OSError, ValueError):
        return None


def delivery_notes(support=False):
    """Use the same topic-specific workflow for both installed and bundled guides."""
    path = OPERATIONS if support else Path(__file__).with_name("guide.md")
    guide = path.read_text(encoding="utf-8")
    sections = re.split(r"^### ([a-z-]+) *$", guide, flags=re.M)
    notes = {name: text.strip() for name, text in zip(sections[1::2], sections[2::2])}
    if set(notes) != set(SUPPORT if support else TOPICS) or any(not note for note in notes.values()):
        raise ValueError("Incomplete QueryGrove delivery guide")
    return notes


def locate(topic=None, root=None, *, bundled=False, home=None):
    if topic and topic not in TOPICS + SUPPORT:
        raise ValueError("Unknown marketing topic")
    home = Path(home or os.getenv("CODEX_HOME") or Path.home()/".codex").expanduser()
    active, disabled = (False, set()) if bundled else settings(home)
    installed, version, reason = ((None, None, "requested_library") if bundled
                                  else plugin_root(home, root, active))
    library_version = json.loads((LIBRARY / "manifest.json").read_text(encoding="utf-8"))["version"]
    notes = delivery_notes(topic in SUPPORT)
    rows = []
    for name in (topic,) if topic else TOPICS:
        entry = installed / "skills" / name / "SKILL.md" if installed else None
        blocked = f"marketing-skills:{name}" in disabled or str(entry) in disabled
        meta = entry_metadata(entry.parent, entry.name, name) if entry and not blocked else None
        if meta:
            rows.append(dict(name=name, status="plugin", version=version, **meta))
        elif name in SUPPORT:
            rows.append(dict(name=name, status="bundled", version="querygrove",
                             entry=str(OPERATIONS), references=[], scripts=[], assets=[]))
        else:
            meta = entry_metadata(LIBRARY / "skills" / name, "guide.md", name)
            cause = "disabled_topic" if blocked else "incomplete_entry" if installed else reason
            rows.append(dict(name=name, status="bundled" if meta else "missing",
                             version=library_version, reason=cause,
                             **(meta or {"entry": None})))
    for row in rows:
        row["delivery"] = notes[row["name"]]
    return {"source": reason, "version": version, "library_version": library_version,
            "skills": rows, "support_topics": list(SUPPORT)}


def project_context(project, site=None):
    """Check only the allowed project paths. Do not print project contents."""
    base = project.expanduser().resolve(strict=True)
    if not base.is_dir():
        raise ValueError("Expected an existing project directory")
    paths = []
    if site is not None:
        # Accept the verified ASCII form. Legacy IDNA conversion can select another site's folder.
        if not site.isascii():
            raise ValueError("Use the site's verified ASCII hostname")
        hostname = site.lower()
        if len(hostname) > 253 or any(len(part) > 63 or not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", part)
                                     for part in hostname.split(".")):
            raise ValueError("Expected a hostname without a path or port")
        paths.extend("docs/seo/" + hostname + "/" + name
                     for name in ("seo-context.md", "product-marketing.md"))
    paths.append("seo-context.md")
    paths.extend(folder + "/" + name for folder in (".agents", ".claude")
                 for name in ("product-marketing.md", "product-marketing-context.md"))
    result = {"found": [], "missing": [], "unverified": []}
    for name in paths:
        current = base
        try:
            for part in Path(name).parts:
                current = current / part
                if current.is_symlink():
                    raise ValueError("Unverified project link")
            current.stat()
            state = "found" if current.is_file() else "unverified"
        except FileNotFoundError:
            state = "missing"
        except (OSError, ValueError):
            state = "unverified"
        result[state].append(name)
    if result["found"]:
        result["status"] = "needs_review"
        result["summary"] = "Review project files before using: " + ", ".join(result["found"])
    elif result["unverified"]:
        result["status"] = "unverified"
        result["summary"] = "Project context check incomplete: " + ", ".join(result["unverified"])
    else:
        result["status"] = "not_found"
        result["summary"] = "No product-marketing.md or SEO brief found in the checked project paths."
    return result


def review_text(topic, text):
    """Surface risks in local drafts. These hints cannot validate facts or intent."""
    notes = []
    header = []
    events = {}
    fenced = False
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if line.startswith(("```", "~~~")):
            fenced = not fenced
        if fenced or not line.startswith("|"):
            header = []
            continue
        cells = [c.strip(" *`").lower() for c in re.split(r"(?<!\\)\|", line.strip("|"))]
        if not header:
            header = cells
            events = {}
            continue
        if all(re.fullmatch(r":?-+:?", c) for c in cells):
            continue
        if len(header) != len(cells):
            notes.append(f"Line {n}: {len(cells)} table cells for {len(header)} headings. Check row boundaries.")
        if topic not in ("analytics", "conversion-tracking") or not cells:
            continue
        event = cells[0]
        if not re.fullmatch(r"[a-z][a-z0-9]*_[a-z0-9_]+", event):
            continue
        if event in events:
            notes.append(f"Line {n}: possible duplicate event definition from line {events[event]}.")
        events[event] = n
        for title, value in zip(header, cells):
            if ("ga4" in title and re.search(r"_(started|completed|succeeded|upgraded|saved)$", event)
                    and re.search(r"(_viewed|_impression|^page_view|^view_)", value)):
                notes.append(f"Line {n}: GA4 view mapped to a state change. Verify event and trigger.")
    if fenced:
        notes.append("Unclosed code fence.")
    if topic in ("ai-seo", "seo-audit", "programmatic-seo"):
        if re.search(r"crawl(?:er|ability| access)|searchbot|perplexitybot|googlebot|bot access|爬虫|抓取权限",text,re.I) and "robots.txt" not in text.lower():
            notes.append("Check applicable robots.txt groups, edge controls and actual fetch evidence separately.")
    if topic == "seo-audit" and re.search(r"\bTTFB\b|加载慢|缓存|waterfall", text, re.I):
        if not re.search(r"cache-control|etag|cache headers|缓存.*头",text,re.I):
            notes.append("Confirm caching response headers and CDN behavior against cold and repeat loads.")
    if topic == "schema" and re.search(r"debug|not detected|missing markup|排障|未检测",text,re.I):
        if not re.search(r"warning|警告",text,re.I):
            notes.append("Separate eligibility errors from advisory warnings and non-guaranteed display.")
    return notes


def review_file(topic, path):
    raw = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8-sig")
    documents = json.loads(raw) if raw.lstrip().startswith("{") else {"document":raw}
    if not isinstance(documents,dict) or not documents or any(
            not isinstance(v,str) or not v.strip() for v in documents.values()):
        raise ValueError("Expected text or an ID to text mapping")
    return {key:review_text(topic, text) for key,text in documents.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("topic", nargs="?", choices=TOPICS + SUPPORT)
    origin = parser.add_mutually_exclusive_group()
    origin.add_argument("--root", type=Path, help="Exact host-selected plugin or skills directory")
    origin.add_argument("--bundled", action="store_true", help="Use the portable library only")
    parser.add_argument("--project", type=Path, help="Check context paths in this project")
    parser.add_argument("--site", help="Check only this hostname under docs/seo")
    parser.add_argument("--review", help="Offline review of Markdown or a JSON mapping of IDs to text")
    args = parser.parse_args()
    if args.review is not None:
        if not args.topic:
            parser.error("Specify the topic to review")
        try:
            print(json.dumps(review_file(args.topic, args.review),ensure_ascii=False,indent=2))
        except (ValueError, OSError):
            parser.error("Provide UTF-8 Markdown or a JSON mapping of document IDs to text")
        return 0
    if args.site is not None and not args.project:
        parser.error("--site requires --project")
    index = locate(args.topic, args.root, bundled=args.bundled)
    if args.project:
        try:
            index["context"] = project_context(args.project, args.site)
        except (ValueError, OSError, RuntimeError):
            parser.error("Verify the project directory and hostname")
    print(json.dumps(index, ensure_ascii=False, indent=2))
    return int(any(row["status"] == "missing" for row in index["skills"]))


if __name__ == "__main__":
    raise SystemExit(main())

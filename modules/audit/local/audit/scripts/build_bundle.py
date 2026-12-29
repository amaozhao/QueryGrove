#!/usr/bin/env python3
"""Validate reviewed audit findings and build a private six-file bundle offline."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import build_doc
import build_workbook as workbook
from fix_prompt import sheet_index
from report_data import artifact, collect_jobs, job_pages, load_report, page_policy, sections

TEMPLATE = Path(__file__).resolve().parents[1] / "assets/report.html"
MARKER = "REPORT_DATA_JSON"


def render(report):
    template = TEMPLATE.read_text(encoding="utf-8")
    if template.count(MARKER) != 1:
        raise ValueError("Expected one report data marker")
    if template.count("<script>") != 1:
        raise ValueError("Expected one trusted application script")
    script = template.split("<script>", 1)[1].split("</script>", 1)[0]
    template = template.replace("<head>", "<head>" + page_policy(script), 1)
    data = json.dumps(report, ensure_ascii=False, allow_nan=False)
    escaped = data.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    return template.replace(MARKER, escaped)


def prepare(report, doc, summary, pages):
    host = summary["host"].lower()
    meta = report["meta"]
    site = meta.get("url") or meta.get("site") or ""
    if urlsplit(site if "://" in site else "//" + site).netloc.lower() != host:
        raise ValueError("Report and crawl hosts differ. Set meta.url to the audited origin.")
    if not pages or any(urlsplit(p["url"]).netloc.lower() != host for p in pages):
        raise ValueError("Empty crawl or mixed crawl hosts")
    if len(pages) != summary.get("checked", len(pages)):
        raise ValueError("Crawl summary does not match page count")
    partial = bool(summary.get("partial", True) or summary.get("mode") == "sample"
                   or summary.get("limit_reached") or summary.get("stop_reason")
                   or summary.get("sitemap_problems") or not summary.get("html_200")
                   or any(p.get("error") or p.get("skipped") or p.get("html_unavailable") for p in pages))
    meta.update(partial=partial, html_checked=summary.get("html_200"))
    heroes = sections(report, "hero")
    if len(heroes) != 1:
        raise ValueError("Use one hero with the scope and main finding")
    hero = heroes[0]
    if partial:
        if hero.get("scores") or hero.get("cap") or sections(report, "scorecard"):
            raise ValueError("Remove site scores and caps for partial or sample coverage")
        hero.setdefault("coverage", []).insert(0, {"state": "partial", "text": "抽样或覆盖不完整，结论限于已核验页面"})
        hero["short"] = True
    for score in hero.get("scores", []):
        if type(score.get("value")) not in (int, float) or not 0 <= score["value"] <= 100:
            raise ValueError("Omit unmeasured scores. Scores must be between 0 and 100.")
    jobs = collect_jobs(report)
    keys = {job["job"] for job in jobs}
    if set(doc.get("jobs", {})) - keys:
        raise ValueError("Doc refers to unknown jobs")
    evidence_by_url = {}
    for job in jobs:
        if not isinstance(job.get("steps"), list) or not all(isinstance(step, str) and step.strip() for step in job["steps"]):
            raise ValueError(f"{job['job']}: supply a list of steps")
        if not all(job.get(k) for k in ("title", "owner", "why", "fix", "verify", "steps")):
            raise ValueError(f"{job['job']}: incomplete job. Include owner, cause, fix, steps and verification.")
        if not job_pages(job) or not any(e.get("text") or e.get("code") for e in job.get("evidence", [])):
            raise ValueError(f"{job['job']}: include an example URL and quoted evidence")
        for url in job_pages(job):
            target = urlsplit(url)
            if target.scheme not in ("https", "http") or target.netloc.lower() != host or target.username is not None:
                raise ValueError("Job targets must be URLs on the audited host. Quote external destinations as text.")
            evidence_by_url.setdefault(workbook.norm_url(url), {})[job["job"]] = job["title"]
    confirmed = set()
    for section in sections(report, "checks"):
        for group in section.get("groups", []):
            for check in group.get("items", []):
                if check.get("state") not in ("pass", "fail", "partial", "blocked", "not_checked", "n/a", "needs_person"):
                    raise ValueError("Unknown check state")
                key = check.get("job")
                if check.get("state") == "fail":
                    if key not in keys:
                        raise ValueError("Link every confirmed failure to a known job")
                    confirmed.add(key)
                elif key:
                    raise ValueError("Only failed checks can create jobs")
    if confirmed != keys:
        raise ValueError("Link every job to a confirmed failed check")
    # Persist the same stable IDs for slides, workbook rows and both prompts.
    numbered = {job["job"]: job for job in jobs}
    n = 0
    for section in sections(report, "issues"):
        for item in section["items"]:
            if item.get("severity") != "tip":
                n += 1
                item.update(numbered[item.get("job", f"J{n:02d}")])
    explorers = sections(report, "explorer")
    if not explorers:
        report["sections"].append({"type": "explorer", "title": "抓取明细与已确认问题"})
        explorers = sections(report, "explorer")
    if len(explorers) != 1:
        raise ValueError("Use one page explorer per crawl")
    explorer = explorers[0]
    existing = {}
    for row in explorer.get("pages", []):
        key = workbook.norm_url(row["url"])
        if key in existing:
            raise ValueError("Duplicate explorer URL")
        if any(isinstance(i, dict) and i.get("job") and i["job"] not in keys for i in row.get("issues", [])):
            raise ValueError("Explorer refers to an unknown job")
        existing[key] = row
    rows = []
    for page in pages:
        key = workbook.norm_url(page["url"])
        row = existing.pop(key, {})
        issues = row.get("issues") or []
        existing_jobs = {item.get("job") for item in issues if isinstance(item, dict)}
        for job, title in evidence_by_url.get(key, {}).items():
            if job not in existing_jobs:
                issues.append({"job": job, "text": title, "bad": True})
        row["issues"] = issues
        state, reason = workbook.page_checks(page, partial, host)["Indexable"]
        indexable = True if state == "pass" else (False if page.get("noindex") and state == "info" else None)
        row.update(url=page["url"], status=workbook.first_status(page), indexable=indexable, why=reason,
                   title=page.get("title") if state != "na" else None,
                   words=page.get("words") if state != "na" else None, inlinks=page.get("inlinks"))
        rows.append(row)
    if existing:
        raise ValueError("Explorer contains URLs outside this crawl")
    explorer["pages"] = rows
    report.pop("workbook", None)
    for section in sections(report, "files"):
        section.pop("items", None)
    return keys


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    for flag in ("report", "doc", "crawl", "search", "out"):
        ap.add_argument("--" + flag, type=Path, required=flag != "search")
    a = ap.parse_args(argv)
    if a.out.exists() or a.out.is_symlink():
        raise ValueError("Select a new output directory to preserve the previous audit")
    summary = json.loads((a.crawl / "summary.json").read_text(encoding="utf-8"))
    pages = workbook.load_jsonl(a.crawl / "pages.jsonl")
    report = load_report(a.report)
    doc = json.loads(a.doc.read_text(encoding="utf-8"))
    jobs = prepare(report, doc, summary, pages)
    if a.search:
        search, _ = workbook.search_rows(json.loads(a.search.read_text(encoding="utf-8")), summary["host"])
        explorer = sections(report, "explorer")[0]
        explorer["clicks"] = bool(search)
        for row in explorer["pages"]:
            row["clicks"] = search.get(workbook.norm_url(row["url"]), {}).get("clicks")
    domain = summary["host"].replace(":", "-")
    name = "seo-audit-" + domain
    html = artifact(name + ".html")
    sheet, detail, prompt = name + ".xlsx", name + "-doc.html", "fix-prompt-" + domain + ".txt"
    report["files"] = [{"kind": kind, "href": f} for kind, f in
                       (("sheet", sheet), ("doc", detail), ("prompt", prompt))]
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=a.out.parent) as folder:
        tmp = Path(folder)
        data = tmp / (name + ".json")
        data.write_text(json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8")
        (tmp / html).write_text(render(report), encoding="utf-8")
        workbook.main(["--crawl", str(a.crawl), "--report", str(data), "--out", str(tmp / sheet),
                       "--report-href", html] + (["--search", str(a.search)] if a.search else []))
        if not (tmp / sheet).is_file():
            raise ValueError("Use the audit Python environment with openpyxl or deliver standalone CSVs")
        index = sheet_index(str(tmp / sheet))
        if set(index) != jobs or any(not all(x.get(k) for k in ("jobs_row", "url_rows", "checks")) for x in index.values()):
            raise ValueError("Inconsistent spreadsheet job references")
        args = argparse.Namespace(report=str(data), sheet=str(tmp / sheet), doc=str(a.doc), report_href=html)
        gathered = build_doc.gather(args)
        (tmp / prompt).write_text(gathered[-1], encoding="utf-8")
        (tmp / detail).write_text(build_doc.to_html(args, gathered), encoding="utf-8")
        (tmp / (name + "-doc.md")).write_text(build_doc.to_md(args, gathered), encoding="utf-8")
        tmp.rename(a.out)
    print(f"Saved {len(jobs)} reviewed jobs in {a.out / html}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SystemExit(f"Audit bundle not created: {exc}") from exc

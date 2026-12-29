#!/usr/bin/env python3
"""Build the audit spreadsheet (.xlsx) from the crawl and the report JSON.

Usage:
  python3 build_workbook.py --crawl crawl/ --report seo-audit-example.com.json \
      --out seo-audit-example.com.xlsx [--report-href seo-audit-example.com.html] [--search search.json]

Tabs (header in row 1, data from row 2, filters on, first row and column frozen):
  Start here     what the audit found, the scores, and a link to every tab and to the HTML report
  Jobs           every finding as a developer job (J01, J02...) in fix order, with steps and "done when"
  Job URLs       every affected URL for every job, one row each
  All URLs       every crawled URL with everything the crawler recorded
  Page checks    URL x check matrix, green pass / red fail / grey not applicable
  Checks         every check run, with its result and what was seen
  Search data    clicks, impressions, CTR and position per page (only when search data was given)
  Not checked    what the audit couldn't see and what would unlock it
  How we checked data sources, dates and limits

Needs openpyxl (`pip3 install openpyxl`). Without it, writes the same tabs as CSV files.
Missing data stays blank, never 0. URL strings are written exactly as crawled.
"""
import argparse, csv, json, os, re
from pathlib import Path
from urllib.parse import urlsplit as urlparse
from report_data import artifact, collect_jobs, job_pages, load_report, sections
from crawl import normalized_path

DARK, WHITE = "1F2430", "FFFFFF"
GOOD, BAD, WARN, NA = "D9F2E3", "FBDADA", "FCEBC7", "EEEEEE"
SEV_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "tip": 4}
SEV_LABEL = {"critical": "Critical", "high": "High", "medium": "Medium", "low": "Low", "tip": "Tip"}
STATE_LABEL = {"pass": "Pass", "ok": "Pass", "fail": "Fail", "bad": "Fail", "partial": "Partial", "warn": "Partial",
               "na": "Not checked", "not_checked": "Not checked", "blocked": "Blocked", "n/a": "N/A", "needs_person": "Needs review"}


def load_jsonl(p):
    out = []
    with open(p) as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def plain(t):
    """Strip the report's light markup (**bold**, `code`) for spreadsheet cells."""
    if t is None:
        return ""
    if isinstance(t, (list, tuple)):
        return "\n".join(plain(x) for x in t)
    t = str(t)
    t = re.sub(r"\*\*(.+?)\*\*", r"\1", t)
    t = re.sub(r"`(.+?)`", r"\1", t)
    return t


def norm_url(u):
    """Preserve path case, parameters, meaningful escapes and trailing slashes."""
    if not u:
        return u
    p = urlparse(u)
    return f"{p.scheme}://{p.netloc.lower()}{normalized_path(p.path or '/')}" + (f"?{p.query}" if p.query else "")


def first_status(p):
    return p.get("initial_status", (p.get("redirects") or [p.get("status")])[0])


def search_rows(raw, host):
    """Keep the exact host. Never overwrite collisions or copy clicks across redirects."""
    scoped = isinstance(raw, dict)
    target = urlparse("//" + host).hostname
    if scoped and raw.get("host") and raw["host"].lower() != target:
        raise ValueError("Search snapshot host differs from crawl")
    rows = raw["current"]["pages"] if scoped else raw
    result = {}
    for row in rows:
        url = row.get("url") or row["page"]
        parsed = urlparse(url)
        if parsed.hostname != target or parsed.scheme not in ("http", "https") or parsed.username is not None:
            continue
        key = norm_url(url)
        if key in result:
            raise ValueError("Ambiguous search rows for one normalized URL. Check date, dimensions and duplicates.")
        result[key] = {**row, "url": url}
    return result, len(rows) - len(result)


def page_checks(p, partial, host):
    """Per-URL checks straight from crawl data. Returns {check: (state, note)}; state in pass/fail/na/info."""
    html = p.get("html_checked", "html" in (p.get("content_type") or "").lower() and "words" in p)
    ok200 = first_status(p) == 200 and not p.get("error") and not p.get("skipped")
    c = {}
    blocked = p.get("skipped") or p.get("error") or first_status(p) in (None, 401, 403, 429, 503) or p.get("redirects") or first_status(p) in (301, 302, 303, 307, 308)
    c["Returns 200"] = ("info" if blocked else ("pass" if ok200 else "fail"),
                        str(p.get("skipped") or p.get("error") or first_status(p) or "Not checked"))
    if not (ok200 and html):
        for k in ["Indexable", "Canonical to itself", "In sitemap", "Title", "Description", "Has an H1",
                  "Enough text", "Linked from the site", "Structured data", "Share image", "Fast HTML"]:
            c[k] = ("na", "")
        return c
    canon = p.get("canonical")
    final = p.get("url")
    self_canon = (not canon) or norm_url(canon) == norm_url(final)
    ambiguous = bool(p.get("canonical_invalid_count") or (p.get("canonical_count") or 0) > 1)
    indexable = not p.get("noindex") and self_canon and not p.get("robots_blocked_googlebot")
    c["Indexable"] = ("pass" if indexable else "info",
                      "noindex" if p.get("noindex") else ("canonical elsewhere" if not self_canon else ("blocked for Googlebot" if p.get("robots_blocked_googlebot") else "")))
    c["Canonical to itself"] = ("pass" if canon and self_canon else "info",
                                "" if self_canon and canon else (canon or "No canonical • review"))
    if ambiguous:
        c["Canonical to itself"] = ("info", "Invalid or multiple canonical links")
        if indexable:
            c["Indexable"] = ("info", "Canonical needs review")
    c["In sitemap"] = ("pass" if p.get("in_sitemap") else "info", "Check sitemap coverage" if not p.get("in_sitemap") else "")
    t = p.get("title") or ""
    c["Title"] = ("pass" if t and (p.get("title_count") or 1) == 1 else "fail", f"{len(t)} characters" if t else "missing")
    d = p.get("description") or ""
    c["Description"] = ("pass" if d.strip() else "fail", f"{len(d)} characters" if d.strip() else "empty or missing")
    h1c = p.get("h1_count") or 0
    c["Has an H1"] = ("pass" if h1c >= 1 else "info", f"{h1c} raw H1s • check render")
    w = p.get("words") or 0
    c["Enough text"] = ("info", f"{w:,} tokens • review by template")
    inl = p.get("inlinks")
    home = norm_url(final) == norm_url(f"https://{host}/") or norm_url(final) == norm_url(f"http://{host}/")
    c["Linked from the site"] = ("pass" if (inl or 0) > 0 or home else "info", "Sample only" if partial else f"{inl or 0} links in")
    # optional extras: shown, never counted as fails (missing markup alone isn't a defect)
    c["Structured data"] = ("info", ", ".join(p.get("jsonld_types") or []) or "None")
    c["Share image"] = ("info", "Yes" if p.get("og_image") else "None")
    ms = p.get("ms")
    c["Fast HTML"] = ("info", f"{ms} ms • single fetch" if ms is not None else "Not checked")
    return c


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--crawl", required=True, help="folder with pages.jsonl and summary.json from crawl.py")
    ap.add_argument("--report", help="the report JSON (same data as the HTML report)")
    ap.add_argument("--search", help="optional JSON list of {url, clicks, impressions, ctr, position} per page")
    ap.add_argument("--report-href", help="link to the HTML report, for the 'Report slide' links (local file name)")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)

    pages = load_jsonl(os.path.join(a.crawl, "pages.jsonl"))
    summary = json.loads((Path(a.crawl) / "summary.json").read_text())
    report = load_report(a.report) if a.report else {}
    host = summary.get("host") or urlparse(summary.get("start", "")).netloc
    meta = report.get("meta", {})
    site = meta.get("site") or host
    jobs = collect_jobs(report)
    href = artifact(a.report_href, ".html") if a.report_href else ""

    # explorer gives per-URL issue text and clicks; search file gives full search data
    explorer = {}
    for s in sections(report, "explorer"):
        for p in s.get("pages", []):
            key = norm_url(p["url"])
            if key in explorer:
                raise ValueError("Duplicate explorer URL")
            explorer[key] = {**p, "issues": [x if isinstance(x, dict) else {"text": x} for x in p.get("issues") or []]}
    search, excluded = {}, 0
    if a.search:
        search, excluded = search_rows(json.loads(Path(a.search).read_text()), host)
    for k, p in explorer.items():
        if not a.search and p.get("clicks") is not None and k not in search:
            search[k] = {"url": p["url"], "clicks": p.get("clicks")}

    partial = bool(summary.get("partial") or summary.get("limit_reached"))

    # ---------- rows for every tab ----------
    tabs = {}

    # Jobs
    job_rows = []
    job_urls = []
    requested = {norm_url(p["url"]): p for p in pages}
    for j in jobs:
        urls = job_pages(j)
        for k, p in explorer.items():
            for iss in p.get("issues") or []:
                if not isinstance(iss, dict):
                    continue
                if iss.get("job") == j["job"] and p["url"] not in urls:
                    urls.append(p["url"])
        reach = j.get("reach") or {}
        steps = j.get("steps") or []
        job_rows.append({
            "Job": j["job"],
            "Priority": SEV_LABEL.get(j.get("severity"), j.get("severity", "")),
            "What's wrong": plain(j.get("title")),
            "Who": j.get("owner", ""),
            "Time": j.get("effort", ""),
            "Pages affected": reach.get("n") if reach.get("n") is not None else (len(urls) or None),
            "Why it matters": plain(j.get("why")),
            "What to do": plain(j.get("fix")),
            "Steps": "\n".join(f"{i + 1}. {plain(s)}" for i, s in enumerate(steps)),
            "Done when": plain(j.get("verify")),
            "Example": urls[0] if urls else "",
            "Area": j.get("area", ""),
            "_report": f"{href}#iss-{j.get('id')}" if href else "",
        })
        for u in urls:
            p = requested.get(norm_url(u))
            ex = explorer.get(norm_url(u), {})
            sr = search.get(norm_url(u), {})
            job_urls.append({"Job": j["job"], "URL": u, "Status": first_status(p) if p else None,
                             "What we saw on this page": "; ".join(plain(i.get("text")) for i in ex.get("issues") or [] if not i.get("job") or i.get("job") == j["job"]),
                             "Clicks": sr.get("clicks")})
    tabs["Jobs"] = job_rows
    tabs["Job URLs"] = job_urls

    # All URLs
    all_rows = []
    for p in sorted(pages, key=lambda x: (x.get("status") != 200, -(search.get(norm_url(x.get("url")), {}).get("clicks") or 0), x.get("url"))):
        pc = page_checks(p, partial, host)
        ex = explorer.get(norm_url(p.get("url"))) or {}
        sr = search.get(norm_url(p.get("url")), {})
        fails = [k for k, (st, _) in pc.items() if st == "fail"]
        raw = p if pc["Indexable"][0] != "na" else {}
        all_rows.append({
            "URL": p.get("url"), "Status": first_status(p), "Redirects to": p.get("final_url") or "",
            "Indexable": "Yes" if pc["Indexable"][0] == "pass" else ("Review" if pc["Indexable"][0] == "info" else ""),
            "Why not": pc["Indexable"][1] if pc["Indexable"][0] == "info" else "",
            "Clicks": sr.get("clicks"), "Impressions": sr.get("impressions"),
            "Title": raw.get("title") or "", "Title length": len(raw.get("title") or "") or None,
            "Description": raw.get("description") or "", "Description length": len(raw.get("description") or "") or None,
            "H1": " | ".join(raw.get("h1") or []), "Words": raw.get("words"),
            "Links in": p.get("inlinks"), "Internal links out": raw.get("unique_internal_links"),
            "Click depth": p.get("depth"), "In sitemap": "Yes" if p.get("in_sitemap") else ("" if partial else "No"),
            "Canonical": raw.get("canonical") or "", "Structured data": ", ".join(raw.get("jsonld_types") or []),
            "Images without alt": raw.get("imgs_no_alt"), "Response ms": p.get("ms"), "HTML KB": round((p.get("bytes") or 0) / 1024) or None,
            "Final status": p.get("status"), "Fetch note": p.get("error") or p.get("skipped") or p.get("html_unavailable"),
            "Issues found": "; ".join(plain(i.get("text")) for i in ex.get("issues") or []) or "; ".join(fails),
        })
    tabs["All URLs"] = all_rows

    # Page checks matrix
    matrix = []
    for p in pages:
        if p.get("url"):
            pc = page_checks(p, partial, host)
            row = {"URL": p.get("url")}
            for k, (st, note) in pc.items():
                row[k] = note if st == "info" else {"pass": "Pass", "fail": "Fail", "na": ""}[st] + (f" ({note})" if note and st == "fail" else "")
            row["Raw flags"] = sum(1 for st, _ in pc.values() if st == "fail")
            reviewed = explorer.get(norm_url(p["url"]), {}).get("issues", [])
            row["Confirmed jobs"] = ", ".join(dict.fromkeys(i["job"] for i in reviewed if i.get("job")))
            matrix.append(row)
    matrix.sort(key=lambda r: (not r["Confirmed jobs"], -r["Raw flags"]))
    tabs["Page checks"] = matrix

    # Checks
    chk = []
    for s in sections(report, "checks"):
        for g in s.get("groups", []):
            for it in g.get("items", []):
                chk.append({"Check": it.get("id", ""), "Area": g.get("area", ""), "What it checks": plain(it.get("title")),
                            "Result": STATE_LABEL.get(it.get("state"), it.get("state", "")), "What we saw": plain(it.get("note")),
                            "Job": it.get("job", "")})
    tabs["Checks"] = chk

    if search:
        rows = []
        crawled = {norm_url(p["url"]) for p in pages if first_status(p) is not None}
        for r in sorted(search.values(), key=lambda r: -(r.get("clicks") or 0)):
            rows.append({"URL": r.get("url"), "Host": urlparse(r.get("url") or "").netloc,
                         "In our crawl": "Yes" if norm_url(r.get("url")) in crawled else "No",
                         "Clicks": r.get("clicks"), "Impressions": r.get("impressions"),
                         "CTR %": round(r["ctr"] * 100, 1) if isinstance(r.get("ctr"), (int, float)) and r["ctr"] <= 1 else r.get("ctr"),
                         "Average position": round(r["position"], 1) if isinstance(r.get("position"), (int, float)) else None})
        tabs["Search data"] = rows

    nc = []
    for s in sections(report, "locked"):
        for it in s.get("items", []):
            nc.append({"What we couldn't check": plain(it.get("title")), "What it would show": plain(it.get("text")), "What it needs": plain(it.get("needs"))})
    tabs["Not checked"] = nc

    how = [{"Topic": "Indexable", "Detail": "Raw HTML signals only. Review intent and rendering. Actual Google indexing needs separate evidence."}]
    if a.search:
        how.append({"Topic": "Search data", "Detail": f"Exact host and URL joins. Excluded {excluded} rows from other hosts or invalid URLs. Missing metrics are unknown."})
    for s in sections(report, "notes"):
        for g in s.get("groups", []):
            for it in g.get("items", []):
                how.append({"Topic": plain(g.get("title")), "Detail": plain(it)})
    how.append({"Topic": "Crawl", "Detail": f"{summary.get('fetched', len(pages))} URLs fetched from {summary.get('start')}, {summary.get('crawled_at', '')}" + (" (stopped at the page limit)" if summary.get("limit_reached") else "")})
    if partial:
        how.append({"Topic": "Partial coverage", "Detail": "Inlinks reflect this sample only. Do not infer orphan pages, site-wide failures or actual indexing from the matrix."})
    tabs["How we checked"] = how

    # Start here
    hero = (sections(report, "hero") or [{}])[0]
    start = [{"": "Site", " ": site}, {"": "Main finding", " ": plain(hero.get("title"))}]
    for sc in ([] if partial else hero.get("scores", [])):
        start.append({"": sc.get("label"), " ": f"{sc.get('value')} ({plain(sc.get('note'))})"})
    for cv in hero.get("coverage", []):
        start.append({"": "Coverage", " ": plain(cv.get("text"))})
    start.append({"": "Jobs to do", " ": f"{len(job_rows)} (Jobs tab, in the order to fix them)"})
    if href:
        start.append({"": "Report", " ": href})

    other = [(f.get("label") or KIND.get(str(f.get("kind")), "File"), f.get("href")) for f in report.get("files", []) if isinstance(f, dict) and f.get("href") and f.get("kind") not in ("sheet", "report")]
    for lbl, h in other:
        start.append({"": lbl, " ": h})
    write(a.out, tabs, start, href, matrix_cols=list(matrix[0].keys()) if matrix else [], other_files=other, logo=meta.get("logo"))


def add_logo(ws, logo):
    """The audited site's logo (a data URI from get_logo.py) at the top right of Start here. Skipped quietly if Pillow is missing."""
    if not logo or not str(logo).startswith("data:image/") or "svg" in str(logo)[:20]:
        return
    try:
        import base64, io
        from openpyxl.drawing.image import Image as XLImage
        from PIL import Image as PILImage
        if len(logo) > 2_800_000:
            return
        im = PILImage.open(io.BytesIO(base64.b64decode(logo.split(",", 1)[1], validate=True)))
        if max(im.size) > 2048:
            return
        im = im.convert("RGBA")
        im.thumbnail((64, 64)); buf = io.BytesIO(); im.save(buf, "PNG"); buf.seek(0)
        x = XLImage(buf); x.width = x.height = 40
        ws.add_image(x, "D1")
    except Exception:
        pass


KIND = {"doc": "Audit doc", "prompt": "Fix prompt for your AI agent", "sheet": "Spreadsheet"}


WIDTH = {"URL": 60, "Redirects to": 40, "Example": 50, "What's wrong": 50, "Why it matters": 60, "What to do": 60, "Steps": 60,
         "Done when": 45, "Title": 45, "Description": 50, "H1": 40, "Canonical": 45, "Issues found": 55, "What we saw": 55,
         "What it checks": 40, "What we saw on this page": 55, "What we couldn't check": 40, "What it would show": 60,
         "What it needs": 40, "Detail": 100, "Topic": 22, "Why not": 24, "Structured data": 24, " ": 100, "": 22}
TEXT_COLS = {"URL", "Redirects to", "Example", "Canonical", "Title", "Description", "H1", "What's wrong", "Why it matters", "What to do",
             "Steps", "Done when", "Issues found", "What we saw", "What it checks", "What we saw on this page", "Detail",
             "What we couldn't check", "What it would show", "What it needs", " ", "", "Why not", "Structured data", "Area", "Who", "Time", "Topic"}
ORDER = ["Start here", "Jobs", "Job URLs", "All URLs", "Page checks", "Checks", "Search data", "Not checked", "How we checked"]
ABOUT = {"Jobs": "Every finding as a job, in the order to fix it", "Job URLs": "Every page each job touches",
         "All URLs": "Every URL we crawled and what we recorded", "Page checks": "Each page against each check (red = fails)",
         "Checks": "Every check we ran and its result", "Search data": "Clicks and impressions per page",
         "Not checked": "What we couldn't see, and what would unlock it", "How we checked": "Sources, dates and limits"}


def write(out, tabs, start, href, matrix_cols, other_files=(), logo=None):
    try:
        from openpyxl import Workbook
        from openpyxl.cell.cell import Cell
        from openpyxl.worksheet.hyperlink import Hyperlink
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError:
        base = os.path.splitext(out)[0]
        os.makedirs(base, exist_ok=True)
        for name, rows in [("Start here", start)] + [(k, tabs[k]) for k in ORDER[1:] if k in tabs]:
            if not rows:
                continue
            with open(os.path.join(base, name.replace(" ", "-").lower() + ".csv"), "w", newline="") as f:
                w = csv.DictWriter(f, fieldnames=[c for c in rows[0].keys() if not c.startswith("_")], extrasaction="ignore")
                w.writeheader()
                for row in rows:
                    w.writerow({k: "'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")) else v for k, v in row.items()})
        print(f"openpyxl not installed: wrote CSV files to {base}/ (pip3 install openpyxl for one .xlsx)")
        return

    wb = Workbook()
    head_fill, head_font = PatternFill("solid", fgColor=DARK), Font(color=WHITE, bold=True)
    fills = {"Pass": PatternFill("solid", fgColor=GOOD), "Fail": PatternFill("solid", fgColor=BAD),
             "Partial": PatternFill("solid", fgColor=WARN), "Not checked": PatternFill("solid", fgColor=NA),
             "Critical": PatternFill("solid", fgColor=BAD), "High": PatternFill("solid", fgColor=BAD),
             "Medium": PatternFill("solid", fgColor=WARN), "Low": PatternFill("solid", fgColor=NA)}
    link_font = Font(color="3B3BDB", underline="single")
    present = [n for n in ORDER if n == "Start here" or tabs.get(n)]

    def sheet(name, rows, first):
        ws = wb.worksheets[0] if first else wb.create_sheet()
        ws.title = name
        cols = [c for c in rows[0].keys() if not c.startswith("_")]
        for ci, c in enumerate(cols, 1):
            cell = ws.cell(row=1, column=ci, value=c if c.strip() else ("About this audit" if ci == 1 and name == "Start here" else None))
            cell.fill, cell.font = head_fill, head_font
            cell.alignment = Alignment(vertical="center", horizontal="left" if c in TEXT_COLS or name == "Page checks" and ci == 1 else "center")
            ws.column_dimensions[get_column_letter(ci)].width = WIDTH.get(c, 16 if name != "Page checks" else 18)
        for ri, r in enumerate(rows, 2):
            for ci, c in enumerate(cols, 1):
                v = r.get(c)
                if isinstance(v, float) and v.is_integer():
                    v = int(v)
                if isinstance(v, str):
                    v = re.sub(r"[\x00-\x08\x0b-\x0c\x0e-\x1f]", "", v)
                cell = ws.cell(row=ri, column=ci, value=v if v != "" else None)
                if isinstance(v, str) and v:
                    cell.data_type = "s"
                wrap = c in ("Why it matters", "What to do", "Steps", "Done when", "What's wrong", "Issues found", "What we saw",
                             "What it would show", "Detail", " ", "What we saw on this page")
                cell.alignment = Alignment(vertical="top", wrap_text=wrap,
                                           horizontal="left" if c in TEXT_COLS or isinstance(v, str) and not v.isdigit() else "center")
                if isinstance(v, (int, float)):
                    cell.number_format = "#,##0" if isinstance(v, int) else "#,##0.0"
                key = str(v).split(" (")[0] if v is not None else ""
                if key in fills and c in ("Result", "Priority") or (name == "Page checks" and ci > 1 and key in ("Pass", "Fail")):
                    cell.fill = fills[key]
                if isinstance(v, str) and v.startswith(("http://", "https://")) and c in ("URL", "Example", "Redirects to", "Canonical", "What it needs", " "):
                    cell.hyperlink = v
                    cell.font = link_font
            if name == "Jobs" and r.get("_report"):
                cell = ws.cell(row=ri, column=len(cols) + 1, value="Open slide")
                cell.hyperlink, cell.font = r["_report"], link_font
            if name == "Jobs" and "Job URLs" in present:
                cell = ws.cell(row=ri, column=len(cols) + 2, value="Pages")
                cell.font = link_font
        if name == "Jobs":
            for extra, label in ((len(cols) + 1, "Report slide"), (len(cols) + 2, "Page list")):
                cell = ws.cell(row=1, column=extra, value=label)
                cell.fill, cell.font = head_fill, head_font
                ws.column_dimensions[get_column_letter(extra)].width = 14
        ws.freeze_panes = "B2" if name not in ("Start here",) else "A2"
        if name != "Start here":
            ws.auto_filter.ref = ws.dimensions
        return ws

    sheet("Start here", start, True)
    ws = wb["Start here"]
    r = ws.max_row + 2
    ws.cell(row=r, column=1, value="Tabs").font = Font(bold=True)
    for n in present[1:]:
        r += 1
        c = ws.cell(row=r, column=1, value=n)
        c.hyperlink, c.font = Hyperlink(ref=c.coordinate, location=f"'{n}'!A1"), link_font
        ws.cell(row=r, column=2, value=ABOUT.get(n, ""))
    # the report, doc and fix prompt rows open their file
    targets = dict([("Report", href)] + list(other_files)) if href else dict(other_files)
    for row in ws.iter_rows(min_row=2, max_col=2):
        t = targets.get(str(row[0].value))
        if t and row[1].value == t:
            row[1].hyperlink, row[1].font = t, link_font
    ws.freeze_panes = None
    add_logo(ws, logo)
    for n in present[1:]:
        sheet(n, tabs[n], False)
    # job ids in Jobs link to their first row in Job URLs
    if "Job URLs" in wb.sheetnames and "Jobs" in wb.sheetnames:
        first = {}
        for i, row in enumerate(wb["Job URLs"].iter_rows(min_row=2, max_col=1, values_only=True), 2):
            first.setdefault(row[0], i)
        jw = wb["Jobs"]
        pages_col = jw.max_column
        for i in range(2, jw.max_row + 1):
            jid = jw.cell(row=i, column=1).value
            if jid in first:
                link = jw.cell(row=i, column=pages_col)
                if isinstance(link, Cell):
                    link.hyperlink = Hyperlink(ref=link.coordinate, location=f"'Job URLs'!A{first[jid]}")
            else:
                jw.cell(row=i, column=pages_col).value = None
    wb.save(out)
    print(f"wrote {out}: " + ", ".join(f"{n} ({len(tabs[n])})" for n in present[1:]))


if __name__ == "__main__":
    main()

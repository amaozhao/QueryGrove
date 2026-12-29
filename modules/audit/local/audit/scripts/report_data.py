"""Shared, offline input checks for the audit file formats."""
import base64
import hashlib
import json
from pathlib import Path
import re

JOB_LEVELS = ("critical", "high", "medium", "low")


def page_policy(script):
    """Limit offline reports to their embedded application script and local visual data."""
    digest = base64.b64encode(hashlib.sha256(script.encode("utf-8")).digest()).decode("ascii")
    policy = (f"default-src 'none'; script-src 'sha256-{digest}'; style-src 'unsafe-inline'; "
              "img-src data:; font-src data:; base-uri 'none'; form-action 'none'")
    return f'<meta http-equiv="Content-Security-Policy" content="{policy}">'


def artifact(name, suffix=None):
    """Only link to a sibling report file. No paths, URLs or command files."""
    if not isinstance(name, str) or not re.fullmatch(r"[\w-][\w.-]*\.(?:html|xlsx|txt|md|json)", name):
        raise ValueError("Report links must be plain local file names")
    if suffix and not name.endswith(suffix):
        raise ValueError(f"Expected a sibling {suffix} file")
    return name


def sections(report, kind):
    return [s for s in report.get("sections", []) if s.get("type") == kind]


def collect_jobs(report):
    jobs = []
    ids, keys = set(), set()
    for section in sections(report, "issues"):
        for item in section.get("items", []):
            if item.get("severity") == "tip":
                continue
            if item.get("severity") not in JOB_LEVELS:
                raise ValueError("Unknown issue severity")
            job = dict(item)
            key = job.setdefault("job", f"J{len(jobs) + 1:02d}")
            anchor = str(job.setdefault("id", key))
            if not re.fullmatch(r"J[0-9]{2,6}", str(key)) or int(key[1:]) < 1 or int(key[1:]) in keys:
                raise ValueError("Use a unique job number, e.g. J01")
            if not re.fullmatch(r"[A-Za-z0-9_-]+", anchor) or anchor in ids:
                raise ValueError("Each issue needs a unique simple slide ID")
            keys.add(int(key[1:]))
            ids.add(anchor)
            jobs.append(job)
    return sorted(jobs, key=lambda j: int(j["job"][1:]))


def load_report(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    data["cta"] = data["miniCta"] = False
    for s in sections(data, "locked"):
        s["offer"] = False
    for f in data.get("files", []):
        artifact(f["href"], {"doc": ".html", "prompt": ".txt", "sheet": ".xlsx"}.get(f.get("kind")))
    for section in sections(data, "files"):
        for item in section.get("items", []):
            artifact(item["href"])
    if data.get("workbook"):
        wb = data["workbook"]
        artifact(wb if isinstance(wb, str) else wb["href"], ".xlsx")
    return data


def job_pages(job, related=()):
    urls = list(job.get("urls") or [])
    urls.extend(e["url"] for e in job.get("evidence") or [] if e.get("url"))
    urls.extend(related)
    return list(dict.fromkeys(urls))

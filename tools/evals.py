"""Archive and verify external answer reviews. No model grading is done here."""
import argparse
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = ROOT / "modules/marketing/library"
ARCHIVE = ROOT / "docs/acceptance/evals"


def unique(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError("Duplicate JSON key")
    return obj


def read(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)


def save(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def suite():
    files = read(LIBRARY / "manifest.json")["files"]
    total = assertions = 0
    for path, digest in sorted(files.items()):
        if not path.endswith("/evals/evals.json"):
            continue
        original = LIBRARY / path
        if sha256(original.read_bytes()).hexdigest() != digest:
            raise ValueError("Changed original: " + path)
        topic = original.parents[1].name
        rows = read(original)["evals"]
        cases = {str(row["id"]): row for row in rows}
        if len(cases) != len(rows):
            raise ValueError("Duplicate evaluation ID")
        total += len(rows)
        assertions += sum(len(row.get("assertions", [])) for row in rows)
        yield topic, digest, cases
    if (total, assertions) != (90, 555):
        raise ValueError("Unexpected evaluation set")


def passed(row):
    return all(s.startswith("P ") for s in [row["expected"], *row["checks"]])


def review_digest(row):
    evidence = [row["answer"], row["expected"], row["checks"]]
    return sha256(json.dumps(evidence, ensure_ascii=False).encode("utf-8")).hexdigest()


def validate(case, row):
    if row.get("review_sha256") != review_digest(row):
        raise ValueError("Archived answer or grading changed")
    if not isinstance(row["answer"], str) or not row["answer"].strip():
        raise ValueError("Empty answer")
    if not isinstance(row["checks"], list) or len(row["checks"]) != len(case.get("assertions", [])):
        raise ValueError("Missing or extra assertion evidence")
    for note in [row["expected"], *row["checks"]]:
        if not re.fullmatch(r"[PF] \S.{3,}", note):
            raise ValueError("Missing review rationale")
    snippets = re.findall(r"```json(?:-ld)?\s+([\s\S]*?)```", row["answer"])
    snippets += re.findall(r'<script type="application/ld\+json">([\s\S]*?)</script>', row["answer"])
    for code in snippets:
        json.loads(code, object_pairs_hook=unique)
    return len(snippets)


def assemble(work, topic, digest, cases):
    record = {}
    required = set(cases)
    for attempt, answers, grades in (("blind","outputs","grade"), ("revision","retry","regrade"),
                                     ("repair","repair","finalgrade")):
        if not required:
            break
        written, reviewed = [read(work / folder / (topic + ".json")) for folder in (answers, grades)]
        if set(written) != required or set(reviewed) != required:
            raise ValueError(f"Unexpected or missing IDs in {topic} {attempt}")
        for key in written:
            row = dict(reviewed[key], answer=written[key])
            row["review_sha256"] = review_digest(row)
            validate(cases[key], row)
            record.setdefault(key, {})[attempt] = row
        required = {i for i in required if not passed(record[i][attempt])}
    return {"source_sha256":digest, "cases":record}


def verification(doc, digest, cases):
    if doc["source_sha256"] != digest or set(cases) != set(doc["cases"]):
        raise ValueError("Source or coverage has changed")
    counts = [len(cases), 0, 0, 0, 0, 0, 0]
    for i, case in cases.items():
        entry = doc["cases"][i]
        initial = entry["blind"]
        expected = {"blind"}
        if not passed(initial):
            expected.add("revision")
            if "revision" in entry and not passed(entry["revision"]):
                expected.add("repair")
        if set(entry) != expected:
            raise ValueError("Revision coverage mismatch for " + i)
        final = entry.get("repair", entry.get("revision", initial))
        if len({row["answer"].strip() for row in entry.values()}) != len(entry):
            raise ValueError("Unchanged revision for " + i)
        for row in entry.values():
            counts[6] += validate(case, row)
        counts[1] += passed(initial)
        counts[2] += passed(final)
        counts[3] += len(initial["checks"])
        for n, row in enumerate((initial, final), start=4):
            counts[n] += sum(s.startswith("P ") for s in row["checks"])
    return counts


def detail(topic, i, case, record):
    label = "直通" if passed(record["blind"]) else (
        "修订通过" if passed(record.get("repair", record["revision"])) else "仍有缺口")
    html = [f'<details data-state="{label}"><summary>{topic} · {i}　{label}　{escape(case["prompt"])}</summary>']
    for name, row in record.items():
        html.append("<h3>" + {"blind":"首轮", "revision":"修订复测", "repair":"再次复测"}[name] + "</h3>")
        html.append("<pre>" + escape(row["answer"]) + "</pre>")
        for requirement, reason in zip([case["expected_output"], *case.get("assertions", [])],
                                       [row["expected"], *row["checks"]]):
            html.append(f'<p>{escape(requirement)}<br><b class="{reason[0]}">{escape(reason)}</b></p>')
    return "".join(html) + "</details>"


def report(path, rows, counts):
    total, blind, final, checks, first, last, _ = counts
    path.write_text(f"""<!doctype html><html lang="zh"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>QueryGrove · 逐题验收</title>
<style>body{{max-width:980px;margin:4% auto;padding:16px;color:#193538;background:#f4f7f6;font:16px/1.6 system-ui}}
details{{padding:15px;background:white;border-bottom:1px solid #c0d0cd}}summary{{cursor:pointer}}
pre{{white-space:pre-wrap;overflow-wrap:anywhere;background:#eef4f2;padding:1em}}
.P{{color:#006451}}.F{{color:#a82300}}input,select{{padding:.7em;font:inherit;max-width:90%}}
header{{position:sticky;top:0;background:#f4f7f6;padding:12px 0}}</style>
<h1>QueryGrove · 逐题验收</h1><strong>首轮 {blind}/{total}　修订后 {final}/{total}　显式断言 {first} → {last}/{checks}</strong>
<p>按原题独立作答。修订时可查阅复核意见和原评分要求。展开查看各轮原文及证据。每轮首项为整体预期，其后按原断言顺序排列。P 通过，F 未满足。离线练习不代表执行了真实站点操作。FAQ 的历史收益和 GEO 论文的统计口径按现行资料判读。</p>
<header><input id="q" placeholder="搜索模块、问题或证据"> <select id="state"><option value="">所有状态</option><option>直通</option><option>修订通过</option><option>仍有缺口</option></select> <span id="count"></span></header>
{''.join(rows)}
<script>const q=document.querySelector('#q'),s=document.querySelector('#state');
function filter(){{let n=0;for(const r of document.querySelectorAll('details')){{
r.hidden=(s.value&&s.value!==r.dataset.state)||!r.textContent.toLowerCase().includes(q.value.toLowerCase());if(!r.hidden)n++}}
document.querySelector('#count').textContent=n+' 题'}}q.oninput=s.onchange=filter;filter()</script></html>""",encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prompts", type=Path, help="New directory for blind inputs")
    parser.add_argument("--collect", type=Path, help="Collect reviewed attempts from work directory")
    parser.add_argument("--html", type=Path)
    args = parser.parse_args()
    if args.prompts:
        args.prompts.mkdir(parents=True, exist_ok=False)
        for topic, _, cases in suite():
            save(args.prompts / (topic+".json"), [dict(id=c["id"],prompt=c["prompt"]) for c in cases.values()])
        return
    totals, rows, pending = [0]*7, [], {}
    print("topic cases blind final checks blind_P final_P parsed_JSON")
    for topic, digest, cases in suite():
        path = ARCHIVE / (topic+".json")
        doc = assemble(args.collect, topic, digest, cases) if args.collect else read(path)
        counts = verification(doc, digest, cases)
        pending[path] = doc
        print(topic,*counts)
        totals = [a+b for a,b in zip(totals,counts)]
        rows.extend(detail(topic,i,c,doc["cases"][i]) for i,c in cases.items())
    print("total",*totals)
    if args.collect:
        for path, doc in pending.items():
            save(path, doc)
    if args.html:
        report(args.html, rows, totals)
    if totals[0] != totals[2]:
        raise SystemExit("Unresolved scenario failures")


if __name__ == "__main__":
    main()

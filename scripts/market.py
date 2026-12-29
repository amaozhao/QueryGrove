"""Offline market validation. Keep local demand, provider estimates and site data separate."""

import argparse
from collections import Counter
from math import isfinite
import csv
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

if __package__:
    from .gsc import dimension
    from .signals import COUNTRY, audit, normal, external_url, nonempty
    from .score import source_ref
else:
    from gsc import dimension
    from signals import COUNTRY, audit, normal, external_url, nonempty
    from score import source_ref


def number(value):
    """Read English-format counts, rejecting ambiguous groupings and rounded midpoints."""
    text = str(value).strip().upper()
    m = re.fullmatch(r"(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?\s*([KM]?)", text)
    if not m:
        raise ValueError("Invalid volume")
    result = Decimal(m[1].replace(",", "") + (m[2] or "")) * {"": 1, "K": 1000, "M": 1000000}[m[3]]
    if result != int(result) or result > 2**53 - 1:
        raise ValueError("Invalid count")
    return int(result)


def volume(value):
    if value is None or str(value).strip() in {"", "-", "—", "N/A", "--"}:
        return None
    parts = re.split(r"\s*[-–—]\s*", str(value).strip())
    if len(parts) > 2:
        raise ValueError("Invalid range")
    low, high = number(parts[0]), number(parts[-1])
    if low > high:
        raise ValueError("Reversed volume range")
    return low, high


def import_metrics(path, meta):
    """Read one explicitly scoped provider export, preserving row-level scope."""
    raw = path.read_bytes()
    if len(raw) > 20 * 1024 * 1024:
        raise ValueError("Large export")
    lines = raw.decode(
        "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    ).splitlines()
    for n, line in enumerate(lines[:12]):
        if re.match(r'^"?(?:keyword|query|关键词|关键字)"?[\t,;]', line.strip(), re.I):
            break
    else:
        raise ValueError("Header missing")
    delimiter = next(c for c in ("\t", ";", ",") if c in line)
    table = csv.reader(StringIO("\n".join(lines[n:])), delimiter=delimiter)
    fields = [normal(k) for k in next(table)]
    if len(set(fields)) != len(fields):
        raise ValueError("Duplicate columns")
    aliases = {
        "country": (
            "country",
            "country code",
            "market",
            "国家或地区",
            "市场",
            "territory",
            "country or region",
            "country/region",
            "country / region",
            "location",
            "database",
            "region",
            "geo",
            "location id",
            "国家",
            "国家/地区",
            "地理位置",
            "国家/区域",
        ),
        "country_basis": ("country basis", "country_basis"),
        "match": ("match", "match type", "match_type", "匹配方式", "匹配类型"),
        "snapshot": ("snapshot", "date", "as of", "报告月份", "快照日期", "last update"),
        "period": ("period", "window", "统计周期"),
        "language": ("language", "语言"),
        "device": ("device", "设备"),
        "engine": ("engine", "search engine", "搜索引擎"),
    }
    counts = (
        "avg. monthly searches",
        "avg monthly searches",
        "平均每月搜索次数",
        "月均搜索量",
        "volume",
        "search volume",
    )
    difficulty = ("keyword difficulty", "keyword difficulty %", "kd %", "kd%", "kd", "seo difficulty")
    if not set(fields).intersection(counts + difficulty):
        raise ValueError("No search volume or organic KD column")
    # Reject unknown headers rather than dropping a regional filter in a localized export.
    allowed = set(counts + difficulty).union(*aliases.values()) | {
        "competition",
        "competition (indexed value)",
        "竞争程度",
        "竞争程度（指数值）",
        "currency",
        "cpc",
        "cpc (usd)",
        "intent",
        "trend",
        "three month change",
        "yoy change",
        "top of page bid (low range)",
        "top of page bid (high range)",
        "ad impression share",
        "organic impression share",
        "organic average position",
        "in account",
        "in plan",
        "searches",
    }
    if any(
        col not in allowed and not re.fullmatch(r"searches: [a-z]+ [0-9]{4}", col) for col in fields[1:]
    ):
        raise ValueError("Review unrecognized export column before importing")
    if sum(col in counts for col in fields) > 1 or sum(col in difficulty for col in fields) > 1:
        raise ValueError("Duplicate metric columns")
    planner = any(c in fields for c in counts[:4])
    result = []
    for row in table:
        if not any(row):
            continue
        if len(row) != len(fields):
            raise ValueError("Broken export row")
        cells = dict(zip(fields, row))
        item = dict(meta, query=row[0].strip(), volume=None, kd=None)
        for key, options in aliases.items():
            hits = [cells[c].strip() for c in options if c in cells]
            if hits:
                if len(set(hits)) != 1:
                    raise ValueError("Ambiguous scope")
                item[key] = hits[0]
                if (
                    key in ("country", "engine", "language", "device")
                    and key in meta
                    and item[key] != meta[key]
                ):
                    item["verified"] = False
        if planner:
            item["match"] = "close_variants"
        for field in counts:
            if field in cells:
                item["volume"] = cells[field].strip()
                break
        for field in difficulty:
            if field in cells and cells[field].strip() not in ("", "-", "—", "N/A"):
                item["kd"] = cells[field].strip().rstrip("%")
                item.setdefault("kd_kind", "organic")
                item.setdefault("kd_scale", 100)
                break
        result.append(item)
    return result


def current(value, day, days):
    try:
        return 0 <= (day - date.fromisoformat(value)).days < days
    except (ValueError, TypeError):
        return False


def snapshot(value, day):
    if not isinstance(value, str):
        return False
    if re.fullmatch(r"\d{4}-\d{2}", value):
        start = date.fromisoformat(value + "-01")
        end = (start + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        return end <= day and (day - end).days < 90
    return current(value, day, 90)


def keyword_key(text):
    text = " ".join(text.split())
    return text if any(c.isdigit() for c in text) else text.casefold()


def source_ok(row, site):
    ref = row.get("reference", "")
    return (
        row.get("verified") is True
        and not row.get("revoked")
        and row.get("public", True) is True
        and nonempty(row, "reference")
        and (external_url(ref, site) if "://" in ref else not re.search(r"[@?=&\\]", ref))
    )


def same_query(row, query):
    return nonempty(row, "query") and keyword_key(row["query"]) == keyword_key(query)


def annual_counts(months, snapshot_date):
    """Do not fill suppressed or missing months with zero."""
    if not isinstance(months, dict) or len(months) != 12:
        return None
    last = date.fromisoformat(snapshot_date[:7] + "-01")
    if len(snapshot_date) > 7:
        last -= timedelta(days=1)
    keys = []
    for _ in range(12):
        keys.append(last.strftime("%Y-%m"))
        last = last.replace(day=1) - timedelta(days=1)
    if set(keys) != set(months) or any(v is None or v == "" for v in months.values()):
        return None
    counts = [number(months[k]) for k in reversed(keys)]
    return dict(
        start=keys[-1],
        end=keys[0],
        average=sum(counts) / 12,
        active_months=sum(x > 0 for x in counts),
        peak=max(counts),
        recent_quarter=sum(counts[-3:]),
        previous_quarter=sum(counts[-6:-3]),
    )


def collect_metrics(rows, target, query, day, site):
    estimates, ratings, excluded, series = [], [], [], []
    for r in rows:
        if not same_query(r, query):
            continue
        if (
            r.get("country") != target["country"]
            or r.get("country_basis", "provider_filter") != "provider_filter"
        ):
            excluded.append("outside_market")
            continue
        if (
            r.get("engine") != target["engine"]
            or r.get("language") not in (target["language"], "all", "unreported")
            or r.get("device") not in (target["device"], "unreported")
            or r.get("match") not in ("exact", "close_variants", "grouped")
            or r.get("site", site) != site
        ):
            excluded.append("scope_mismatch")
            continue
        if (
            r.get("verified") is not True
            or not all(nonempty(r, k) for k in ("provider", "reference", "period"))
            or not current(r.get("checked"), day, 30)
            or not snapshot(r.get("snapshot"), day)
            or not snapshot(r.get("snapshot"), date.fromisoformat(r["checked"]))
        ):
            excluded.append("stale_or_unverified")
            continue
        if not source_ok(r, site):
            excluded.append("invalid_source")
            continue
        precision = (
            "matched"
            if (
                r["match"] == "exact"
                and r["language"] == target["language"]
                and r["device"] == target["device"]
                and normal(r["period"]) not in ("unknown", "unspecified", "未知")
            )
            else "reference"
        )
        base = {
            k: r[k]
            for k in ("provider", "reference", "snapshot", "period", "checked", "match", "language")
        }
        base.update(scope=precision, device=r["device"])
        if r.get("volume_kind", "monthly_searches") == "monthly_searches":
            if "months" in r:
                profile = annual_counts(r["months"], r["snapshot"])
                if profile:
                    series.append(dict(base, **profile))
                else:
                    excluded.append("incomplete_months")
            bounds = volume(r.get("volume"))
            if bounds:
                val = dict(base, low=bounds[0], high=bounds[1])
                if val not in estimates:
                    estimates.append(val)
        if r.get("kd") is not None:
            if r.get("kd_kind") != "organic" or r.get("kd_scale") != 100:
                excluded.append("not_organic_kd_100")
            else:
                if isinstance(r["kd"], bool) or not 0 <= float(r["kd"]) <= 100:
                    raise ValueError("Invalid SEO difficulty")
                val = dict(base, value=float(r["kd"]), scale=100)
                if val not in ratings:
                    ratings.append(val)
    # A mismatch calls for review. Do not manufacture a consensus from provider estimates.
    disagreement = any(
        x["low"] > y["high"]
        and all(x[k] == y[k] for k in ("snapshot", "period", "language", "match", "scope"))
        and x["scope"] == "matched"
        for x in estimates
        for y in estimates
    )
    return dict(
        volume=estimates,
        series=series,
        difficulty=ratings,
        excluded_metrics=sorted(set(excluded)),
        volume_disagreement=disagreement,
        positive_volume=not disagreement
        and any(x["low"] > 0 and x["scope"] == "matched" for x in estimates),
    )


def visibility(rows, target, query, day, site):
    seen = {}
    for row in rows:
        if (
            not same_query(row, query)
            or row.get("site") != site
            or row.get("country_basis", "provider_filter") != "provider_filter"
            or row.get("verified") is not True
            or any(row.get(k) != target[k] for k in ("country", "engine", "device"))
            or row.get("revoked")
            or row.get("public", True) is not True
            or row.get("language", target["language"]) != target["language"]
            or row.get("complete", True) is not True
            or row.get("truncated")
            or row.get("page")
            or row.get("grain", "query") != "query"
            or row.get("partial")
            or row.get("search_type", "web") != "web"
            or not current(row.get("end"), day, 90)
        ):
            continue
        start, end = date.fromisoformat(row["start"]), date.fromisoformat(row["end"])
        if (
            start > end
            or type(row["impressions"]) is not int
            or type(row["clicks"]) is not int
            or not 0 <= row["clicks"] <= row["impressions"]
        ):
            raise ValueError("Invalid site window")
        position = row.get("position")
        if position is not None and (
            type(position) not in (int, float) or not isfinite(position) or position < 1
        ):
            raise ValueError("Invalid position")
        key = (start, end)
        summary = {k: row.get(k) for k in ("start", "end", "impressions", "clicks", "position")}
        if key in seen and seen[key] != summary:
            raise ValueError("Conflicting site totals")
        seen[key] = summary
    return [seen[k] for k in sorted(seen)]


def competition(snapshots, target, query, day, site, task, unique_task):
    """Describe one observed organic page at a time, never infer a proprietary KD."""
    out = []
    for s in snapshots:
        if (
            not same_query(s, query)
            or any(s.get(k) != target[k] for k in ("country", "language", "engine", "device"))
            or not current(s.get("checked"), day, 30)
            or s.get("verified") is not True
            or not source_ok(s, site)
            or s.get("task", task if unique_task else None) != task
            or s.get("country_basis") != "provider_filter"
        ):
            continue
        ranked = {}
        seen = set()
        for r in s["results"]:
            if r.get("type") != "organic":
                continue
            rank = r["rank"]
            if type(rank) is not int or rank < 1 or rank > 10 or rank in ranked:
                raise ValueError("Invalid organic rank")
            if not external_url(r["url"], site) or source_ref(r["url"]) in seen:
                continue
            seen.add(source_ref(r["url"]))
            if r.get("revoked") or r.get("public", True) is not True:
                continue
            ranked[rank] = r
        hosts = {urlsplit(r["url"]).hostname.removeprefix("www.") for r in ranked.values()}
        checked = [
            r
            for r in ranked.values()
            if r.get("verified") is True
            and nonempty(r, "proof")
            and r.get("match") in ("direct", "adjacent", "unrelated")
        ]
        reviewed_hosts = {urlsplit(r["url"]).hostname.removeprefix("www.") for r in checked}
        direct = sum(r["match"] == "direct" for r in checked)
        out.append(
            dict(
                checked=s["checked"],
                reference=s["reference"],
                results=len(ranked),
                hosts=len(hosts),
                reviewed=len(checked),
                direct=direct,
                direct_share=direct / len(checked)
                if len(checked) >= 5 and len(reviewed_hosts) >= 3
                else None,
            )
        )
    return out


def assess(data):
    day = date.fromisoformat(data["as_of"])
    site = data["site"]
    if not data["targets"] or not data["keywords"]:
        raise ValueError("No market or phrases")
    results = []
    seen = set()

    query_counts = Counter(keyword_key(k["query"]) for k in data["keywords"])
    for raw in data["targets"]:
        target = {k: raw[k] for k in ("country", "engine", "language", "device")}
        c = target["country"]
        identity = tuple(target[k] for k in ("country", "engine", "language", "device"))
        if (
            c not in COUNTRY
            or target["engine"] not in ("google", "bing")
            or not nonempty(target, "language")
            or target["language"].lower() in ("unknown", "all", "unreported", "und")
            or not re.fullmatch(r"[A-Za-z]{2,3}(?:-[a-zA-Z0-9]{2,8})*", target["language"])
            or dimension(c, target["device"]) != (c, target["device"])
            or target["device"] == "UNKNOWN"
            or identity in seen
        ):
            raise ValueError("Invalid or duplicate scope")
        seen.add(identity)
        report = audit(dict(data, target_market=c))
        by_task = {t["task"]: t["plan"] for t in report["topics"]}
        keywords = []
        unique = set()
        for k in data["keywords"]:
            query = k["query"].strip()
            pair = (keyword_key(query), k["task"])
            if not query or pair in unique:
                raise ValueError("Empty or duplicate phrase")
            unique.add(pair)
            plan = by_task[k["task"]]
            measured = collect_metrics(data.get("metrics", []), target, query, day, site)
            traffic = visibility(data.get("visibility", []), target, query, day, site)
            sample = competition(
                data.get("serps", []), target, query, day, site, k["task"], query_counts[pair[0]] == 1
            )
            keywords.append(
                dict(
                    query=query,
                    task=k["task"],
                    events=plan["event_ids"],
                    action=plan["action"],
                    visibility=traffic,
                    serp=sample,
                    **measured,
                )
            )
        results.append(dict(target=target, keywords=keywords, fieldwork=report))
    return dict(as_of=str(day), site=site, markets=results, publication_authorized=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", help="JSON or - for stdin")
    parser.add_argument(
        "--csv", type=Path, help="One explicitly scoped export described by import_scope"
    )
    opts = parser.parse_args()
    try:
        data = json.loads(
            sys.stdin.read() if opts.input == "-" else Path(opts.input).read_text(encoding="utf-8-sig")
        )
        if opts.csv:
            data.setdefault("metrics", []).extend(import_metrics(opts.csv, data["import_scope"]))
        print(json.dumps(assess(data), ensure_ascii=False, indent=2, allow_nan=False))
    except (KeyError, TypeError, ValueError, AttributeError, OSError, csv.Error, OverflowError):
        parser.error("请核对国家、语言、设备、检索口径、证据日期及指标值。")


if __name__ == "__main__":
    main()

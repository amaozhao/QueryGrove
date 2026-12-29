"""Screen one or two verified GSC query windows, without inferring missing data."""
import argparse
from bisect import bisect_right
from collections import defaultdict
from datetime import date
from fractions import Fraction
import json
import math
from pathlib import Path
import sys

if __package__:
    from .gsc import COUNTRIES
    from .intent import INTENTS
else:
    from gsc import COUNTRIES
    from intent import INTENTS


def window(report, confirmed):
    rows = report["query"]
    issues = [] if confirmed else ["需人工确认完整性、筛选和查询聚合口径"]
    if (not report["property"] or report["zone"] != "America/Los_Angeles" or report["search_type"] != "web"
            or report.get("aggregation", "byProperty") != "byProperty"):
        issues.append("需要同一 GSC 资源的 PT web 查询级汇总")
    if (report["offset"] or report["counts"]["query"] != len(rows) or report.get("partial")
            or report.get("filtered") or any(report.get("filters", {}).values())):
        issues.append("有截断、筛选或分页，请重新导出完整查询表")
    start, end = report["start"], report["end"]
    if not start or not end or (date.fromisoformat(end) - date.fromisoformat(start)).days != 27:
        issues.append("缺少精确的 28 天窗口")
    partitions = {(r["country"], r["device"]) for r in rows}
    if len(partitions) != 1:
        raise ValueError("每份报告须有一个明确分区的查询行，请按国家和设备分开输入")
    country, device = partitions.pop()
    if country not in COUNTRIES - {"UNKNOWN"} or device not in {"desktop","mobile","tablet","all"}:
        issues.append("国家或设备未确认")
    queries, days = {}, set()
    for row in rows:
        q, c, n, pos = row["query"], row["clicks"], row["impressions"], row["position"]
        if (not isinstance(q, str) or not q.strip() or q in queries or row["page"] is not None
                or type(n) is not int or type(c) is not int or not 0 <= c <= n
                or (pos is not None and (not math.isfinite(pos) or pos < 1)) or not row["evidence"]):
            raise ValueError("需要 gsc.py 生成的唯一原词、原始查询粒度和有效观测")
        queries[q] = row
        days.update(e["date"] for e in row["evidence"])
    if any(r.get("scope_confirmed") is not True for r in rows):
        issues.append("原始查询范围未确认")
    if days != {None} and (None in days or len(days) != 28 or not start or not end
                          or any(not start <= date.fromisoformat(d).isoformat() <= end for d in days)):
        issues.append("日片缺日、超出窗口或混入整窗快照")
    return queries, dict(property=report["property"], country=country, device=device, start=start,
                         end=end, basis="snapshot" if days == {None} else "daily", issues=issues)


def change(cur, old):
    result = dict(direction=None, impressions_rate=None, clicks_rate=None)
    if not cur or not old:
        if (cur or old)["impressions"] > 0:
            result["direction"] = "new" if cur else "not_returned"
        return result
    if min(cur["impressions"], old["impressions"]) < 100:
        result["direction"] = "low_sample"
        return result
    directions = set()
    for metric, floor, minimum in (("impressions", 30, 100), ("clicks", 5, 10)):
        base = old[metric]
        delta = cur[metric] - base
        if base >= minimum:
            result[metric + "_rate"] = delta / base
            if abs(delta) >= floor and 4 * abs(delta) >= base:
                sign = "up" if delta > 0 else "down"
                result[metric] = sign
                directions.add(sign)
    result["direction"] = "mixed" if len(directions) == 2 else next(iter(directions), "below_threshold")
    return result


def bucket(row, label):
    pos = row["position"]
    if (not pos or pos >= 31 or row["ranked_impressions"] != row["impressions"]
            or type(label.get("brand")) is not bool or label.get("intent") not in INTENTS[:-1]
            or not all(isinstance(label.get(k), str) and label[k].strip() for k in ("alias", "group"))
            or label.get("excluded")):
        return None
    return label["brand"], label["intent"], bisect_right([4, 8, 16], pos)


def cohorts(rows, labels):
    # Keep one control per alias family. A family assigned to conflicting
    # groups needs review and cannot act as an independent control.
    by_alias = defaultdict(list)
    for q, row in rows.items():
        label = labels.get(q, {})
        key = bucket(row, label)
        if key and row["impressions"] >= 20:
            by_alias[label["alias"]].append((key, label["group"], row["impressions"], q))
    controls = defaultdict(list)
    for aliases in by_alias.values():
        if len({entry[1] for entry in aliases}) != 1:
            continue
        key, group, n, q = min(aliases, key=lambda a: (-a[2], a[3]))
        controls[key].append((Fraction(rows[q]["clicks"], n), group, n))
    for key, sample in controls.items():
        sample.sort()
        omitted, totals = defaultdict(list), defaultdict(int)
        for i, (_, group, n) in enumerate(sample):
            omitted[group].append(i)
            totals[group] += n
        yield key, (sample, omitted, totals, sum(totals.values()))


def baseline(row, label, pools):
    n = row["impressions"]
    key = bucket(row, label)
    if n < 100 or key not in pools:
        return None
    sample, omitted, totals, total = pools[key]
    skip = omitted[label["group"]]
    count = len(sample) - len(skip)
    if count < 10 or total - totals[label["group"]] < 500:
        return None

    # Select a median without rescanning the entire bucket for each target.
    def select(k):
        lo, hi = k, k + len(skip)
        while lo < hi:
            mid = (lo + hi) // 2
            if mid - bisect_right(skip, mid) < k:
                lo = mid + 1
            else:
                hi = mid
        return sample[lo][0]

    median = (select((count - 1) // 2) + select(count // 2)) / 2
    actual = Fraction(row["clicks"], n)
    gap = median - actual
    return dict(peers=count, median=float(median), actual=float(actual), gap_pp=float(gap * 100),
                gap_clicks=float(max(0, gap * n)), low=gap >= Fraction(2, 100) and gap * n >= 3)


def metrics(row):
    if row is None:
        return None
    return {field: row[field] for field in ("clicks", "impressions", "position", "ranked_impressions")}


def analyze(current, previous=None, labels=None, confirmed=False):
    labels = {} if labels is None else labels
    if not isinstance(labels, dict) or any(not isinstance(v, dict) for v in labels.values()):
        raise ValueError("分类文件须为原词到标签对象的映射")
    now, scope = window(current, confirmed)
    prior, past = window(previous, confirmed) if previous is not None else ({}, None)
    valid = not scope["issues"]
    issues = []
    if past:
        if any(scope[k] != past[k] for k in ("property", "country", "device")):
            issues.append("资源、国家或设备不同")
        if valid and not past["issues"] and (date.fromisoformat(scope["start"]) - date.fromisoformat(past["end"])).days != 1:
            issues.append("窗口不相邻")
    comparable = bool(past and valid and not past["issues"] and not issues)
    pools = dict(cohorts(now, labels)) if valid and scope["country"] != "GLOBAL" and scope["device"] != "all" else {}
    queries = []
    for q in list(now) + ([q for q in prior if q not in now] if comparable else []):
        cur, old, label = now.get(q), prior.get(q), labels.get(q, {})
        low = near = ctr = None
        if valid and cur:
            n, pos = cur["impressions"], cur["position"]
            if label.get("model") is True or label.get("intent") == "procurement":
                low = 1 <= n <= 19
            if pos is not None and cur["ranked_impressions"] == n:
                near = n >= 20 and 4 <= pos <= 15
            ctr = baseline(cur, label, pools)
        queries.append(dict(query=q, current=metrics(cur), previous=metrics(old) if comparable else None,
                            low_volume=low, near_top=near, ctr_comparison=ctr,
                            change=change(cur, old) if comparable else None))
    return dict(current=scope, previous=past, comparable=comparable, issues=issues, queries=queries)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("current", type=Path)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--confirmed", action="store_true", help="已核验各窗口的完整性、同一筛选和查询级聚合")
    args = parser.parse_args()
    try:
        docs = [json.loads(path.read_text(encoding="utf-8-sig")) if path else None
                for path in (args.current, args.previous, args.labels)]
        print(json.dumps(analyze(*docs, confirmed=args.confirmed), ensure_ascii=False, indent=2, allow_nan=False))
    except (OSError, TypeError, KeyError, AttributeError, OverflowError, UnicodeError, json.JSONDecodeError):
        sys.exit("请检查 gsc.py 输出及分类文件的格式与路径")
    except ValueError as exc:
        sys.exit(str(exc))

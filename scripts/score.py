"""Recompute editorial decisions from reviewed, anonymised evidence. No network."""
import argparse
from datetime import date
import json
from math import isfinite
from pathlib import Path
import re
import sys
from urllib.parse import parse_qsl, urlencode, urlsplit

if __package__:
    from .gsc import COUNTRIES, dimension
else:
    from gsc import COUNTRIES, dimension

FIT = {"direct": 30, "family": 22, "adjacent": 12, "unknown": 0, "unrelated": 0}
INTENT = {"procurement": 20, "transaction": 25, "comparison": 16, "selection": 16,
          "technical": 10, "learning": 6, "navigation": 0, "support": 0, "unknown": 0}
FIRST = {"gsc", "bing_site", "direct", "internal"}
EXTERNAL = {"suggest", "public", "procurement", "planner", "bing_market"}
NON_SEARCH = {"direct", "public", "procurement"}
GAPS = {"sub": "section", "core": "refresh", "duplicate": "consolidate", "complete": "hold"}


def tier(n):
    return "priority" if n >= 75 else "reserve" if n >= 55 else "hold"


def bounded(n):
    return max(0, min(100, n))


def count(x):
    if type(x) is not int or not 0 <= x <= 2**53 - 1:
        raise ValueError("数量应为非负安全整数")
    return x


def positive(x):
    return type(x) in (float, int) and isfinite(x) and x > 0


def age(as_of, value):
    return (as_of - date.fromisoformat(value)).days if value else None


def present(value):
    return isinstance(value, str) and bool(value.strip())


def local_proof(row, country):
    """An explicit geography in the source, never a language or publisher guess."""
    return (
        row.get("country") == country
        and row.get("country_basis")
        in {"explicit_location", "official_jurisdiction", "request_location", "verified_customer_region"}
        and present(row.get("country_proof"))
    )


def same_scope(row, item):
    target = item.get("target_market")
    if target and row.get("kind") != "material":
        if (
            row.get("country") != target
            or row.get("verified") is not True
            or row.get("engine", item.get("engine", "google")) != item.get("engine", "google")
        ):
            return False
        expected_engine = {
            "gsc": "google",
            "planner": "google",
            "bing_market": "bing",
            "bing_site": "bing",
        }.get(row.get("kind"))
        if expected_engine and item.get("engine", "google") != expected_engine:
            return False
        if row.get("kind") in (
            "reader",
            "inquiry",
            "direct",
            "public",
            "procurement",
        ) and not local_proof(row, target):
            return False
        if row.get("kind") in ("planner", "bing_market") and (
            row.get("match") != "exact"
            or row.get("volume_kind") != "monthly_searches"
            or not present(row.get("period"))
            or row["period"].strip().casefold() in ("unknown", "unspecified", "未知")
            or row.get("engine") != item.get("engine", "google")
        ):
            return False
        if row.get("kind") in (
            "planner",
            "bing_market",
            "suggest",
            "gsc",
            "bing_site",
            "pair",
            "rank",
            "internal",
        ):
            if row.get("country_basis") != "provider_filter" or not present(row.get("reference")):
                return False

    return all(
        row.get(key, item.get(key)) == item.get(key)
        for key in ("site", "country", "device", "language", "property", "scope", "task", "object")
    )


def onsite(url, site):
    if not present(url) or re.search(r"[\s\\]", url):
        return False
    link = urlsplit(url)
    return (link.scheme in ("http", "https") and link.netloc.lower() == site.lower()
            and not link.fragment and not link.username)


def source_ref(reference):
    """Collapse tracked links to the same discussion, retaining real object IDs."""
    if not present(reference):
        return None
    reference = reference.strip()
    link = urlsplit(reference)
    if link.scheme not in ("http", "https"):
        return reference
    params = sorted((k, v) for k, v in parse_qsl(link.query, keep_blank_values=True)
                    if not k.lower().startswith("utm_") and k.lower() not in ("gclid", "fbclid"))
    return link.netloc.lower(), link.path.rstrip("/"), urlencode(params)


def external_record(row, day):
    """Check the provenance that must survive a handoff from signals.py."""
    if not all(present(row.get(k)) for k in
               ("task","country","site","lineage","locator","text","reference","checked")):
        return False
    url = urlsplit(row["reference"])
    host = (url.hostname or "").lower().rstrip(".")
    site = row["site"].lower().removeprefix("www.").rstrip(".")
    return (row.get("origin") == "external" and row.get("access") == "original"
            and url.scheme in ("http", "https") and host and not url.username
            and host != site and not host.endswith("." + site) and row["country"] != "GLOBAL"
            and 0 <= age(day, row["checked"]) < 30 and (row.get("date") or "") <= row["checked"])


def general_topic(item):
    # Non-geographic editorial tasks do not imply global search coverage.
    return (item.get("location_independent") is True and item.get("country") == "UNKNOWN"
            and item.get("device") == "UNKNOWN" and item.get("intent") in
            {"learning", "technical", "selection", "comparison"} and present(item.get("task")))


def demand(item, day):
    families, direct, sources, warnings = set(), set(), {}, []
    stale, weak, conflict, commercial = False, False, False, False
    primary = "gsc" if item.get("engine", "google") == "google" else "bing_site"
    current, qualified = {}, {}
    # Resolve original records before any identified quotes or rewordings.
    for row in sorted(item.get("evidence", []),
                      key=lambda r: bool(r.get("lineage") and r["lineage"] != r.get("id"))):
        source = row["kind"]
        family = "direct" if source in ("inquiry", "reader") else source
        if family not in FIRST | EXTERNAL or row.get("origin") in ("competitor", "idea", "ai"):
            continue
        if (source == "procurement" or row.get("origin") == "external") and not external_record(row,day):
            warnings.append("站外需求缺少近期原件核验，未计分")
            continue
        ref = row.get("id")
        lineage = row.get("lineage") or ref
        if not present(ref) or not same_scope(row, item) or row.get("revoked"):
            warnings.append("未计入无编号、已撤销或范围不符的线索")
            continue
        # A different wording may describe the same task. Require an
        # explicit editorial reason before pooling demand across queries.
        if row.get("query", item["query"]) != item["query"] and not present(row.get("same_task")):
            warnings.append(f"{ref} 属于另一问法，未确认同一对象和任务")
            continue
        if family in ("gsc", "bing_site"):
            if row.get("impressions") is None or not count(row["impressions"]):
                continue
        elif family in ("planner", "bing_market"):
            if not positive(row.get("value")):
                continue
        elif family == "internal":
            if count(row.get("sessions", 0)) < 3 or count(row.get("days", 0)) < 2:
                continue
        if family not in ("gsc", "bing_site") and row.get("verified") is not True:
            warnings.append(f"{ref} 尚未核实")
            continue
        days = age(day, row.get("date"))
        if days is not None and days < 0:
            warnings.append(f"{ref} 晚于截止日")
            continue
        # An actual reader question can be independent of geography. Never
        # infer regional volume or a query-page relationship from it.
        anonymous_device = item["device"] == "UNKNOWN"
        general = (general_topic(item) and source in ("reader","public")
                   and row.get("task") == item["task"] and present(row.get("reference")))
        if (days is None or (item["country"] == "UNKNOWN" and not general) or
                (anonymous_device and family != "direct" and not
                 (family in NON_SEARCH and row.get("origin") == "external"))):
            weak = True
            continue
        if days >= 90:
            stale = True
            continue
        keys = [("record", ref), ("record", lineage)]
        locator = source_ref(row.get("reference"))
        if locator:
            keys.append(("reference", locator))
        related = [sources[key] for key in keys if key in sources]
        if any(prior != family for prior, _ in related):
            warnings.append(f"{ref} 与已有记录同源")
            continue
        root = related[0][1] if related else lineage
        for key in keys:
            sources[key] = family, root
        qualified[ref] = row
        families.add(family)
        if family == "direct":
            commercial |= source == "inquiry"
            if days < 28:
                direct.add(root)
        if (family == primary and days == 0 and row.get("complete") is True
                and age(day, row.get("start")) == 27 and row.get("query", item["query"]) == item["query"]):
            pos = row.get("position")
            if pos is not None and not positive(pos):
                raise ValueError("均位须为正数或 null")
            current[(row["impressions"], pos)] = ref

    if len(current) > 1:
        conflict = True
        warnings.append("同口径当前主词存在不同观测值，核对版本")
    impressions, position = next(iter(current)) if len(current) == 1 else (0, None)
    first, external = families & FIRST, families & EXTERNAL
    if first and len(families) >= 2:
        confidence = "high"
    elif first & {"direct", "internal"} or impressions >= 20 or len(external) >= 2:
        confidence = "medium"
    elif families or stale or weak:
        confidence = "low"
    else:
        confidence = "none"
    points = 15 if confidence == "high" else 10 if first or len(external) >= 2 else 5 if external else 0
    return dict(D=points, first=bool(first), confidence=confidence, families=sorted(families),
                commercial=commercial, recent=len(direct), stale=stale and not families and not weak,
                impressions=impressions, position=position, warnings=warnings, conflict=conflict,
                qualified=qualified)


def article_checks(item, review, d, day):
    """Only cite records admitted for this task. Never infer that a form or a claim was checked."""
    gaps = []
    task = item.get("task")
    checks = review.get("checks") or {}
    question = review.get("question")
    asset = review.get("material")
    evidence = item.get("evidence", [])

    def linked(ref):
        matches = [row for row in evidence if present(ref) and row.get("id") == ref]
        if not matches or any(copy != matches[0] for copy in matches[1:]):
            return {}
        row = matches[0]
        if (not present(task) or row.get("task") != task or not same_scope(row, item)
                or row.get("verified") is not True or row.get("revoked")
                or not present(row.get("reference")) or (age(day, row.get("date")) or 0) < 0):
            return {}
        return row

    q = linked(question)
    if (not q or q != d["qualified"].get(question)
            or q["kind"] not in ("inquiry", "reader", "public", "procurement", "gsc", "bing_site", "internal")
            or not present(q.get("text"))):
        gaps.append("用同一读者任务下已核实、未过期的问题编号、来源及匿名问题摘要补证")
    if d["confidence"] not in ("medium", "high"):
        gaps.append("补一条已核实的一手用户问题或不同渠道的独立证据。同渠道多个案例仍只算一类")
    if d["families"] and not d["first"] and review.get("applicable") is not True:
        gaps.append("请站主确认外部提问适用于本站读者和目标市场")
    m = linked(asset)
    asset_ok = (m.get("kind") == "material" and m.get("origin") == "first_party"
                and m.get("rights") == "approved" and present(m.get("difference")))
    if not asset_ok:
        gaps.append("补一份有编号、同任务、已核权的自有材料，说明能新增什么答案")
    distinct = review.get("independent") is True and present(review.get("distinct_proof"))
    if not distinct:
        gaps.append("说明读者能完成的新任务，以及为何不能在原页补节解决")
    days = age(day, checks.get("checked"))
    if days is None or not 0 <= days < 90:
        gaps.append("记录近期核对清单和转化入口的实际日期")
    for key, label in (("drafts","草稿和简报"), ("plans","计划和在途任务"), ("rejections","历史拒绝")):
        if not present(checks.get(key)):
            gaps.append(f"核查{label}，记录清单或依据编号")
    cta_ok = (review.get("cta") in ("direct", "indirect") and onsite(review.get("next"), item["site"])
              and present(checks.get("cta")) and urlsplit(review["next"]).path != review.get("target"))
    if not cta_ok:
        gaps.append("核实一个已可到达的本站下一步入口，记录读者能执行的具体动作")
    if (review.get("history") == "reopened"
            and review.get("new_evidence") not in (q.get("id"), m.get("id"))):
        gaps.append("重开需指向已复核的新增问题或自有材料编号")
    return {"missing":gaps, "asset_verified":asset_ok, "distinct":distinct, "cta_verified":cta_ok}


def match(item, review, day):
    observed, pages = {}, []
    for row in review.get("observed", []) if item["device"] != "UNKNOWN" else []:
        url = row["url"]
        days = age(day, row.get("date"))
        if (not same_scope(row, item) or not onsite(url, item["site"]) or not present(row.get("id"))
                or days is None or days < 0 or row.get("query", item["query"]) != item["query"]):
            continue
        if (row["kind"] == "pair" and days < 28 and item.get("engine", "google") == "google"
                and count(row.get("impressions", 0)) > 0):
            observed[url] = 15
        elif row["kind"] == "rank" and days < 30 and positive(row.get("position")):
            observed.setdefault(url, 8)
    for page in review.get("pages", []):
        url = page["url"]
        if (not onsite(url, item["site"]) or page.get("eligible", True) is not True
                or page.get("language", item["language"]) != item["language"]):
            continue
        coverage = page.get("coverage", "unknown")
        if not present(page.get("proof")):
            coverage = "unknown"
        body = {"complete": 20, "partial": 10, "absent": 0, "unknown": None, "conflict": None}[coverage]
        checked = age(day, page.get("checked"))
        parts = {"object": {"exact": 35, "family": 20, "other": 0}[page["object"]],
                 "task": {"same": 25, "related": 10, "other": 0}[page["task"]],
                 "coverage": body, "observation": observed.get(url, 0),
                 "checked": 5 if checked is not None and 0 <= checked < 90 else 0}
        score = sum(parts.values()) if body is not None else None
        pages.append(dict(url=url, score=score, parts=parts, coverage=coverage,
                          same=page["task"] == "same", interchangeable=page.get("interchangeable") is True))
    pages.sort(key=lambda p: (p["score"] is None, -(p["score"] or 0), p["url"]))
    return pages, sorted(observed)


def opportunity(d, absent):
    pos = d["position"]
    if d["impressions"] >= 20 and pos is not None:
        if 4 <= pos <= 15:
            return 15
        if 15 < pos <= 30:
            return 10
    if absent and d["first"]:
        return 8
    return 4 if d["impressions"] else 0


def evaluate(item):
    for key in ("site", "country", "language", "device", "query", "as_of"):
        if not present(item.get(key)):
            raise ValueError(f"缺少 {key}")
    day = date.fromisoformat(item["as_of"])
    country, device = dimension(item["country"], item["device"])
    if (country, device) != (item["country"], item["device"]):
        raise ValueError("请使用规范国家码和设备名称")
    if item.get("engine", "google") not in ("google", "bing"):
        raise ValueError("引擎仅支持 google 或 bing")
    if "target_market" in item and (item["target_market"] != country or
                                    country not in COUNTRIES - {"UNKNOWN","GLOBAL"}):
        raise ValueError("Target market must match the scored country")
    d = demand(item, day)
    intent = item["intent"]
    parts = {"B": FIT[item["fit"]], "I": INTENT[intent], "D": d["D"]}
    if d["commercial"]:
        parts["I"] = 25
    result = {k:item[k] for k in ("site","country","language","device","query","as_of")}
    result.update(parts=parts, base=sum(parts.values()), confidence=d["confidence"], families=d["families"],
                  priority=None, topicScore=None, tier=None, warnings=d["warnings"])
    review = item.get("review") or {}
    pages, observed = match(item, review, day)
    result.update(pages=pages, observed=observed)
    article = review.get("gap") == "new" and review.get("format") == "article"
    checks = article_checks(item, review, d, day) if article else {}
    gaps = checks.get("missing", [])

    def finish(decision, reason):
        if article:
            if decision == "verify" and reason not in gaps:
                gaps.insert(0, reason)
            result["article_checks"] = {
                **checks,
                "status": "eligible" if decision == "article" else decision,
                "next": gaps[0] if decision == "verify" else reason,
            }
        return dict(result, decision=decision, reason=reason)

    if review.get("eligibility") == "excluded":
        return finish("exclude", "已确认市场、供应或权利不适用")
    history = review.get("history")
    if history == "rejected" or (history == "reopened" and not
            all(present(review.get(k)) for k in ("new_evidence", "reopened_by"))):
        return finish("hold", "曾拒绝，需新证据和明确重开")
    if history in ("active", "scheduled"):
        if history == "scheduled":
            parts["P"] = 20
        return finish("hold", "同题已有在途内容，关联原任务")
    if intent in ("navigation", "support"):
        return finish("hold", "转导航或售后帮助")
    if item["fit"] == "unrelated":
        return finish("hold", "与站点业务无关")
    if (review.get("eligibility") != "confirmed" or (country == "UNKNOWN" and not general_topic(item))
            or (device == "UNKNOWN" and not NON_SEARCH.intersection(d["families"]))
            or item["language"] in ("NA", "UNKNOWN")):
        return finish("verify", "确认市场、设备、语言、供货和内容权利")
    if not present(review.get("inventory")) or "pages" not in review or history not in ("clear","reopened"):
        return finish("verify", "核查相关目录、正文、计划和拒绝记录")
    if item["fit"] == "unknown" or intent == "unknown":
        return finish("verify", "核实对象、任务和业务适配")
    if any(p["score"] is None for p in pages) or review.get("unresolved"):
        return finish("verify", "相关正文、材料或归属未核实")
    if set(observed) - {p["url"] for p in review["pages"]}:
        return finish("verify", "先核查实际观测到的页面")
    gap = review.get("gap")
    target = review.get("target", "")
    same = [p for p in pages if p["same"] and p["score"] is not None]
    primary = next((p for p in same if p["url"] == target), None)
    if article and any(p["coverage"] == "complete" for p in same):
        return finish("hold", "同一任务已有完整回答，保留原页")
    if gap == "duplicate":
        if not primary or len({p["url"] for p in same}) < 2 or not present(review.get("duplicate_proof")):
            return finish("verify", "多页不足以证明同意图重复")
    elif len(same) >= 2 and all(p["interchangeable"] for p in same[:2]) and same[1]["score"] >= 50:
        if same[0]["score"] - same[1]["score"] <= 8 and not present(review.get("assignment")):
            return finish("verify","两个可互换页面得分接近，需要核实主页面")
    if gap == "new":
        if article and same:
            return finish("verify", "同一任务已有页面，优先检查应补一节还是更新原文")
        if same and not present(review.get("distinct_proof")):
            return finish("verify", "说明旧页无法解决该任务的具体原因")
        if (not re.fullmatch(r"/(?!/)[^?#\s\\]+", target) or ".." in target.split("/")
                or any(urlsplit(p["url"]).path == target for p in review["pages"])):
            return finish("verify","拟建路径待核实或已占用")
        action = review.get("format")
        if action not in ("article","product","category","landing","feature","service"):
            return finish("hold","缺少独立任务")
    else:
        if gap not in GAPS or not primary:
            return finish("verify", "确认原页面归属与正文缺口")
        if gap == "complete" and primary["coverage"] != "complete":
            return finish("verify", "正文尚未证明完整覆盖")
        if gap == "complete":
            return finish("hold", "已有回答且无新增价值")
        if gap == "sub" and primary["coverage"] != "partial":
            return finish("verify", "补节需有已核实的核心回答和一个从属缺口")
        action = GAPS[gap]

    asset = checks["asset_verified"] if article else present(review.get("material"))
    usable = checks["cta_verified"] if article else onsite(review.get("next"), item["site"])
    c = {"direct":15, "indirect":8, "none":0}[review.get("cta","none")] if usable else 0
    independent = checks["distinct"] if article else review.get("independent") is True
    u = 15 if independent and asset else 8 if asset and primary else 0
    deadline = age(day, review.get("deadline"))
    urgent = (deadline is not None and -14 <= deadline <= 0) or d["recent"] >= 2
    v = 10 if urgent else 5 if d["recent"] or review.get("trend") is True else 0
    conflict = d["conflict"] or review.get("conflict") is True
    missing = present(review.get("missing"))
    a = 0 if conflict or not asset or not c else 8 if missing else 15
    parts.update(O=opportunity(d, gap == "new"), A=a, P=10*int(d["stale"])+10*int(conflict),
                 U=u, V=v, C=c, T=10*min(2, count(review.get("coordination",0))))
    priority = bounded(result["base"]+parts["O"]+a-parts["P"])
    result.update(priority=priority, suggested=action, target=target)
    if conflict:
        return finish("verify", "实质来源矛盾")
    if gaps:
        return finish("verify", gaps[0])
    if not a:
        return finish("verify", "核对可用材料和下一步入口")
    if d["confidence"] not in ("medium","high"):
        return finish("verify", "补同范围、可追溯的需求证据")
    if not d["first"] and review.get("applicable") is not True:
        return finish("verify", "只有外部需求，需人工确认适用性")
    if priority < 55:
        return finish("verify" if missing else "hold", "优先级不足 55")
    result["tier"] = tier(priority)
    result["topicScore"] = bounded((6*priority+5)//10 + u+v+c-parts["T"])
    return finish(action, "符合建议条件，等待人工采纳")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", help="UTF-8 JSON file or - for stdin")
    args = parser.parse_args()
    try:
        data = json.loads(sys.stdin.read() if args.input == "-" else Path(args.input).read_text(encoding="utf-8-sig"))
        output = [evaluate(row) for row in data] if isinstance(data,list) else evaluate(data)
        print(json.dumps(output, ensure_ascii=False, indent=2, allow_nan=False))
    except (OSError, KeyError, ValueError, TypeError, AttributeError) as exc:
        parser.error(f"请核对输入字段、日期和类型（{type(exc).__name__}）")


if __name__ == "__main__":
    main()

"""Plan public research, then audit dated evidence of user needs without any network I/O."""
import argparse
from collections import defaultdict
from datetime import date, timedelta
import json
from pathlib import Path
import re
import sys
from urllib.parse import parse_qsl, unquote, urlsplit

if __package__:
    from .gsc import COUNTRIES
    from .score import local_proof, source_ref
else:
    from gsc import COUNTRIES
    from score import local_proof, source_ref

# The researcher localises product names separately. Translated notices and
# their mirrors do not become independent signals or different demand types.
CHANNELS = {
    "en": ('"request for quotation" OR "invitation to tender" OR "bid specifications"',
           'forum "looking for" OR "which should I buy"', '"scope of supply" OR "acceptance criteria"'),
    "zh": ('采购需求 OR 询价公告 OR 招标文件', '选购 求助 OR 哪个适合', '采购清单 OR 交付验收'),
    "es": ('licitación OR cotización', 'foro "qué comprar"', '"bases técnicas" OR "recepción conforme"'),
    "pt": ('edital OR licitação OR pregão', 'fórum "qual comprar"', '"termo de referência" OR "recebimento definitivo"'),
    "pl": ('zamówienia OR przetarg', 'forum "jaki wybrać"', '"opis przedmiotu zamówienia"'),
    "cs": ('zakázka OR smlouva', 'diskuse "jak vybrat"', 'dodávka příslušenství'),
    "de": ('Ausschreibung OR Beschaffung', 'Forum Kaufberatung', 'Lieferumfang Abnahme'),
    "fr": ("appel d'offres OR consultation", 'forum "quel choisir"', 'cahier des charges'),
}
PUBLIC = {"question", "request", "switch", "review"}
PRIMARY = PUBLIC | {"rfq", "contract", "order"}
CONTEXT = {"vendor", "mirror", "grant", "index", "commentary", "guide"}
FOLLOWUP = {"award", "amendment", "cancelled"}
COUNTRY = COUNTRIES - {"GLOBAL", "UNKNOWN"}


PROFILES = {
    "general": (("help me choose", "which one"), ("any recommendations", "looking for"), ("tried both", "switched from")),
    "consumer": (("worth buying", "which one"), ("would you buy again", "returned because"), ("does it fit", "alternative to")),
    "software": (("switching from", "migrating to"), ("looking for", "alternative"), ("missing feature", "trial limits")),
    "service": (("looking for", "recommend a"), ("estimate", "included in the quote"), ("availability", "booking")),
    "reader": (("what should I read", "which book"), ("reading order", "similar to"), ("sample chapter", "which edition")),
    "learning": (("stuck on", "prerequisites"), ("how do I", "where to start"), ("course recommendations", "practice exercises")),
}
ZH_PROFILES = {
    "general": (("怎么选","求推荐"),("有没有人用过","想找"),("选错","替代")),
    "consumer": (("想买","选哪个"),("退货原因","回购"),("适合我吗","替代款")),
    "software": (("迁移","替换"),("求推荐","替代品"),("试用限制","缺少功能")),
    "service": (("找人","求推荐"),("费用包含","报价明细"),("预约","档期")),
    "reader": (("先读哪本","求书"),("阅读顺序","类似小说"),("试读","版本区别")),
    "learning": (("学不会","先修"),("从哪开始","卡在"),("课程推荐","练习题")),
}
DECISION_LANES = ("question","alternatives","experience")


def public_phrase(text):
    """Only anonymized terms can enter the public-search queue."""
    return (
        isinstance(text, str)
        and bool(text.strip())
        and not re.search(r"[@:/<>\x00-\x1f]|(?:\d[ .()+-]*){9,}|www\.", text, re.I)
    )


def external_url(value, site):
    url = urlsplit(value)
    host = (url.hostname or "").rstrip(".")
    sensitive = r"(?:^|[_-])(?:token|secret|password|key|signature|email|phone|auth|session|credential)$"
    return (
        url.scheme in ("https", "http")
        and host
        and url.username is None
        and not within(host, site)
        and not re.search(r"[\s\\<>@\x00-\x1f]", value)
        and not re.search(r"[@\x00-\x1f]", unquote(value))
        and not any(
            re.search(sensitive, key, re.I) or key.lower() in ("apikey", "accesstoken")
            for part in (url.query, url.fragment)
            for key, _ in parse_qsl(part, keep_blank_values=True)
        )
    )


def searches(term, as_of, languages, segment="general", custom=None):
    if not public_phrase(term) or '"' in term:
        return []
    day = date.fromisoformat(as_of)
    rows = []
    for days in (30, 90):
        bounds = f"after:{day-timedelta(days=days)} before:{day+timedelta(days=1)}"
        for language in dict.fromkeys(languages):
            if custom and language in custom:
                terms = custom[language]
                if not isinstance(terms, dict) or not terms or not all(
                        public_phrase(s)
                        for s in terms.values()):
                    raise ValueError("Only public search phrases are allowed")
            elif segment == "business":
                terms = dict(zip(("notice","question","specification"),CHANNELS[language]))
            elif language in ("en","zh"):
                templates = ZH_PROFILES if language=="zh" else PROFILES
                terms = {lane:f'"{a}" OR "{b}"' for lane,(a,b) in zip(DECISION_LANES, templates[segment])}
            else:
                # Never insert English prompts or tender phrases into a
                # different language's consumer or reader searches.
                terms = {"question":CHANNELS[language][1]}
            for lane, phrase in terms.items():
                rows.append(dict(days=days, language=language, channel=lane,
                                 search=f'"{term}" ({phrase}) {bounds}'))
    return rows


def nonempty(row, key):
    return isinstance(row.get(key), str) and bool(row[key].strip())


def normal(text):
    return " ".join(text.split()).casefold()


def assess(row, site, day, markets, tasks):
    reasons = []
    if row.get("public",True) is not True:
        reasons.append("not_public")
    if row["kind"] not in PRIMARY:
        reasons.append("same_event_update" if row["kind"] in FOLLOWUP else "context_only")
    if row.get("access") != "original" or row.get("verified") is not True:
        reasons.append("original_unverified")
    if row.get("match") != "direct":
        reasons.append("adjacent_or_unclear")
    if row["kind"] in {"rfq","contract","order"} and not nonempty(row,"event"):
        reasons.append("missing_project")
    if row.get("kind") in {"switch","review"} and not nonempty(row,"decision_context"):
        reasons.append("context_unconfirmed")
    if row.get("task") not in tasks or row.get("site", site) != site:
        reasons.append("wrong_task_or_site")
    if not row.get("country") or row["country"]=="UNKNOWN":
        reasons.append("check_market")
    elif row["country"] not in markets:
        reasons.append("other_market")
    for field in ("text", "locator"):
        if not nonempty(row,field):
            reasons.append("missing_"+field)
    if not external_url(row.get("url") or "",site):
        reasons.append("invalid_external_source")
    issued = date.fromisoformat(row["date"]) if row.get("date") else None
    checked = date.fromisoformat(row["checked"]) if row.get("checked") else None
    days = (day-issued).days if issued else None
    if days is None or not 0 <= days < 90:
        reasons.append("undated" if days is None else "future" if days < 0 else "historical")
    if not checked or (issued and checked < issued) or not 0 <= (day-checked).days < 30:
        reasons.append("recheck_original")
    deadline = date.fromisoformat(row["deadline"]) if row.get("deadline") else None
    if deadline and issued and deadline < issued and row["kind"] == "rfq":
        reasons.append("invalid_deadline")
    # A past closing date is evidence of a need, never a current sales lead.
    state = ("signed" if row["kind"] in {"contract","order"} else
             "past_deadline" if deadline and deadline < day else "not_checked")
    return dict(id=row["id"], days=days, status=state, limits=reasons)


def group_records(rows):
    """Resolve transitive aliases across notice IDs, mirrored URLs and copy."""
    parent = {}
    def root(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k
    for r in rows:
        node = ("id",r["id"])
        parent[node] = node
        tokens = [("record",normal(r["id"]))]
        for key in ("event","lineage","text"):
            if nonempty(r,key):
                tokens.append(("event" if key=="lineage" else key, normal(r[key])))
        if nonempty(r,"lineage"):
            tokens.append(("record",normal(r["lineage"])))
        if r.get("url"):
            tokens.append(("url",source_ref(r["url"])))
        for token in tokens:
            parent.setdefault(token,node)
            parent[root(token)] = root(node)
    result = defaultdict(list)
    for r in rows:
        result[root(("id",r["id"]))].append(r)
    return result.values()


def screening(topic, rows, recent):
    by_country = defaultdict(list)
    for r in rows:
        by_country[r["country"]].append(r["id"])
    repeat = any(len(ids) >= 2 for ids in by_country.values())
    coverage = topic.get("coverage","unknown")
    if coverage in ("scheduled","rejected","complete","excluded"):
        route = "exclude" if coverage=="excluded" else "hold"
    elif not nonempty(topic,"inventory") or not rows:
        route = "verify"
    elif coverage == "partial":
        route = "review_section"
    elif coverage != "gap" or not all(nonempty(topic,k) for k in ("difference","deliverable")):
        route = "verify"
    elif repeat:
        route = "investigate_article"
    elif len(rows)>=2:
        route = "cross_market_review"
    else:
        route = "verify"
    return dict(
        task=topic["task"],
        need=topic["need"],
        route=route,
        markets=dict(by_country),
        events=len(rows),
        last_30=sum(r["id"] in recent for r in rows),
        latest=max((r["date"] for r in rows), default=None),
    )


def checked_domains(values):
    if not isinstance(values, list) or any(
        not isinstance(v, str)
        or len(v) > 253
        or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", v, re.I)
        for v in values
    ):
        raise ValueError("Expected public hostnames")
    return sorted({v.lower().removeprefix("www.") for v in values})


def within(host, domain):
    return host == domain or host.endswith("." + domain)


def host_of(row):
    return (urlsplit(row.get("url", "")).hostname or "").rstrip(".").removeprefix("www.")


def comparison(topic, references, site, day, excluded, evidence, target=None):
    """Only an explicit reviewed omission counts. Missing proof stays unknown."""
    criteria = topic.get("criteria", [])
    if (
        not isinstance(criteria, list)
        or len(criteria) != len(set(criteria))
        or any(not isinstance(key, str) or not key.strip() for key in criteria)
    ):
        raise ValueError("Invalid comparison criteria")
    matrix = {key: dict(covered=[], missing=[]) for key in criteria}
    reviewed = {}
    origins = {source_ref(r["url"]) for r in evidence}
    # A localized competitor page proves supply even when no local question was found.
    countries = {target} if target else {r["country"] for r in evidence if r.get("country") not in (None, "UNKNOWN")}
    for row in references:
        if (
            row.get("task") != topic["task"]
            or row.get("verified") is not True
            or row.get("access") != "original"
            or row.get("site", site) != site
            or not all(nonempty(row, k) for k in ("locator", "proof", "url", "checked"))
        ):
            continue
        host = host_of(row)
        if (
            not external_url(row["url"], site)
            or any(within(host, h) for h in excluded)
            or row.get("public",True) is not True
            or row.get("revoked")
            or row.get("match", "direct") != "direct"
            or source_ref(row["url"]) in origins
            or (row.get("country") not in (None, "UNKNOWN") and countries != {row["country"]})
            or not 0 <= (day - date.fromisoformat(row["checked"])).days < 90
        ):
            continue
        covers, missing = row.get("covers", []), row.get("missing", [])
        if (
            not isinstance(covers, list)
            or not isinstance(missing, list)
            or set(covers) & set(missing)
            or not set(covers + missing) <= set(criteria)
        ):
            raise ValueError("Inconsistent answer coverage")
        key = source_ref(row["url"])
        if key in reviewed:
            if reviewed[key] != (covers, missing):
                raise ValueError("Conflicting checks on one URL")
            continue
        reviewed[key] = (covers, missing)
        for step, cells in matrix.items():
            if step in covers:
                cells["covered"].append(row["url"])
            elif step in missing:
                cells["missing"].append(row["url"])
    gaps = [k for k, v in matrix.items() if v["missing"] and not v["covered"]]
    return matrix, gaps, len(reviewed)


def plan_trial(topic, evidence, references, site, day, excluded, target=None):
    """Prioritize a reversible editorial experiment, never infer publication rights."""
    matrix, gaps, checked = comparison(topic, references, site, day, excluded, evidence, target)
    # Source owners are explicitly checked by the researcher. A new subdomain,
    # link parameter, channel tag or mirror does not confer independence.
    owners, channels, buckets = set(), set(), defaultdict(set)
    for row in evidence:
        channel = row.get("channel")
        if nonempty(row, "channel"):
            channels.add(normal(channel))
        if not nonempty(row, "publisher"):
            continue
        owner = normal(row["publisher"])
        if not within(host_of(row), owner) or "." not in owner:
            continue
        owners.add(owner)
        scope = (
            "general"
            if topic.get("location_independent") is True and row["kind"] in PUBLIC
            else row["country"]
        )
        buckets[scope].add(owner)

    def separate_hosts(hosts):
        # Conservative lower bound without a public suffix or ownership database.
        # Different publishers under a shared suffix can therefore be undercounted.
        return len({tuple(host.split(".")[-2:]) for host in hosts})

    independent = max((separate_hosts(group) for group in buckets.values()), default=0)
    coverage = topic.get("coverage")
    history = topic.get("history")
    if coverage == "excluded" or topic.get("applicable") is False:
        action = "exclude"
    elif coverage in ("complete", "scheduled", "rejected") or history in (
        "rejected",
        "active",
        "scheduled",
    ):
        action = "hold"
    elif coverage not in ("partial", "gap") or not nonempty(topic, "inventory") or history != "clear":
        action = "check_inventory"
    elif not evidence:
        action = "seek_evidence"
    elif coverage == "partial":
        action = "extend"
    elif topic.get("format") != "article":
        action = "route_existing"
    elif (
        not matrix
        or not checked
        or any(not cell["covered"] and not cell["missing"] for cell in matrix.values())
    ):
        action = "check_answers"
    elif not gaps:
        action = "differentiate"
    elif not all(nonempty(topic, k) for k in ("asset_plan", "deliverable", "difference", "next_step")):
        action = "plan_material"
    elif independent >= 2:
        action = "draft_pilot"
    else:
        action = "build_sample"
    return dict(
        action=action,
        events=len(evidence),
        event_ids=[r["id"] for r in evidence],
        last_30=sum((day - date.fromisoformat(r["date"])).days < 30 for r in evidence),
        channels=sorted(channels),
        publishers=sorted(owners),
        independent_publishers=independent,
        same_scope_corroboration=independent >= 2,
        checked_answers=checked,
        criteria=matrix,
        gaps=gaps,
        publication_authorized=False,
    )


def transfer(row, site):
    return dict(
        id=row["id"],
        kind="public" if row["kind"] in PUBLIC else "procurement",
        origin="external",
        access="original",
        verified=True,
        reference=row["url"],
        lineage=row.get("event") or row.get("lineage") or row["id"],
        task=row["task"],
        site=site,
        country=row.get("country") or "UNKNOWN",
        date=row["date"],
        checked=row["checked"],
        text=row["text"],
        locator=row["locator"],
        **{k: row[k] for k in ("country_basis","country_proof") if k in row},
    )


def audit(data):
    day = date.fromisoformat(data["as_of"])
    site = data["site"].lower().strip(".").removeprefix("www.")
    target = data.get("target_market")
    if "target_market" in data and target not in COUNTRY:
        raise ValueError("Target market must be one ISO country")
    markets = {target} if target else set(data.get("markets", []))
    if not site or not markets <= COUNTRY or re.search(r"[\s/:@]",site):
        raise ValueError("Provide a host and explicit country codes")
    rows, topics = data["records"], data["topics"]
    keys = {t["task"] for t in topics}
    if (not keys or len(keys)!=len(topics) or len({r["id"] for r in rows})!=len(rows)
            or any(r["kind"] not in PRIMARY | FOLLOWUP | CONTEXT or not nonempty(r,"id") for r in rows)
            or any(not nonempty(t,"task") or not nonempty(t,"need") for t in topics)):
        raise ValueError("Check IDs and types")
    logs = {r["id"]:assess(r,site,day,markets,keys) for r in rows}
    if target:
        for r in rows:
            if r.get("country") == target and not local_proof(r,target):
                logs[r["id"]]["limits"].append("unproven_market")
    excluded = checked_domains(data.get("exclude_domains",[]))
    for r in rows:
        if any(within(host_of(r),h) for h in excluded):
            logs[r["id"]]["limits"].append("excluded_source")
    accepted, unlocated = [], []
    for group in group_records(rows):
        originals = [r for r in group if r["kind"] in PRIMARY and r.get("access")=="original"
                     and r.get("verified") is True and r.get("site",site)==site]
        reason = None
        if any((r.get("revoked") or r["kind"]=="cancelled") and r.get("verified") is True
               and r.get("access")=="original" for r in group):
            reason = "withdrawn"
        elif any(len({normal(r.get(k) or "") for r in originals})>1 for k in ("country","task")):
            reason = "scope_conflict"
        # Keep the first issue date. Republishing or winning an old tender
        # cannot turn it into a new demand event.
        if not originals:
            continue
        first = min(originals,key=lambda r:(r.get("date") or "",r["id"]))
        for r in group:
            log=logs[r["id"]]
            log["canonical"]=first["id"]
            if reason:
                log["limits"].append(reason)
            elif r["id"]!=first["id"]:
                log["limits"].append("duplicate")
        if logs[first["id"]]["limits"]==["check_market"]:
            unlocated.append(first["id"])
        if not logs[first["id"]]["limits"]:
            accepted.append(first)
    recent={r["id"] for r in accepted if logs[r["id"]]["days"] < 30}
    candidates, universal = [], []
    references = data.get("alternatives",[])
    if target:
        references = [r for r in references if r.get("country")==target and nonempty(r,"market_proof")]
    for topic in topics:
        key = topic["task"]
        result = screening(topic,[r for r in accepted if r["task"]==key],recent)
        result["unlocated"] = [r["id"] for r in rows if r.get("task")==key and r["id"] in unlocated]
        # Universal reader tasks can be investigated without any location.
        # They never become country-specific evidence in the scoring layer.
        general = [r for r in rows if r["id"] in result["unlocated"] and r["kind"] in PUBLIC]
        if (not target and topic.get("location_independent") is True and result["route"]=="verify"
                and len(general)>=2 and topic.get("coverage")=="gap"
                and all(nonempty(topic,k) for k in ("inventory","difference","deliverable"))):
            result["route"]="review_general_topic"
        general = general if not target and topic.get("location_independent") is True else []
        universal.extend(general)
        matches = [r for r in accepted if r["task"] == key] + general
        result["plan"] = plan_trial(topic,matches,references,site,day,excluded,target)
        if result["plan"]["action"] in ("exclude","hold"):
            result["route"] = result["plan"]["action"]
        candidates.append(result)
    order = ["investigate_article","cross_market_review","review_general_topic","review_section","verify","hold","exclude"]
    candidates.sort(key=lambda r:(order.index(r["route"]),-r["last_30"],-r["events"],r["task"]))
    evidence = [transfer(r,site) for r in accepted]
    return dict(as_of=str(day),since=str(day-timedelta(days=89)),since_30=str(day-timedelta(days=29)),
                recent_events=len(accepted),last_30=len(recent),
                unlocated=unlocated, records=list(logs.values()), topics=candidates,evidence=evidence,
                general_evidence=[transfer(r,site) for r in universal])


def main():
    p=argparse.ArgumentParser(description=__doc__)
    source=p.add_mutually_exclusive_group(required=True)
    source.add_argument("input",nargs="?",help="evidence ledger JSON, or - for stdin")
    source.add_argument("--seed",help="public product name for a search plan")
    p.add_argument("--languages",default="en",help="comma separated search languages")
    p.add_argument("--as-of",default=date.today().isoformat())
    p.add_argument("--profile",choices=["business",*PROFILES],default="general")
    p.add_argument("--reader",action="store_true",help="short for --profile reader")
    args=p.parse_args()
    try:
        if args.seed:
            result=searches(args.seed,args.as_of,args.languages.split(","),"reader" if args.reader else args.profile)
        else:
            data=json.loads(sys.stdin.read() if args.input=="-" else Path(args.input).read_text(encoding="utf-8-sig"))
            if "searches" in data:
                result=[probe for task in data["searches"] if task.get("public") is True
                        for probe in searches(task["term"],data["as_of"],[task["language"]],
                                              task.get("profile","general"),task.get("custom"))]
            else:
                result=audit(data)
        print(json.dumps(result,ensure_ascii=False,indent=2))
    except (ValueError,TypeError,AttributeError,KeyError,IndexError,OSError):
        p.error("请核对公开词根、市场、事件、来源、日期和任务编号。")


if __name__ == "__main__":
    main()

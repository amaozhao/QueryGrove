"""Validate local editorial evidence. No fetching, publishing or writing state."""
import argparse
from collections import Counter, defaultdict
from datetime import date
import json
from pathlib import Path
import re
import sys
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlsplit


FIELDS = {
    "S01": "question comparison", "S02": "sources answer", "S03": "topic wording",
    "S04": "title description", "S05": "slug", "S06": "heading outline",
    "S07": "context", "S08": "sources", "S09": "media alt placement",
    "S10": "social author_date", "S11": "body fields", "S12": "head render",
    "S13": "state", "S14": "http robots", "S15": "canonical", "S16": "discovery",
    "S17": "schema",
}
STAGES = {"local": 10, "draft": 13, "published": 17}
PRIVATE = {"preview", "preview_id", "preview_nonce", "token", "access_token",
           "password", "nonce", "_wpnonce", "key", "signature", "session", "auth"}


def evidence(value):
    return (isinstance(value, str) and value.strip().casefold() not in
            {"", "pass", "true", "yes", "ok", "good", "looks good", "通过", "已通过", "已核实",
             "是", "100", "100分", "n/a", "—", "待确认", "无权限", "无法访问", "正常", "无问题"})


def object_id(value):
    if type(value) is int and value > 0:
        return str(value)
    if isinstance(value, str) and re.fullmatch(r"[\w.-]{1,128}", value) and value != "0":
        return value
    return None


def absolute(value):
    """Return a normalised HTTP(S) identity, retaining meaningful query parameters."""
    if not isinstance(value, str) or re.search(r"[\s\\<>]",value):
        return None
    try:
        url = urlsplit(value)
        if url.scheme not in ("http","https") or not url.hostname or url.username is not None:
            return None
        path = unquote(url.path or "/")
        if ("\\" in path or ".." in path.split("/") or
                re.search(r"/(?:wp-admin|wp-login\.php|wp-json|admin|preview)(?:/|$)",path,re.I)):
            return None
        params = parse_qsl(url.query,keep_blank_values=True)
        if any(k.lower() in PRIVATE for k,_ in params):
            return None
        query = urlencode(sorted((k,v) for k,v in params if not k.lower().startswith("utm_")
                                 and k.lower() not in ("gclid","fbclid")))
        origin = (url.scheme, url.hostname, url.port or (443 if url.scheme=="https" else 80))
        return origin, path.rstrip("/") or "/", query, unquote(url.fragment)
    except ValueError:
        return None


def belongs(target, site):
    return bool(target and site and target[0]==site[0] and
                (site[1]=="/" or target[1]==site[1] or target[1].startswith(site[1]+"/")))


def rule_status(item, rule):
    """Check evidence shape and layer before allowing an applicable pass."""
    stage = item["stage"]
    number = int(rule[1:])
    check = item.get("checks",{}).get(rule,{})
    state, proof = check.get("status"), check.get("evidence",{})
    if state == "fix":
        return "fix"
    if number > STAGES[stage]:
        return "pending" if number >= 14 else "unknown"
    layer = check.get("layer","source")
    required = ("source" if number <= 10 else "saved" if rule in ("S11","S13")
                else "preview" if rule=="S12" and stage=="draft" else "public")
    if layer != required or check.get("revision",item["revision"]) != item["revision"]:
        return "unknown"
    if state == "na" and evidence(check.get("reason")):
        if rule == "S08":
            return "na"  # checked against the actual href inventory below
        images = item.get("images",{})
        if rule == "S09" and images.get("required") is False and type(images.get("count")) is int and images["count"]==0:
            return "na"
        if rule == "S17" and item.get("public",{}).get("schema") is False:
            return "na"
    if (rule=="S12" and stage=="draft" and state=="pending" and
            evidence(check.get("reason")) and evidence(proof.get("render"))):
        return "pending"
    if state!="pass" or not all(evidence(proof.get(key)) for key in FIELDS[rule].split()):
        return "unknown"
    return "pass"


def link_checks(item, site, rules):
    hrefs, links = item.get("hrefs"), item.get("links")
    def issue(rule, state):
        if rules[rule]!="fix":
            rules[rule] = state
    if (not isinstance(hrefs,list) or not isinstance(links,list)
            or Counter(hrefs)!=Counter(row.get("href") for row in links)):
        for rule in ("S07","S08"):
            issue(rule,"unknown")
        return
    for row in links:
        href = row["href"]
        expected = absolute(urljoin(item.get("url",""),href))
        final = absolute(row.get("final"))
        internal = belongs(expected,site)
        rule = "S07" if internal else "S08"
        if not expected or not final or not href or not preserves_target(expected,final,site):
            issue(rule,"fix")
            continue
        if rules[rule]=="na":
            issue(rule,"fix")
        code = row.get("http")
        if (code in (404,410) or any(row.get(k) is False for k in ("visible","matches"))
                or row.get("soft_404") is True or (expected[3] and row.get("fragment_found") is False)):
            issue(rule,"fix")
            continue
        try:
            date.fromisoformat(row.get("checked",""))
        except (TypeError,ValueError):
            issue(rule,"unknown")
        if (code!=200 or row.get("visible") is not True or row.get("soft_404") is not False
                or row.get("matches") is not True or (expected[3] and row.get("fragment_found") is not True)
                or not all(evidence(row.get(k)) for k in ("anchor","method","proof"))
                or (expected!=final and not evidence(row.get("redirect")))):
            issue(rule,"unknown")


def preserves_target(expected,final,site):
    if expected[0]==final[0] and expected[2:]==final[2:]:
        return belongs(expected,site)==belongs(final,site)
    return False


def assess(item,site,conflicts,prior):
    stage = item["stage"]
    rules = {key: rule_status(item,key) for key in FIELDS}

    def mark(rule, status="fix"):
        if rules[rule]!="fix":
            rules[rule]=status

    url = absolute(item.get("url"))
    if item.get("url") or stage=="published":
        if not belongs(url,site) or url[3]:
            mark("S05")
    if not evidence(item.get("intent")):
        mark("S01","unknown")
    if not evidence(item.get("title")):
        mark("S04","unknown")
    if rules["S09"] == "pass":
        count=item.get("images",{}).get("count")
        if type(count) is not int or count < 1:
            mark("S09","unknown")
    link_checks(item,site,rules)
    if stage!="local":
        saved = item.get("readback",{})
        if (not site or not object_id(item.get("id")) or not saved):
            mark("S11","unknown")
            mark("S13","unknown")
        else:
            if (object_id(saved.get("id"))!=object_id(item["id"]) or
                    saved.get("revision")!=item["revision"] or absolute(saved.get("site"))!=site
                    or (url and absolute(saved.get("url"))!=url)):
                mark("S11")
            expected = item.get("state",stage)
            valid = {"published","publish"} if stage=="published" else {"draft","pending","review","future","scheduled"}
            if expected not in valid or saved.get("state")!=expected:
                mark("S13")
    if stage=="published":
        public = item.get("public",{})
        if not public:
            mark("S14","unknown")
            mark("S15","unknown")
        else:
            if public.get("http")!=200 or absolute(public.get("url"))!=url:
                mark("S14","unknown" if public.get("http") in (None,401,403,429) else "fix")
            for key,expected in (("anonymous",True),("visible",True),("indexable",True),("soft_404",False)):
                if public.get(key) is not expected:
                    mark("S14","unknown" if key not in public else "fix")
            canonical = absolute(public.get("canonical"))
            preferred = absolute(item.get("canonical_target")) if evidence(item.get("canonical_reason")) else url
            if not canonical or canonical[3] or canonical!=preferred:
                mark("S15","unknown" if not public.get("canonical") else "fix")
    required = list(FIELDS)[:STAGES[stage]]
    missing = [rule for rule in required if rules[rule]=="unknown"]
    fixes = [rule for rule in rules if rules[rule]=="fix"]
    pending = [rule for rule in rules if rules[rule]=="pending"]
    uncertain = any(row.get("write") in ("uncertain","sending") for row in [item,*prior])
    complete = not (missing or fixes or uncertain or conflicts)
    resume = ("reconcile" if uncertain else "resolve_conflict" if conflicts else
              "complete" if complete else "recheck_existing" if item.get("id") or prior else "review")
    return dict(key=item["key"],stage=stage,complete=complete,rules=rules,conflicts=sorted(conflicts),
                missing=missing,fixes=fixes,pending=pending,resume=resume)


def audit(data):
    items, previous = data["items"],data.get("previous",[])
    site=absolute(data.get("site"))
    if data.get("site") is not None and (not site or site[2] or site[3]):
        raise ValueError("Site must be an absolute public URL")
    if not isinstance(items,list) or not items or not isinstance(previous,list):
        raise ValueError("Empty or invalid batch")
    owners=defaultdict(set)
    prior=defaultdict(list)
    keys=Counter()
    issues=defaultdict(set)
    for row in items + previous:
        key=row["key"]
        if not isinstance(key,str) or not re.fullmatch(r"[\w.-]{1,100}",key):
            raise ValueError("Invalid key")
        if "site" in row and (not site or absolute(row["site"])!=site):
            raise ValueError("Other site in batch")
        addr=absolute(row.get("url"))
        if row.get("url") and not belongs(addr,site):
            issues[key].add("url")
        if row.get("id") is not None and not object_id(row.get("id")):
            issues[key].add("id")
        for name,value in (("id",object_id(row.get("id"))),("url",addr),
                           ("intent"," ".join(row.get("intent","").casefold().split())),
                           ("title"," ".join(row.get("title","").casefold().split()))):
            if value:
                owners[name,value].add(key)
    for (field,_),participants in owners.items():
        if len(participants)>1:
            for key in participants:
                issues[key].add(field)
    for row in previous:
        prior[row["key"]].append(row)
    for item in items:
        key=item["key"]
        keys[key]+=1
        if keys[key]>1:
            issues[key].add("key")
        if item["stage"] not in STAGES or not evidence(item["revision"]):
            raise ValueError("Invalid stage or revision")
        for old in prior[key]:
            if old.get("revision") != item["revision"] and not all(
                    check.get("revision")==item["revision"] for check in item.get("checks",{}).values()
                    if check.get("status") in ("pass","na","pending")) and old.get("revision"):
                issues[key].add("revision")
            if old.get("id") and object_id(old["id"])!=object_id(item.get("id")):
                issues[key].add("id")
            if old.get("url") and absolute(old["url"])!=absolute(item.get("url")):
                issues[key].add("url")
    results=[assess(item,site,issues[item["key"]],prior[item["key"]]) for item in items]
    ready=sum(1 for r in results if r["complete"])
    return dict(complete=ready==len(items),total=len(items),ready=ready,items=results,
                resume=[r["key"] for r in results if not r["complete"]])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input",help="UTF-8 evidence JSON or - for stdin")
    args=parser.parse_args()
    try:
        raw=sys.stdin.read() if args.input=="-" else Path(args.input).read_text(encoding="utf-8-sig")
        result=audit(json.loads(raw))
    except (ValueError,TypeError,OSError,KeyError,AttributeError):
        parser.error("Invalid editorial record. Check site, stage, revision and evidence.")
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0 if result["complete"] else 1


if __name__=="__main__":
    sys.exit(main())

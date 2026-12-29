"""Build a cold-start keyword pool and a source-review queue, entirely offline."""
import argparse
from datetime import date, timedelta
from itertools import zip_longest
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

if __package__:
    from .gsc import dimension
    from .score import local_proof, source_ref
    from .signals import audit, checked_domains, public_phrase, searches
else:
    from gsc import dimension
    from score import local_proof, source_ref
    from signals import audit, checked_domains, public_phrase, searches

# Only use the lenses selected for this object. A probe goes to the researcher,
# never into the search-volume or demand columns of the candidate list.
LENSES = {
    "general": (("{x} common questions", "{x} examples"), ("{x}常见问题", "{x}案例")),
    "software": (("{x} alternatives", "how to migrate from {x}", "{x} free trial limits"), ("{x}替代方案", "如何从{x}迁移数据", "{x}试用限制")),
    "local": (("{x} availability", "how to book {x}"), ("{x}预约流程", "{x}服务范围")),
    "selection": (("{x} selection criteria", "{x} buying guide"), ("{x}怎么选", "{x}选购注意事项")),
    "sourcing": (("{x} supplier", "bulk {x} quote", "{x} sample order"), ("{x}供应商", "{x}批量报价", "{x}打样要求")),
    "fit": (("{x} dimensions", "{x} compatibility checklist"), ("{x}尺寸怎么量", "{x}兼容性怎么确认")),
    "kit": (("{x} kit contents", "{x} kit checklist"), ("{x}套装包含什么", "{x}配套清单")),
    "replacement": (("replacement {x}", "how to identify a replacement {x}"), ("{x}替换件", "{x}替换前怎么确认型号")),
    "reading": (("{x} books for beginners", "{x} reading order"), ("{x}入门先读哪本", "{x}阅读路线")),
    "learning": (("understanding {x}", "{x} examples"), ("{x}是什么", "{x}实例")),
    "service": (("{x} quote requirements", "how to compare {x} providers"), ("{x}报价需要什么资料", "{x}服务商怎么选")),
}
COVERAGE = {"complete":"hold", "partial":"review_section", "absent":"verify", "unknown":"verify",
            "conflict":"verify", "scheduled":"hold", "rejected":"hold", "excluded":"exclude"}
QUESTIONS = {"question","inquiry","reader"}
KINDS = QUESTIONS | {"vendor","site","standard","research","idea"}


def clean(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 500:
        raise ValueError("Expected short text")
    if re.search(r"@|https?://|\d{9,}|[\x00-\x1f]", value, re.I):
        raise ValueError("Remove identifying details and URLs from text first")
    return " ".join(value.split())


def texts(seq):
    if not isinstance(seq,list):
        raise ValueError("Expected a list")
    return [clean(s) for s in seq]


def rotate(batches):
    for round_ in zip_longest(*batches):
        for item in round_:
            if item is not None:
                yield item


def expand(root, zh, supported=True):
    x = clean(root["term"])
    lanes = []
    lenses = texts(root.get("lenses", ["general"]))
    if supported:
        for name in lenses:
            patterns = LENSES[name][int(zh)]
            if name == "kit" and re.search(r"(?:\bkits?|套装|套件)$", x, re.I):
                patterns = ("{x}包含什么", "{x}清单") if zh else ("{x} contents", "{x} checklist")
            if name == "software" and re.search(r"(?:\blicen[sc]es?|\bsubscriptions?|订阅|授权|许可证)$", x, re.I):
                patterns = ("{x}有效期", "{x}续费条件") if zh else ("{x} duration", "{x} renewal terms")
            for suffix in ("supplier", "sample order", "dimensions", "compatibility checklist",
                           "selection criteria", "buying guide", "供应商", "尺寸", "选购注意事项"):
                if x.casefold().endswith(suffix):
                    patterns = [s for s in patterns if not s.endswith(suffix)]
            lanes.append([(pattern.format(x=x), name) for pattern in patterns])
        lanes.append([(f"{x}适合{u}吗" if zh else f"{x} for {u}", "use") for u in texts(root.get("uses", []))])
        lanes.append([(f"{x}与{alt}怎么选" if zh else f"{x} vs {alt}", "compare")
                      for alt in texts(root.get("alternatives", [])) if alt.casefold() != x.casefold()])
    # Model names can denote a service tier, software release or a physical object.
    # Only fit-related research implies that dimensions would be useful.
    models = texts(root.get("models", []))
    if supported and "fit" in lenses:
        lanes.append([(f"{m}尺寸" if zh else f"{m} dimensions", "model") for m in models])
    else:
        lanes.append([(m, "model") for m in models])
    lanes.append([(q, "local_phrase") for q in texts(root.get("phrases", []))])
    return list(rotate(lanes))


def probes(root, language, day):
    if root.get("public", True) is not True:
        return []
    term = clean(root["term"])
    profiles = {"reading":"reader", "selection":"consumer", "replacement":"consumer",
                "fit":"consumer", "sourcing":"business", "local":"service"}
    result, seen = [], set()
    for lens in texts(root.get("lenses", ["general"])):
        profile = profiles.get(lens, lens if lens in {"service","software","learning"} else "general")
        for check in searches(term,day,[language],profile,root.get("custom")):
            if check["search"] in seen:
                continue
            seen.add(check["search"])
            result.append(dict(root=term,purpose=check["channel"],**check))
    return result


def records(data, scope):
    # Equivalent URLs, explicit lineages and repeated wording count once.
    # A vendor FAQ remains a comparison even if phrased as a question.
    entries, ident = {}, {}
    for row in data.get("records", []):
        key, kind, summary = clean(row["id"]), row["kind"], clean(row["summary"])
        if key in entries or kind not in KINDS or row.get("site",scope["site"]) != scope["site"]:
            raise ValueError("Invalid source")
        url = row.get("url")
        if url:
            parsed = urlsplit(url)
            if (parsed.scheme not in ("https","http") or not parsed.hostname or parsed.username is not None
                    or re.search(r"[\s\\<>]", url)):
                raise ValueError("Invalid citation")
        elif kind not in ("idea", "inquiry", "reader", "site") or not row.get("reference"):
            raise ValueError("Missing source")
        country, _ = dimension(row.get("country","UNKNOWN"),"")
        age = None
        if row.get("date"):
            age = (date.fromisoformat(scope["as_of"]) - date.fromisoformat(row["date"])).days
        reason = []
        if kind not in QUESTIONS:
            reason.append("context_only")
        if row.get("verified") is not True:
            reason.append("unverified")
        if age is None or not 0 <= age < 90:
            reason.append("undated" if age is None else "future" if age < 0 else "historical")
        if data.get("target_market") and kind in QUESTIONS and not local_proof(row,scope["country"]):
            reason.append("unproven_market")
        if country == "UNKNOWN" or country != scope["country"]:
            reason.append("check_market")
        if kind == "question" and urlsplit(url).hostname.lower().removeprefix("www.") == scope["site"].lower().removeprefix("www."):
            reason.append("own_site")
        if kind in QUESTIONS and not row.get("task"):
            reason.append("check_task")
        if row.get("revoked"):
            reason.append("revoked")
        if kind in ("inquiry","reader") and not row.get("reference"):
            reason.append("missing_reference")
        entries[key] = dict(id=key,kind=kind,url=url,reference=row.get("reference"),date=row.get("date"),
                            summary=summary,country=country,task=row.get("task"),limits=reason,
                            verified=row.get("verified") is True)
        tokens = [("id",key), ("id",clean(row.get("lineage",key))), ("text",summary.casefold())]
        if url:
            tokens.append(("url",source_ref(url)))
        if row.get("reference"):
            tokens.append(("ref",clean(row["reference"])))
        joined = {ident[t] for t in tokens if t in ident}
        first = min(joined | {key})
        if joined:
            for k,v in ident.items():
                if v in joined:
                    ident[k] = first
        for t in tokens:
            ident[t] = first
    for key,row in entries.items():
        row["lineage"] = ident["id",key]
    return entries


# These are research channels, not search traffic or endorsements of a platform.
FIELD_TERMS = {
    "en": {
        "community": 'forum OR "community discussion" OR "questions and answers"',
        "support": '"support community" OR "issue tracker" OR "troubleshooting"',
        "experience": '"my experience" OR "switched to" OR "what went wrong"',
        "alternative_answer": "guide OR documentation OR examples OR checklist",
        "counterexample": 'limitations OR incompatible OR "not supported" OR exceptions',
    },
    "zh": {
        "community": "论坛 OR 问答 OR 求助",
        "support": "社区支持 OR 问题反馈 OR 故障",
        "experience": "使用体验 OR 换用 OR 遇到问题",
        "alternative_answer": "指南 OR 文档 OR 实例 OR 清单",
        "counterexample": "限制 OR 不兼容 OR 不支持 OR 例外",
    },
    "de": {
        "community": "Forum OR Erfahrungen",
        "support": "Hilfe OR Fehler",
        "alternative_answer": "Anleitung OR Dokumentation",
        "counterexample": "Einschränkungen OR inkompatibel",
    },
    "fr": {
        "community": "forum OR témoignage",
        "support": "aide OR problème",
        "alternative_answer": "guide OR documentation",
        "counterexample": "limites OR incompatible",
    },
    "es": {
        "community": "foro OR experiencia",
        "support": "ayuda OR problema",
        "alternative_answer": "guía OR documentación",
        "counterexample": "limitaciones OR incompatibilidad",
    },
    "pt": {
        "community": "fórum OR experiência",
        "support": "ajuda OR problema",
        "alternative_answer": "guia OR documentação",
        "counterexample": "limitações OR incompatibilidade",
    },
    "pl": {
        "community": "forum OR doświadczenie",
        "support": "pomoc OR problem",
        "alternative_answer": "poradnik OR dokumentacja",
        "counterexample": "ograniczenia OR niezgodność",
    },
    "cs": {
        "community": "diskuse OR zkušenosti",
        "support": "pomoc OR chyba",
        "alternative_answer": "návod OR dokumentace",
        "counterexample": "omezení OR nekompatibilita",
    },
}
TITLE_BREAK = re.compile(
    r"[|:;!?/()，。？！、：；（）—]|\b(?:how|what|why|can|when|with|for|from|after|before|or|is|the|a|an|to|in|my|i|and|does|do|on|are|should|using)\b",
    re.I,
)


def source_terms(data, roots, language, country):
    """Extract candidate phrases from public, reviewed titles only. Never use private logs."""
    if not data.get("topics"):
        return [], None
    if country not in ("GLOBAL", "UNKNOWN"):
        if set(data.get("markets", [country])) != {country}:
            raise ValueError("The discovery market and ledger must match")
        data = dict(data, markets=[country])
    report = audit(data)
    topics = {topic["task"]: topic for topic in data["topics"]}
    eligible = {r["id"] for r in report["evidence"] + report["general_evidence"]}
    fragments = {}
    plans = {t["task"]: t["plan"] for t in report["topics"]}
    for row in data["records"]:
        if (
            row["id"] not in eligible
            or row.get("public", True) is not True
            or not row.get("public_title")
        ):
            continue
        plan = plans[row["task"]]
        if plan["action"] in ("hold", "exclude") or topics[row["task"]].get("public", True) is not True:
            continue
        root = topics[row["task"]].get("root")
        if root not in roots or roots[root].get("public", True) is not True:
            continue
        title = row["public_title"]
        if not public_phrase(title) or len(title) > 180 or re.search(r'["{}]', title):
            continue
        lang = row.get("title_language", language).split("-")[0].lower()
        # Split at clause boundaries. Keep short model/version strings intact.
        pieces = (
            TITLE_BREAK.split(title)
            if lang in ("en", "zh")
            else re.split(r"[|:;!?/()，。？！、：；（）—]", title)
        )
        for piece in pieces:
            term = " ".join(piece.strip(" .,-'").split())
            if lang == "zh":
                term = re.sub(r"^(?:如何|怎么|为什么|怎样|请问)", "", term)
            tokens = term.split()
            if not (3 <= len(term) <= 72 and any(ch.isalpha() for ch in term)):
                continue
            if not (2 <= len(tokens) <= 7 or (len(tokens) == 1 and re.search(r"[一-鿿]|\d", term))):
                continue
            if term.casefold() == root.casefold() or not public_phrase(term):
                continue
            key = (row["task"], term if any(ch.isdigit() for ch in term) else term.casefold())
            match = fragments.setdefault(
                key,
                dict(
                    term=term,
                    root=root,
                    language=lang,
                    task=row["task"],
                    refs=[],
                    publishers=plan["publishers"],
                ),
            )
            if row["id"] not in match["refs"]:
                match["refs"].append(row["id"])
    return sorted(fragments.values(), key=lambda x: (-len(x["refs"]), x["task"], x["term"])), report


def research_plan(plans, roots, language, day, excluded, mined):
    """Separate dated need-finding from undated checks for already useful answers."""
    end = date.fromisoformat(day)
    seeds = [
        dict(term=root, root=root, language=language)
        for root, settings in roots.items()
        if settings.get("public", True) is True and not settings.get("custom")
    ]
    for term in seeds + mined:
        if not public_phrase(term["term"]) or '"' in term["term"]:
            continue
        if not public_phrase(term["root"]) or '"' in term["root"]:
            continue
        root_words = re.findall(r"[\w-]+", term["root"])
        fragment = re.findall(r"[\w-]+", term["term"])
        related = set(w.casefold() for w in root_words) & set(w.casefold() for w in fragment)
        anchor = "" if related or term["language"] != language else term["root"] + " "
        for purpose, pattern in FIELD_TERMS.get(term["language"], {}).items():
            timed = purpose not in ("counterexample", "alternative_answer")
            for days in (30, 90) if timed else (None,):
                bounds = (
                    f" after:{end - timedelta(days=days)} before:{end + timedelta(days=1)}"
                    if days
                    else ""
                )
                avoid = set(excluded)
                if timed:
                    avoid.update(term.get("publishers", []))
                filter_sites = "".join(" -site:" + h for h in sorted(avoid))
                if term.get("refs") and purpose == "community":
                    # Relax an over-specific phrase while retaining its immediate subject.
                    broad = (
                        " ".join(dict.fromkeys(root_words + fragment))
                        if term["language"] == language
                        else " ".join(fragment)
                    )
                    plans.append(
                        dict(
                            root=term["root"],
                            language=term["language"],
                            days=days,
                            channel=purpose,
                            purpose="broaden",
                            refs=term["refs"],
                            search=f"{broad} ({pattern}){bounds}{filter_sites}",
                        )
                    )
                plans.append(
                    dict(
                        root=term["root"],
                        language=term["language"],
                        days=days,
                        channel=purpose,
                        purpose=purpose,
                        refs=term.get("refs", []),
                        search=f'{anchor}"{term["term"]}" ({pattern}){bounds}{filter_sites}',
                    )
                )
    suffix = "".join(" -site:" + host for host in excluded)
    unique = {}
    for probe in plans:
        if "refs" not in probe:
            probe["search"] += suffix
        unique.setdefault((probe["language"], probe["search"]), probe)
    return sorted(unique.values(), key=lambda row: row["days"] or 100)


def discover(data, limit=300, offset=0):
    if type(limit) is not int or not 1 <= limit <= 300 or type(offset) is not int or offset < 0:
        raise ValueError("Invalid pagination")
    day = date.fromisoformat(data["as_of"])
    country,device = dimension(data.get("country","UNKNOWN"),data.get("device","UNKNOWN"))
    if "target_market" in data:
        if country != "UNKNOWN" and country != data["target_market"]:
            raise ValueError("Conflicting discovery country")
        country,device = dimension(data["target_market"],device)
        if country in ("UNKNOWN","GLOBAL") or country!=data["target_market"]:
            raise ValueError("Expected a single market")
        data=dict(data,markets=[country])
    lang = clean(data.get("language","en"))
    language = lang.split("-")[0].lower()
    zh = language == "zh"
    scope = dict(site=clean(data.get("site","UNKNOWN")),country=country,device=device,language=lang,as_of=str(day))
    # The signals ledger includes public events and a different provenance format.
    # Keep optional seed citations separate from those reviewed records.
    source_data = dict(data,records=data.get("seed_sources",[])) if data.get("topics") else data
    sources = records(source_data, scope)
    roots, plans, lanes, tasks, candidates = {}, [], [], [], {}
    def add(query, root, method, task=None, refs=None):
        # Keep punctuation, compatibility characters and model case.
        key = query if any(ch.isdigit() for ch in query) else query.casefold()
        item = candidates.setdefault(key, dict(query=query,paths=[],verified_demand=False))
        path = dict(root=root,method=method,task=task,references=refs or [])
        if path not in item["paths"]:
            item["paths"].append(path)
    for root in data["roots"]:
        term = clean(root["term"])
        if term in roots or root.get("site",scope["site"]) != scope["site"]:
            raise ValueError("Repeated or foreign root")
        roots[term] = root
        refs = texts(root.get("refs",[]))
        if not set(refs) <= sources.keys():
            raise ValueError("Unknown root source")
        add(term,term,"seed",refs=refs)
        plans.extend(probes(root, language, str(day)))
        lanes.append([(word,term,method,None,refs) for word,method in expand(root,zh,language in ("zh","en"))])
    if not roots:
        raise ValueError("Need at least one seed")
    mined, report = source_terms(data,roots,language,country)
    plans = research_plan(plans,roots,language,str(day),checked_domains(data.get("exclude_domains",[])),mined)
    for item in mined:
        add(item["term"], item["root"],"public_fragment",item["task"],item["refs"])
    used = set()
    for task in data.get("tasks",[]):
        root, key = clean(task["root"]), clean(task["task"])
        refs = list(dict.fromkeys(texts(task.get("refs",[]))))
        phrases = texts(task["queries"])
        if key in used or root not in roots or not phrases or not set(refs) <= sources.keys():
            raise ValueError("Check task ID, root, candidates and evidence")
        used.add(key)
        rows = [sources[k] for k in refs]
        questions = [r for r in rows if r["kind"] in QUESTIONS and r["task"] in (None,key)
                     and not {"revoked","future","own_site"}.intersection(r["limits"])]
        current = {r["lineage"] for r in questions if not r["limits"] and r.get("task") == key}
        coverage = task.get("coverage","unknown")
        proof = task.get("proof")
        if coverage in ("complete","partial","absent") and not proof:
            coverage = "unknown"
        route = COVERAGE[coverage]
        if coverage == "absent" and current:
            route = "review_article"  # still needs the separate article checks
        tasks.append(dict(task=key,root=root,need=clean(task["need"]),references=refs,
                          question_count=len({r["lineage"] for r in questions}),current_questions=len(current),
                          coverage=coverage,proof=proof,route=route,next=clean(task["next"])))
        for phrase in phrases:
            add(phrase,root,"editorial",key,refs)
    # Reviewed questions and seed terms are retained even at the generation limit.
    retained = len(candidates)
    for args in rotate([lane[:30] for lane in lanes]):
        add(*args)
    items = list(candidates.values())
    generated = items[retained:]
    selected = generated[offset:offset+limit]
    # Select a small, diverse first pass. The complete 30/90-day plan stays available.
    lanes_by_root = {}
    for probe in plans:
        if probe.get("refs") and probe["days"]==30:
            lanes_by_root.setdefault(probe["root"],[]).append(probe)
    followups = list(rotate(list(lanes_by_root.values())))[:12]
    return dict(scope=scope,probes=plans,mined=mined,followups=followups,fieldwork=report,
                sources=list(sources.values()),tasks=tasks,
                candidates=(items[:retained] if offset == 0 else [])+selected,
                retained=retained,generated_total=len(generated),
                over_root_limit=sum(max(0,len(lane)-30) for lane in lanes),
                next_offset=offset+limit if offset+limit < len(generated) else None)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("input",nargs="?",help="Local brief JSON, or - for stdin")
    p.add_argument("--seed",action="append",help="One public topic per option")
    p.add_argument("--language",default="en")
    p.add_argument("--lens",action="append",choices=sorted(LENSES))
    p.add_argument("--limit",type=int,default=300)
    p.add_argument("--offset",type=int,default=0)
    args=p.parse_args()
    try:
        if bool(args.input) == bool(args.seed):
            raise ValueError("Choose input or seeds")
        if args.seed:
            data=dict(as_of=date.today().isoformat(),language=args.language,
                      roots=[dict(term=s,lenses=args.lens or ["general"]) for s in args.seed])
        else:
            raw = sys.stdin.read() if args.input == "-" else Path(args.input).read_text(encoding="utf-8-sig")
            data=json.loads(raw)
        print(json.dumps(discover(data,args.limit,args.offset),ensure_ascii=False,indent=2))
    except (OSError,KeyError,ValueError,TypeError,AttributeError,IndexError):
        p.error("检查站点、词根、语言、来源编号、范围和日期。输入只用已脱敏短文本。")


if __name__=="__main__":
    main()

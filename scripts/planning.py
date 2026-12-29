"""Preview one editor's weekly capacity. Does not create assignments or publish."""
from collections import defaultdict
from datetime import date,timedelta
from fractions import Fraction
import json
from pathlib import Path
import sys
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MINUTES={"section":30,"refresh":60,"article":150,"category":90,"product":90,
         "consolidate":60,"landing":90,"feature":90,"service":90}
EDIT={"refresh","section","consolidate"}


def number(value, low=1, high=None):
    if type(value) is not int or value < low or (high is not None and value > high):
        raise ValueError("Check minutes, weights and scores")
    return value


def unique(rows):
    found={}
    for row in rows:
        key=row["id"]
        if not isinstance(key,str) or not key.strip() or (key in found and row!=found[key]):
            raise ValueError("Each task needs one consistent ID for this editor and week")
        found[key]=row
    return list(found.values())


def target(row):
    raw=row.get("target","")
    if not raw or not row.get("site") or any(c.isspace() or c=="\\" for c in raw):
        return None
    url=urlsplit(raw)
    if url.scheme or url.netloc:
        if url.scheme not in ("http","https") or url.netloc.lower()!=row["site"].lower() or url.username:
            return None
    if not url.path.startswith("/") or raw.startswith("//") or ".." in url.path.split("/"):
        return None
    return row["site"].lower(),url.path+("?"+url.query if url.query else "")


def plan(data):
    monday=date.fromisoformat(data["week"])
    if monday.weekday()!=0 or not data["owner"].strip():
        raise ValueError("Provide the local Monday and one editor")
    zone=ZoneInfo(data["zone"])
    capacity=number(data.get("minutes",360),0)
    existing=unique(data.get("committed",[]))
    reserved=sum(number(r.get("minutes")) for r in existing if r.get("status") not in ("skipped","cancelled"))
    taken={i for r in existing for i in [r["id"],*r.get("items",[])]}
    urls={target(r) for r in existing if r.get("status") not in ("skipped","cancelled")}
    left=capacity-reserved
    result=dict(week=str(monday),through=str(monday+timedelta(days=6)),zone=zone.key,owner=data["owner"],
                minutes=capacity,committed=reserved,overbooked=max(0,-left),selected=[],deferred=[],preview=True)
    def defer(rows,reason):
        result["deferred"].extend(dict(id=r["id"],reason=reason) for r in rows)

    groups=defaultdict(list)
    for row in unique(data["candidates"]):
        action=row.get("decision")
        page=target(row)
        if row["id"] in taken or row.get("status") in ("skipped","cancelled","done","planned","working"):
            defer([row],"already_handled")
        elif row.get("locked") or row.get("needs_review") or row.get("dependencies_pending"):
            defer([row],"locked_or_pending")
        elif action not in MINUTES or row.get("accepted") is not True or not row.get("brief"):
            defer([row],"needs_approved_brief")
        elif action=="article" and row.get("article_checks",{}).get("status")!="eligible":
            defer([row],"article_not_verified")
        elif not page or page in urls:
            defer([row],"check_target")
        elif row.get("topicScore") is None or row.get("priority") is None or number(row["priority"],0,100)<55:
            defer([row],"unqualified")
        elif row["priority"]<75 and data.get("include_reserve") is not True:
            defer([row],"reserve")
        else:
            groups[page].append(row)
    batches=[]
    for (site,path),rows in groups.items():
        if len(rows)>1 and any(r["decision"] not in EDIT for r in rows):
            defer(rows,"path_conflict")
            continue
        cost=sum(number(r.get("minutes",MINUTES[r["decision"]])) for r in rows)
        score=max(number(r["topicScore"],0,100) for r in rows)
        due=min((date.fromisoformat(r["deadline"]) for r in rows if r.get("deadline")),default=date.max)
        ids=sorted(r["id"] for r in rows)
        rank=(due,-Fraction(score,cost),-score,ids[0])
        site_rank=(-number(rows[0].get("weight",1)),date.fromisoformat(rows[0].get("last_selected") or "0001-01-01"),site)
        bundle=dict(id=ids[0],site=site,target=path,minutes=cost,items=ids,briefs=[r["brief"] for r in rows])
        batches.append((min(r["priority"] for r in rows)<75,site_rank,rank,bundle,rows))
    # A first round gives each site a fitting task before the remaining
    # tasks compete for time. Lower-priority work can only use spare time.
    for reserve in (False,True):
        todo=[b for b in batches if b[0]==reserve]
        picked=set()
        for mode in ("rotation","fill"):
            for _,site_rank,rank,bundle,rows in sorted(todo,key=lambda x:(x[1],x[2]) if mode=="rotation" else x[2]):
                if mode=="rotation" and bundle["site"] in picked:
                    continue
                todo.remove((reserve,site_rank,rank,bundle,rows))
                if bundle["minutes"]>left:
                    defer(rows,"capacity")
                    continue
                left-=bundle["minutes"]
                picked.add(bundle["site"])
                result["selected"].append(bundle)
    result.update(remaining=max(0,left),added=capacity-reserved-left)
    return result


if __name__=="__main__":
    try:
        raw=sys.stdin.read() if sys.argv[1]=="-" else Path(sys.argv[1]).read_text(encoding="utf-8-sig")
        print(json.dumps(plan(json.loads(raw)),ensure_ascii=False,indent=2))
    except (ValueError,TypeError,OSError,AttributeError,KeyError,IndexError,ZoneInfoNotFoundError):
        sys.exit("检查周一日期、时区、工时、ID 和输入格式。")

"""Offline page impact review. Requires confirmed public changes, never touches a CMS."""

import argparse
from datetime import date, datetime, timedelta
import json
from math import isfinite
from pathlib import Path
import re
import sys
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

if __package__:
    from .gsc import dimension, in_property, url
else:
    from gsc import dimension, in_property, url


PT = "America/Los_Angeles"
PERIODS = {"before": (-28, -1), "after": (1, 28), "followup": (29, 56)}
CHECKS = {7: "access_canonical_indexability_links", 28: "compare_if_complete", 56: "optional_followup"}


def pacific_day(value):
    """A plain date is explicitly PT. Never guess the timezone of a local timestamp."""
    if len(value) == 10:
        return date.fromisoformat(value)
    timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if timestamp.tzinfo is None:
        raise ValueError("Timezone required")
    return timestamp.astimezone(ZoneInfo(PT)).date()


def check_url(page, site, prop):
    parts = url(page)
    if (
        parts.hostname != site
        or parts.port is not None
        or parts.query
        or parts.fragment
        or not in_property(prop, page)
    ):
        raise ValueError("Expected a canonical URL in the selected property")


def checked_count(value):
    if type(value) is not int or not 0 <= value <= 2**53 - 1:
        raise ValueError("Invalid count")
    return value


def window(data, start, end, page, scope, latest):
    out = {"start": str(start), "end": str(end), "url": page}
    if latest is None or end > latest:
        return dict(out, state="pending")
    if not data:
        return dict(out, state="missing")
    if (
        any(data.get(k) != v for k, v in out.items() if k != "url")
        or data.get("page", page) != page
        or data.get("url", page) != page
        or any(data.get(k, v) != v for k, v in scope.items())
        or "UNKNOWN" in (scope["country"], scope["device"])
        or data.get("query") is not None
    ):
        return dict(out, state="scope_mismatch")
    if (
        data.get("complete") is not True
        or data.get("missing_dates")
        or data.get("partial")
        or data.get("filtered")
        or data.get("days_returned", 28) != 28
        or data.get("clicks") is None
        or data.get("impressions") is None
    ):
        return dict(out, state="incomplete")
    n, clicks = checked_count(data["impressions"]), checked_count(data["clicks"])
    if clicks > n:
        raise ValueError("Clicks exceed impressions")
    position = data.get("position")
    ranked = checked_count(data.get("ranked_impressions", n if position is not None else 0))
    if ranked > n or (
        position is not None
        and (type(position) not in (float, int) or not isfinite(position) or position < 1)
    ):
        raise ValueError("Invalid ranking")
    return dict(
        out,
        state="complete",
        metrics={
            "impressions": n,
            "clicks": clicks,
            "ctr": clicks / n if n else None,
            "position": position if ranked == n and n else None,
            "ranked_impressions": ranked,
        },
    )


def compare(before, after, low):
    result = {}
    for key in ("impressions", "clicks"):
        delta = after[key] - before[key]
        result[key + "_delta"] = delta
        result[key + "_growth_pct"] = (
            round(delta * 100 / before[key], 6) if before[key] and not low else None
        )
    result["ctr_delta_pp"] = (
        round((after["ctr"] - before["ctr"]) * 100, 6)
        if before["ctr"] is not None and after["ctr"] is not None
        else None
    )
    result["position_improvement"] = (
        round(before["position"] - after["position"], 6)
        if before["position"] and after["position"]
        else None
    )
    return result


def events_for(change, windows, scope, as_of, limits):
    """Retain verified event totals separately for each period, source and definition."""
    events = {"ga4": [], "manual": []}
    unique = {}
    for event in change.get("events", []):
        source = event["source"]
        period = windows[event["period"]]
        if (
            source not in events
            or event.get("confirmed") is not True
            or period["state"] == "not_applicable"
            or period["end"] > str(as_of)
            or any(event.get(k, period[k]) != period[k] for k in ("start", "end", "url"))
            or any(event.get(k, scope[k]) != scope[k] for k in ("country", "device", "scope", "site"))
            or source == "ga4"
            and event.get("channel") != "Organic Search"
        ):
            limits.add("event_out_of_scope")
            continue
        zone, name = event["zone"], event["name"]
        if not isinstance(name, str) or not name.strip() or not zone:
            raise ValueError("Need an event name and timezone")
        ZoneInfo(zone)
        if zone != PT:
            limits.add("event_timezone_differs")
        key = (source, event["period"], name, zone)
        value = checked_count(event["count"])
        if key in unique:
            if value != unique[key]:
                raise ValueError("Conflicting event totals")
            continue
        unique[key] = value
        events[source].append(dict(period=event["period"], name=name, zone=zone, count=value))
        limits.add("events_not_keyword_attribution")
    return events


def analyze(data):
    site = data["site"].lower()
    prop = data.get("property", "sc-domain:" + site)
    # Validate even for a draft-only ledger, before returning the scope.
    check_url("https://" + site + "/", site, "sc-domain:" + site)
    if not prop.startswith("sc-domain:") and url(prop).hostname != site:
        raise ValueError("Property host mismatch")
    if not in_property(prop, "https://" + site + "/") and prop.startswith("sc-domain:"):
        raise ValueError("Property mismatch")
    today = date.fromisoformat(data["as_of"])
    latest = date.fromisoformat(data["final_through"]) if data.get("final_through") else None
    if latest and latest > today:
        raise ValueError("Future data cutoff")
    country, device = dimension(data.get("country", "UNKNOWN"), data.get("device", "UNKNOWN"))
    scope = dict(
        site=site,
        property=prop,
        country=country,
        device=device,
        zone=PT,
        grain="page",
        aggregation="byPage",
        search_type="web",
        scope=data.get("scope", "default"),
    )
    if any(data.get(k, v) != v for k, v in scope.items()):
        raise ValueError("Unsupported scope")
    records = {}
    results = []
    history = []
    for item in data["changes"]:
        key = item["id"]
        if not isinstance(key, str) or not key.strip() or key in records:
            raise ValueError("Missing or repeated change ID")
        records[key] = item
        proof = item.get("proof")
        if (
            item.get("status") != "live"
            or not item.get("url")
            or not item.get("effective_at")
            or not isinstance(proof, str)
            or not proof.strip()
        ):
            results.append(
                dict(
                    id=key,
                    status="not_confirmed",
                    reminders=[],
                    comparison=None,
                    next="confirm_public_url_version_and_time",
                )
            )
            continue
        page = item["url"]
        check_url(page, site, prop)
        kind = item.get("kind", "update")
        if kind not in ("new", "update", "migration"):
            raise ValueError("Unknown change type")
        previous = item.get("previous_url")
        if kind == "migration":
            if not previous or previous == page:
                raise ValueError("Need a distinct old URL")
            check_url(previous, site, prop)
        elif previous:
            raise ValueError("Specify a migration")
        start = pacific_day(item["effective_at"])
        if start > today:
            raise ValueError("Future publication")
        result = dict(
            id=key,
            url=page,
            kind=kind,
            previous_url=previous,
            effective_pt=str(start),
            available_after_days=None if latest is None else max(0, min(28, (latest - start).days)),
            reminders=[],
            windows={},
            comparison=None,
        )
        for n, action in CHECKS.items():
            due = start + timedelta(days=n)
            result["reminders"].append(dict(day=n, date=str(due), due=today >= due, action=action))
        for period, (a, b) in PERIODS.items():
            if period == "before" and kind == "new":
                result["windows"][period] = dict(state="not_applicable")
                continue
            target = previous if period == "before" and previous else page
            result["windows"][period] = window(
                item.get("windows", {}).get(period),
                start + timedelta(days=a),
                start + timedelta(days=b),
                target,
                scope,
                latest,
            )
        history.append((start, {page, previous} - {None}, result))
        results.append(result)

    for start, pages, result in history:
        item = records[result["id"]]
        limits = set()
        before = result["windows"]["before"].get("metrics")
        after = result["windows"]["after"].get("metrics")
        result["events"] = events_for(item, result["windows"], scope, today, limits)
        result["overlapping_changes"] = [
            other["id"]
            for day, urls, other in history
            if pages & urls and other is not result and abs((day - start).days) <= 28
        ]
        result["confounders"] = item.get("confounders", [])
        if result["overlapping_changes"] or result["confounders"]:
            limits.add("confounded")
        if result["kind"] == "migration":
            limits.add("url_changed")
        if not after or (result["kind"] == "update" and not before):
            status, action = "waiting_for_data", "check_window_coverage"
            if 7 <= (today - start).days < 28:
                action = CHECKS[7]
        elif result["kind"] == "new":
            status, action = "new_page", "observe_without_baseline"
        elif result["kind"] == "migration":
            status, action = "migration", "review_url_history_separately"
        else:
            low = min(before["impressions"], after["impressions"]) < 100
            result["comparison"] = compare(before, after, low)
            status, action = "comparable", "review_goal"
            if low:
                status, action = "low_sample", "keep_observing"
                limits.add("low_sample")
            elif after["clicks"] > before["clicks"] and not any(
                event["period"] == "after" for rows in result["events"].values() for event in rows
            ):
                action = "check_event_collection_and_next_step"
            elif after["impressions"] > before["impressions"] and after["clicks"] <= before["clicks"]:
                action = "check_query_mix_and_title"
            if result["comparison"]["position_improvement"] is None:
                limits.add("ranking_coverage")
            if "confounded" in limits:
                action = "review_other_changes"
        result.update(status=status, limits=sorted(limits), next=action)
    return {
        "as_of": str(today),
        "final_through": data.get("final_through"),
        "scope": scope,
        "results": results,
    }


TRACKING = {"utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term",
            "utm_id", "gclid", "fbclid", "msclkid"}


def landing_key(raw, site, prop):
    """Use only known tracking fields. Keep meaningful parameters and reserved escapes."""
    parts = url(raw)
    if (parts.hostname != site or parts.port is not None or
            not in_property(prop, raw.partition("#")[0]) or
            re.search(r"%(?![0-9a-fA-F]{2})", raw)):
        raise ValueError("Invalid landing URL or resource")
    query = "&".join(p for p in parts.query.split("&")
                     if p.partition("=")[0].lower() not in TRACKING)
    path = parts.path or "/"
    value = path + ("?" + query if query else "")
    encoded = quote(value, safe="/%?=&:+,;!$'()*@[]")
    return parts.scheme, re.sub(r"%[a-fA-F0-9]{2}", lambda match: match[0].upper(), encoded)


def check_aggregate(record, scope):
    if (record.get("confirmed", True) is not True or record.get("complete", True) is not True
            or any(record.get(k) for k in ("partial", "missing_dates", "filtered", "truncated"))
            or record.get("query") is not None
            or any(record.get(k, v) != v for k, v in scope.items())):
        raise ValueError("Mixed or incomplete aggregates")


def landing_pages(data):
    """Join aligned page totals without exposing the original landing URLs."""
    search, analytics = bool(data["pages"]), bool(data["landings"])
    scope = {key: data[key] for key in ("site", "zone", "country", "device", "start", "end")}
    if search or "property" in data:
        scope["property"] = data["property"]
    if analytics:
        scope.update(ga4_property=data["ga4_property"], event=data["event"])
    site = scope["site"]
    # With analytics only the hostname bounds local URL normalization. No GSC access is inferred.
    prop = scope.get("property", "sc-domain:" + site)
    ZoneInfo(scope["zone"])
    check_url("https://" + site + "/", site, "sc-domain:" + site)
    if prop.startswith("sc-domain:"):
        if not in_property(prop, "https://" + site + "/"):
            raise ValueError("Property mismatch")
    elif url(prop).hostname != site or url(prop).port is not None or not in_property(prop, prop):
        raise ValueError("Property prefix mismatch")
    scope.update(grain="page", aggregation="byPage", search_type="web", scope="default")
    check_aggregate(data, scope)
    country, device = dimension(scope["country"], scope["device"])
    if (data["confirmed"] is not True or (search and scope["zone"] != PT) or
            "UNKNOWN" in (country, device) or not all(isinstance(x, str) and x.strip() for x in scope.values())
            or date.fromisoformat(scope["start"]) > date.fromisoformat(scope["end"])):
        raise ValueError("Confirm aligned event, resources, filters and complete PT periods")
    pages, totals = {}, {}
    seen, ids, unmatched = set(), set(), []
    excluded = sessions = missed = conversions = 0
    for group in ("pages", "landings"):
        for row in data[group]:
            ref, raw = row["id"], row["url"]
            check_aggregate(row, scope)
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", ref) or ref in ids:
                raise ValueError("Non-unique reference or mixed scopes")
            ids.add(ref)
            if group == "pages":
                key = landing_key(raw, site, prop)
                if key in pages:
                    raise ValueError("Ambiguous canonical page")
                pages[key] = (ref, checked_count(row["clicks"]))
                continue
            count, converted = checked_count(row["sessions"]), checked_count(row["key_event_sessions"])
            if converted > count or not row["channel"].strip():
                raise ValueError("Invalid channel or converting session count")
            if row["channel"] != "Organic Search":
                excluded += count
                continue
            if raw in seen:
                raise ValueError("Provide one aggregate per raw organic landing URL")
            seen.add(raw)
            sessions += count
            conversions += converted
            key = None if raw == "(not set)" else landing_key(raw, site, prop)
            if key not in pages:
                missed += count
                unmatched.append(dict(landing=ref, sessions=count))
                continue
            bucket = totals.setdefault(key, [0, 0])
            bucket[0] += count
            bucket[1] += converted
    matched, missing = [], []
    for key, (ref, clicks) in pages.items():
        if key not in totals:
            missing.append(dict(page=ref, clicks=clicks))
            continue
        count, converted = totals[key]
        matched.append(dict(page=ref, clicks=clicks, sessions=count, key_event_sessions=converted,
                            session_rate=converted / count if count else None))
    coverage = {(True, True): "both", (False, True): "analytics_only",
                (True, False): "search_only", (False, False): "empty"}[search, analytics]
    return dict(matched=matched, coverage=coverage, zone=scope["zone"],
                organic_sessions=sessions if analytics else None,
                organic_key_event_sessions=conversions if analytics else None,
                organic_session_rate=conversions / sessions if sessions else None,
                excluded_sessions=excluded if analytics else None,
                unmatched_sessions=missed if analytics else None,
                unmatched_share=missed / sessions if sessions else None,
                review_mapping=search and missed * 10 > sessions,
                unmatched_clicks=sum(row["clicks"] for row in missing) if search else None,
                unmatched_pages=sorted(missing, key=lambda x: -x["clicks"])[:10],
                unmatched_landings=sorted(unmatched, key=lambda x: -x["sessions"])[:10])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", help="Change ledger JSON file or - for stdin")
    parser.add_argument("--landing-pages", action="store_true", help="Match organic landing totals")
    args = parser.parse_args()
    review = landing_pages if args.landing_pages else analyze
    try:
        raw = sys.stdin.read() if args.input == "-" else Path(args.input).read_text(encoding="utf-8-sig")
        print(json.dumps(review(json.loads(raw)), ensure_ascii=False, indent=2, allow_nan=False))
    except (
        KeyError,
        ValueError,
        TypeError,
        AttributeError,
        OverflowError,
        OSError,
        ZoneInfoNotFoundError,
    ):
        parser.error("请核对页面与资源、带时区的实际生效时间、日期、统计范围和指标。")


if __name__ == "__main__":
    main()

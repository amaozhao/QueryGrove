"""Search Console: offline imports and review, optional read-only Google API."""
import argparse
import csv
from datetime import date, datetime, timedelta
from hashlib import sha256
from io import BytesIO, StringIO
import json
import math
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit, quote
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfo
import os
from importlib.util import module_from_spec, spec_from_file_location
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZipFile
from zlib import error as CompressionError

MIB = 1024 ** 2
COUNTRIES = set("""
AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR BS BT BV BW BY BZ
CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR
GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP
KE KG KH KI KM KN KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR MS MT
MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT PW PY QA RE RO RS RU RW
SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO TR TT TV TW TZ
UA UG UM US UY UZ VA VC VE VG VI VN VU WF WS YE YT ZA ZM ZW GLOBAL UNKNOWN
""".split())
HEADERS = {
    "query": ["queries", "top queries", "热门查询", "查询", "查询数", "搜索查询", "查询词"],
    "page": ["url", "top pages", "pages", "网页", "热门网页", "排名靠前的网页", "页面"],
    "clicks": ["点击", "点击次数", "总点击次数", "total clicks"],
    "impressions": ["展示", "展示次数", "曝光次数", "总展示次数", "total impressions"],
    "ctr": ["点击率", "平均点击率", "average ctr"],
    "position": ["average position", "avg. position", "平均排名", "排名"],
    "country": ["国家", "国家/地区", "国家或地区"],
    "device": ["设备", "设备类型"],
    "date": ["日期"],
}
ALIASES = {name: key for key, names in HEADERS.items() for name in [key, *names]}


def xml(data):
    text = data.decode("utf-8-sig")
    if "\0" in text or "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
        raise ValueError("XML 不允许 DTD、实体或非 UTF-8 编码")
    return ET.fromstring(text)


def string_value(item):
    return "".join(t.text or "" for t in item.findall(".//{*}t"))


def sheet_rows(data, shared):
    for row in xml(data).findall(".//{*}sheetData/{*}row"):
        values = []
        for cell in row.findall("{*}c"):
            ref = cell.get("r")
            if ref:
                match = re.fullmatch(r"([A-Z]{1,2})\d+", ref)
                index = 0
                for char in match[1] if match else "":
                    index = index * 26 + ord(char) - 64
                if index <= len(values) or index > 128:
                    raise ValueError("工作表列号无效或超过 128 列")
                values.extend([""] * (index - len(values) - 1))
            kind = cell.get("t", "n")
            value = cell.findtext("{*}v", "")
            if kind == "s":
                if not value.isdecimal() or int(value) >= len(shared):
                    raise ValueError("工作表字符串索引无效")
                value = shared[int(value)]
            elif kind == "inlineStr":
                value = string_value(cell)
            elif kind == "n" and value:
                # A numeric cell may have a display-only leading zero.
                value = Numeric(value)
            elif kind not in {"n", "str", "d"}:
                raise ValueError("请将工作表粘贴为纯值后重试")
            values.append(value)
        yield values


class Numeric(str):
    """Preserve the distinction between numeric and literal SKU cells."""


def workbook(data):
    # Never extract to disk. Validate every part, even the sheets we don't import.
    with ZipFile(BytesIO(data)) as z:
        files = z.infolist()
        if len(files) > 512 or sum(f.file_size for f in files) > 64 * MIB:
            raise ValueError("工作簿超过 512 个部件或展开后超过 64 MiB")
        seen = set()
        for f in files:
            name = f.filename.lower()
            if (name in seen or name.startswith("/") or ".." in name.split("/") or "\\" in name
                    or ":" in name or f.flag_bits & 1 or f.compress_type not in (0, 8)
                    or any(k in name for k in ("vbaproject", "externallinks", "activex", "embeddings", "connections"))
                    or name.endswith(".bin")):
                raise ValueError("工作簿含不安全部件")
            seen.add(name)
            if not name.endswith((".xml", ".rels")):
                continue
            root = xml(z.read(f))
            for element in root.iter():
                if element.tag.split("}")[-1] in {"f", "formula", "formula1", "formula2", "definedName", "externalReference"}:
                    raise ValueError("拒绝含公式或外部引用的工作簿")
                target = element.get("Target", "")
                if (element.get("TargetMode", "").lower() == "external" or ":" in target
                        or target.startswith("//") or "\\" in target or "macroenabled" in element.get("ContentType", "").lower()):
                    raise ValueError("拒绝含宏或外链的工作簿")
        strings = []
        if "xl/sharedstrings.xml" in seen:
            strings = [string_value(s) for s in xml(z.read("xl/sharedStrings.xml")).findall("{*}si")]
        links = {r.get("Id"): r.get("Target", "") for r in xml(z.read("xl/_rels/workbook.xml.rels"))}
        sheets = xml(z.read("xl/workbook.xml")).findall(".//{*}sheet")
        if len(sheets) > 20:
            raise ValueError("超过 20 张工作表")
        for sheet in sheets:
            rid = next((v for k, v in sheet.attrib.items() if k.endswith("}id")), "")
            part = links.get(rid, "")
            if not re.fullmatch(r"(?:/xl/)?worksheets/sheet\d+\.xml", part):
                raise ValueError("无法定位工作表")
            path = part[1:] if part.startswith("/") else "xl/" + part
            yield sheet.get("name", rid), sheet_rows(z.read(path), strings)


def tables(data, extension):
    if extension == ".xlsx":
        yield from workbook(data)
    elif extension in {".csv", ".tsv"}:
        text = data.decode("utf-8-sig")
        if "\0" in text:
            raise ValueError("需要 UTF-8 文本")
        delimiter = "\t" if extension == ".tsv" or "\t" in text.partition("\n")[0] else ","
        yield "CSV", csv.reader(StringIO(text, newline=""), delimiter=delimiter, strict=True)
    else:
        raise ValueError("仅支持 CSV、TSV 或 XLSX")


def dimension(country, device):
    country = country.strip().upper() or "UNKNOWN"
    device = device.strip().lower()
    device = {"桌面设备": "desktop", "桌面": "desktop", "移动设备": "mobile", "平板电脑": "tablet",
              "": "UNKNOWN", "unknown": "UNKNOWN"}.get(device, device)
    if country not in COUNTRIES or device not in {"all", "desktop", "mobile", "tablet", "UNKNOWN"}:
        raise ValueError("需要 ISO 二位国家码或 GLOBAL，以及 desktop/mobile/tablet/all；未知留空")
    return country, device


def url(value):
    u = urlsplit(value)
    if (u.scheme not in {"http", "https"} or not u.hostname or u.username is not None or
            any(ch.isspace() or ch in "\\<>" for ch in value)):
        raise ValueError("网址无效")
    return u


def in_property(prop, page):
    if page:
        try:
            parsed = url(page)
            if parsed.fragment:
                return False
        except ValueError:
            return False

    if prop.startswith("sc-domain:"):
        domain = prop[10:].lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9.\-]*[a-z0-9]", domain):
            raise ValueError("域资源格式无效")
        return not page or parsed.hostname == domain or parsed.hostname.endswith("." + domain)
    base = url(prop)
    if base.query or base.fragment:
        raise ValueError("资源前缀不能含参数或锚点")
    if not page:
        return True
    same_origin = (parsed.scheme, parsed.hostname, parsed.port) == (base.scheme, base.hostname, base.port)
    prefix = base.path.rstrip("/")
    return same_origin and (not prefix or parsed.path == base.path or parsed.path.startswith(prefix+"/"))


def count(raw):
    if not re.fullmatch(r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.0+)?", raw):
        raise ValueError("点击和展示须为非负整数，缺失不能补零")
    value = int(raw.split(".")[0].replace(",", ""))
    if value > 2**53 - 1:
        raise ValueError("计数超出安全整数范围")
    return value


def parse(row, args):
    query, page = row.get("query", ""), row.get("page", "")
    if ("query" in row and not query.strip()) or ("page" in row and not page):
        raise ValueError("缺少查询或网页")
    if not in_property(args.property, page):
        raise ValueError("网页不属于指定资源")
    region, device = dimension(row.get("country", args.country), row.get("device", args.device))
    for expected, actual in zip((args.country, args.device), (region, device)):
        if expected != "UNKNOWN" and actual != expected:
            raise ValueError("行范围与声明范围不一致，请按真实范围分批")
    day = row.get("date")
    if day is not None:
        day = date.fromisoformat(day).isoformat()
        if args.start and not args.start <= day <= args.end:
            raise ValueError("日期超出指定窗口")
    clicks, impressions = count(row["clicks"]), count(row["impressions"])
    if clicks > impressions:
        raise ValueError("点击高于展示，请核查原始导出")
    raw = row.get("position")
    position = float(raw) if raw else None
    if position is not None and (not math.isfinite(position) or position < 1 or position > 2**53 - 1):
        raise ValueError("排名必须为正数，未知请留空")
    raw = row.get("ctr")
    if raw:
        ctr = float(raw[:-1]) / 100 if raw.endswith("%") else float(raw)
        if not 0 <= ctr <= 1 or (impressions and abs(clicks / impressions - ctr) > .005001):
            raise ValueError("CTR 与点击和展示不符，请检查百分比格式")
    grain = "pair" if query and page else ("query" if query else "page")
    return (grain, region, device, query, page), day, (clicks, impressions, position)


def summary(key, days, args):
    grain, country, device, query, page = key
    clicks = sum(values[0] for values, ref in days.values())
    impressions = sum(values[1] for values, ref in days.values())
    valid = [(i, pos) for (_, i, pos), ref in days.values() if i and pos is not None]
    ranked = sum(i for i, pos in valid)
    position = math.fsum(i * pos for i, pos in valid) / ranked if ranked else None
    known = bool(args.start and "UNKNOWN" not in (country, device))
    result = dict(country=country, device=device, query=query or None, page=page or None,
                  clicks=clicks, impressions=impressions, ctr=clicks/impressions if impressions else None,
                  ranked_impressions=ranked, position=position, scope_confirmed=known,
                  evidence=[{"date": day, "ref": ref} for day, (_, ref) in days.items()])
    if grain == "query":
        full = known and (date.fromisoformat(args.end) - date.fromisoformat(args.start)).days == 27
        result["low_sample"] = 1 <= impressions < 20
        result["near_top"] = (impressions >= 20 and 4 <= position <= 15) if (
            full and ranked == impressions and position is not None
            and (None in days or len(days) == 28)) else None
    return result


def report(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--property", required=True, help="URL prefix or sc-domain:example.com")
    parser.add_argument("--start", help="PT YYYY-MM-DD")
    parser.add_argument("--end", help="PT YYYY-MM-DD")
    parser.add_argument("--country", default="UNKNOWN")
    parser.add_argument("--device", default="UNKNOWN")
    filters = parser.add_mutually_exclusive_group()
    filters.add_argument("--query", help="exact original query")
    filters.add_argument("--contains", help="case-insensitive substring")
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--offset", type=int, default=0)
    args = parser.parse_args(argv)
    if args.offset < 0 or not 1 <= args.limit <= 100000:
        raise ValueError("limit 需为 1–100000，offset 不得小于零")
    if args.start is not None:
        args.start = date.fromisoformat(args.start).isoformat()
    if args.end is not None:
        args.end = date.fromisoformat(args.end).isoformat()
    if bool(args.start) != bool(args.end) or (args.start and args.start > args.end):
        raise ValueError("请同时指定有效的起止日期")
    in_property(args.property, "")
    args.country, args.device = dimension(args.country, args.device)
    groups, sources, omitted = {}, [], []
    duplicates = total = recognized = 0
    if len(args.files) > 20:
        raise ValueError("请按资源和窗口分批，每次最多 20 个文件")
    for i, path in enumerate(args.files, 1):
        if not path.is_file() or path.stat().st_size > 10 * MIB:
            raise ValueError(f"文件 {i} 不可用或超过 10 MiB")
        with path.open("rb") as stream:
            data = stream.read(10 * MIB + 1)
        if len(data) > 10 * MIB:
            raise ValueError(f"文件 {i} 超过 10 MiB")
        sources.append({"id": i, "sha256": sha256(data).hexdigest()})
        for sheet, rows in tables(data, path.suffix.lower()):
            ref = f"{i}/{sheet}"
            header = next(rows, [])
            fields = [ALIASES.get(v.strip().lower()) for v in header]
            names = [name for name in fields if name]
            if not {"page", "query"}.intersection(names):
                omitted.append(ref)
                continue
            if len(names) != len(set(names)) or not {"clicks", "impressions"}.issubset(names):
                raise ValueError(f"{ref} 表头重复或缺少点击/展示")
            if "date" in names and not args.start:
                raise ValueError(f"{ref} 日明细请提供已确认的起止日期")
            recognized += 1
            for number, cells in enumerate(rows, 2):
                total += 1
                if total > 100000:
                    raise ValueError("超过 10 万条明细，请分批")
                if not any(cells):
                    continue
                origin = f"{ref}/{number}"
                if len(cells) > 128 or any(len(v) > 16384 for v in cells):
                    raise ValueError(f"{origin} 列数或单元格长度超限")
                if len(cells) > len(header) or any(v.lstrip().startswith(("=", "@", "+", "-")) for v in cells):
                    raise ValueError(f"{origin} 多余列或疑似公式")
                record = dict(zip(fields, cells + [""] * (len(header) - len(cells))))
                if isinstance(record.get("query"), Numeric):
                    raise ValueError(f"{origin} 查询为数值单元格，请确认前导零并转为文本")
                try:
                    key, day, values = parse(record, args)
                except (ValueError, OverflowError):
                    raise ValueError(f"{origin} 数据异常，请检查范围、日期、网址和指标") from None
                days = groups.setdefault(key, {})
                if days and (day is None) != (None in days):
                    raise ValueError(f"{origin} 同一键同时含日明细和整窗快照，请选一个版本")
                if day in days:
                    if values != days[day][0]:
                        raise ValueError(f"{origin} 与 {days[day][1]} 同键冲突，请选择版本")
                    duplicates += 1
                else:
                    days[day] = (values, origin)
    if not recognized:
        raise ValueError("未发现含查询或网页的 GSC 表，请检查表头")
    output = dict(property=args.property, start=args.start, end=args.end, zone="America/Los_Angeles",
                  filtered=args.query is not None or args.contains is not None,
                  search_type="web", sources=sources, ignored_sheets=omitted, duplicates=duplicates,
                  counts={}, offset=args.offset, limit=args.limit, query=[], page=[], pair=[])
    for key, days in groups.items():
        q = key[3]
        if args.query is not None and q != args.query:
            continue
        if args.contains and args.contains.casefold() not in q.casefold():
            continue
        output[key[0]].append(summary(key, days, args))
    for grain in ("query", "page", "pair"):
        output["counts"][grain] = len(output[grain])
        output[grain] = output[grain][args.offset:args.offset + args.limit]
    return output


SCOPE = "https://www.googleapis.com/auth/webmasters.readonly"
API_ROOT = "https://www.googleapis.com/webmasters/v3/sites"
CREDENTIALS = Path.home() / ".config/self-driving-seo/gsc/credentials.json"


class SetupError(Exception):
    """A diagnostic safe to show without exposing credential contents."""


def authorize(client_file: Path) -> None:
    from google_auth_oauthlib.flow import InstalledAppFlow
    config = json.loads(client_file.read_text(encoding="utf-8"))
    client = config.get("installed") if isinstance(config, dict) else None
    auth_endpoints = {"https://accounts.google.com/o/oauth2/auth", "https://accounts.google.com/o/oauth2/v2/auth"}
    if (
        not isinstance(client, dict)
        or client.get("auth_uri") not in auth_endpoints
        or client.get("token_uri") != "https://oauth2.googleapis.com/token"
    ):
        raise SetupError("Expected Desktop app JSON credentials from Google Cloud Console.")

    flow = InstalledAppFlow.from_client_config(
        {"installed": client}, scopes=[SCOPE], autogenerate_code_verifier=True
    )
    print("Complete the read-only authorization in your browser.", flush=True)
    credentials = flow.run_local_server(
        host="127.0.0.1",
        port=0,
        timeout_seconds=300,
        authorization_prompt_message=None,
        success_message="Authorization response received. Return to Codex for verification.",
        prompt="consent select_account",
    )
    if not credentials.refresh_token or set(credentials.granted_scopes or [SCOPE]) != {SCOPE}:
        raise SetupError("Google did not issue the expected refreshable, read-only authorization.")

    CREDENTIALS.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=CREDENTIALS.parent, delete=False) as file:
        temporary_path = Path(file.name)
        try:
            file.write(credentials.to_json(strip=["token", "expiry"]))
            file.close()
            temporary_path.replace(CREDENTIALS)
        finally:
            temporary_path.unlink(missing_ok=True)
    print("Read-only credentials saved.")



def request_page(session, site, start, end, dims, limit, offset):
    endpoint = f"{API_ROOT}/{quote(site, safe='')}/searchAnalytics/query"
    payload = dict(startDate=str(start), endDate=str(end), type="web", dataState="final",
                   dimensions=dims, rowLimit=limit, startRow=offset)
    response = session.post(endpoint, json=payload, timeout=45)
    response.raise_for_status()
    return response.json()


def weekly():
    # Keep the standalone weekly tool and the API report on the same calculation.
    path = Path(__file__).resolve().parents[1] / "modules/audit/scripts/weekly_scoreboard.py"
    spec = spec_from_file_location("querygrove_weekly_scoreboard", path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


DAY = timedelta(days=1)
LIMIT = 25000
HOST_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"



def rows(session, site, start, end, dims):
    result = []
    seen = set()
    while True:
        payload = request_page(session, site, start, end, dims, LIMIT, len(result))
        batch = payload.get("rows", [])
        for row in batch:
            keys = tuple(row.get("keys", []))
            if keys in seen or len(keys) != len(dims):
                raise ValueError("Repeated keys or unexpected dimensions")
            seen.add(keys)
            result.append({**dict(zip(dims, keys)), **{k:v for k,v in row.items() if k != "keys"}})
        if len(batch) < LIMIT:
            return result


def inspect(session, site, url):
    if not url or not in_property(site, url):
        raise ValueError("URL must belong to this property")
    response = session.post("https://searchconsole.googleapis.com/v1/urlInspection/index:inspect",
                            json={"siteUrl": site, "inspectionUrl": url, "languageCode": "en-US"},
                            timeout=45)
    response.raise_for_status()
    inspection = response.json().get("inspectionResult") or {}
    status = inspection.get("indexStatusResult") or {}
    return {"url": url, "index_status_available": bool(status), **{k: status.get(k) for k in (
        "verdict", "coverageState", "lastCrawlTime", "robotsTxtState", "indexingState",
        "pageFetchState", "googleCanonical", "userCanonical")}}


def split_pages(pages, host, patterns):
    """The search opportunity segment overlays, and can intersect, the three templates."""
    groups = {k: [] for k in ("category", "product", "guide", "opportunity", "other", "outside_host")}
    for row in pages:
        url = urlsplit(row["page"])
        if url.hostname != host:
            groups["outside_host"].append(row)
            continue
        kind = next((k for k, rx in patterns.items() if rx.match(url.path)), "other")
        groups[kind].append(row)
        if url.path != "/" and 4 <= row["position"] <= 15 and row["impressions"] > 0:
            groups["opportunity"].append(row)
    return {k: {"rows": len(group), "clicks": sum(r["clicks"] for r in group),
                "impressions": sum(r["impressions"] for r in group)} if group else None
            for k, group in groups.items()}


def coverage(days, first, last):
    expected = {str(first + n * DAY) for n in range((last - first).days + 1)}
    returned = set(days) & expected
    missing = sorted(expected - returned)
    return {"start": str(first), "end": str(last), "days_returned": len(returned),
            "first_row": min(returned, default=None), "last_row": max(returned, default=None),
            "missing_dates": missing, "complete": not missing}


def collect(session, args):
    scoreboard = weekly()
    site = args.site
    host = args.host.encode("idna").decode("ascii").lower()
    if len(host) > 253 or not re.fullmatch(rf"{HOST_LABEL}(?:\.{HOST_LABEL})*", host):
        raise ValueError("--host must be a hostname without a scheme, path or port")
    if not in_property(site, "https://" + host + "/") and urlsplit(site).hostname != host:
        raise ValueError("Host and property do not match")
    patterns = {k: re.compile(getattr(args, k)) for k in ("category", "product", "guide")}
    if not args.brand.strip():
        raise ValueError("--brand must be a nonempty regular expression")
    brand = re.compile(args.brand, re.I)
    today = datetime.now(ZoneInfo("America/Los_Angeles")).date()
    probe_start, probe_end = today - DAY*70, today - DAY
    daily = rows(session, site, probe_start, probe_end, ["date"])
    dates = {r["date"] for r in daily}
    probe = coverage(dates, probe_start, probe_end)
    latest_returned = probe["last_row"]
    if latest_returned is None:
        raise ValueError("No finalized date rows in 70 days")
    end = date.fromisoformat(latest_returned)
    result = {"property": site, "host": host, "dataState": "final", "type": "web",
              "timezone": "America/Los_Angeles", "as_of": str(today),
              "rules": {**{k: v.pattern for k,v in patterns.items()}, "brand": args.brand},
              "date_probe": {"start": str(probe_start), "end": str(probe_end),
                             "latest_returned": latest_returned, "days_since_latest": (today - end).days},
              "data_scope": {
                  "date_coverage": "returned_final_property_dates",
                  "comparable": "property_total",
                  "property_total": {"scope": "property", "coverage": "aggregate_row"},
                  "queries": {"scope": "property", "coverage": "returned_rows_only",
                              "limitations": ["top_rows", "query_privacy"]},
                  "pages": {"scope": "property", "coverage": "returned_rows_only",
                            "limitations": ["top_rows"]},
                  "pairs": {"scope": "property", "coverage": "returned_rows_only",
                            "limitations": ["top_rows", "query_privacy"]},
                  "visible_nonbrand": {"scope": "property", "coverage": "returned_visible_queries_only"},
                  "segments": {"scope": "target_host_except_outside_host", "coverage": "returned_page_rows_only"},
                  "weekly_queries": {"scope": "property", "coverage": "returned_rows_only",
                                     "limitations": ["top_rows", "query_privacy"]},
              }}
    for name, stop in (("current", end), ("previous", end - DAY*28)):
        start = stop - DAY*27
        period = coverage(dates, start, stop)
        total = rows(session, site, start, stop, [])
        period["property_total"] = total[0] if total else None
        dimensions = {"queries": ["query"], "pages": ["page"], "pairs": ["page", "query"]}
        for key, dims in dimensions.items():
            period[key] = rows(session, site, start, stop, dims)
        period["visible_nonbrand"] = scoreboard.summarize_queries(period["queries"], brand) if period["queries"] else None
        period["segments"] = split_pages(period["pages"], host, patterns) if period["pages"] else None
        outside_host = period["segments"]["outside_host"] if period["segments"] else None
        period["row_counts"] = {key: len(period[key]) for key in dimensions}
        period["row_counts"]["target_host_pages"] = len(period["pages"]) - (outside_host["rows"] if outside_host else 0)
        result[name] = period
    result["comparable"] = all(result[k]["complete"] and result[k]["property_total"]
                               for k in ("current", "previous"))
    weeks = []
    for n in reversed(range(4)):
        last = end - DAY*(7*n)
        first = last - DAY*6
        block = coverage(dates, first, last)
        block["queries"] = rows(session, site, first, last, ["query"])
        if not block["complete"] or not block["queries"]:
            block.update(ok=False, error="Insufficient date or visible query coverage")
        weeks.append(block)
    result["weeks"] = weeks
    result["scoreboard"] = {
        **scoreboard.compute_linear_curve(weeks, brand),
        "scope": "property",
        "coverage": "returned_visible_queries_only",
    }
    return result



def _timestamp(value):
    stamp = datetime.fromisoformat(value.replace("Z","+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("Missing timezone")
    return stamp


def page_review(host, prop, pages, inspections=None, changes=None, crawl=()):
    """Join exact URLs only. Crawl time cannot identify an indexed text revision."""
    checks, edits, visits = {}, {}, {}
    if inspections is not None and inspections["property"] != prop:
        raise ValueError("Inspection property mismatch")
    if changes is not None and (changes["site"].lower()!=host or changes.get("property",prop)!=prop):
        raise ValueError("Change property mismatch")

    def key(row):
        val = row["url"]
        if not val or urlsplit(val).hostname!=host or not in_property(prop,val):
            raise ValueError("Unexpected URL in inspection, crawl or change records")
        return val

    for records, target in ((crawl,visits),((inspections or {}).get("inspections",[]), checks)):
        for row in records:
            address=key(row)
            if address in target:
                raise ValueError("Repeated URL in snapshot")
            target[address]=row
    pt = ZoneInfo("America/Los_Angeles")
    for row in (changes or {}).get("changes",[]):
        if (row.get("status")!="live" or not row.get("effective_at")
                or not isinstance(row.get("proof"),str) or not row["proof"].strip()):
            continue
        address=key(row)
        raw=row["effective_at"]
        start=(datetime.combine(date.fromisoformat(raw),datetime.min.time(),pt)
               if len(raw)==10 else _timestamp(raw))
        if address not in edits or start > edits[address][0]:
            edits[address]=(start,raw)

    metrics={row["page"]:row for row in pages if urlsplit(row["page"]).hostname==host}
    result=[]
    for address in sorted(metrics.keys()|checks.keys()|edits.keys()|visits.keys()):
        google=checks.get(address,{})
        live=visits.get(address,{})
        changed,raw=edits.get(address,(None,None))
        stamp=google.get("lastCrawlTime")
        recrawl="no_confirmed_change" if not changed else "not_confirmed"
        if (changed and stamp and google.get("index_status_available") is True
                and google.get("pageFetchState")=="SUCCESSFUL"):
            fetched=_timestamp(stamp)
            if len(raw)==10 and fetched.astimezone(pt).date()==changed.date():
                recrawl="same_pt_day"
            else:
                recrawl="after_change" if fetched>=changed else "before_change"
        result.append(dict(url=address,performance=metrics.get(address),
                           http=live.get("initial_status"),html_checked=live.get("html_checked"),
                           canonical=live.get("canonical"),h1_count=live.get("h1_count"),
                           verdict=google.get("verdict"),google_canonical=google.get("googleCanonical"),
                           last_crawl=stamp,changed=raw,recrawl=recrawl,content_version_verified=None))
    return result


def review(data, host, confirmed=False, catalog=None):
    """Join the two API windows to QueryGrove's local intent/coverage workflow."""
    if __package__:
        from . import opportunities, intent
    else:
        import opportunities
        import intent
    host = host.lower()
    if (host != data["host"].lower() or data["type"] != "web" or data["dataState"] != "final"
            or data["timezone"] != "America/Los_Angeles"
            or not in_property(data["property"], "https://"+host+"/") and urlsplit(data["property"]).hostname != host):
        raise ValueError("Wrong host, property, type or state")
    result = {"host":host,"property":data["property"],"scope":"GLOBAL/all","terms":[]}
    windows = []
    pairs = {}
    labels = {}
    for name in ("current","previous"):
        period = data[name]
        counts = period["row_counts"]
        if any(len(period[k]) != counts[k] for k in ("queries","pages","pairs")):
            raise ValueError("Missing report rows")
        full = (period["complete"] is True and period["days_returned"]==28
                and not period["missing_dates"] and not period.get("partial"))
        win = dict(property=data["property"], start=period["start"], end=period["end"],
                   zone=data["timezone"], search_type="web", offset=0, partial=not full,
                   counts={"query":len(period["queries"])}, query=[])
        for i,r in enumerate(period["queries"]):
            q = r["query"]
            win["query"].append(dict(query=q, country="GLOBAL", device="all", page=None,
                clicks=r["clicks"], impressions=r["impressions"], position=r.get("position"),
                ranked_impressions=r["impressions"] if r.get("position") else 0, scope_confirmed=full,
                evidence=[{"date":None, "ref":f"{name}/queries/{i}"}]))
            if q not in labels:
                label = intent.classify(q,{"catalog":catalog or {}})
                labels[q] = dict(intent=label["intent"], confidence=label["confidence"], model=bool(label["models"]))
        windows.append(win)
        if name == "current":
            for pair in period["pairs"]:
                if pair["impressions"] > 0 and urlsplit(pair["page"]).hostname == host and in_property(data["property"], pair["page"]):
                    pairs.setdefault(pair["query"], []).append(pair)
        result[name] = dict(start=period["start"], end=period["end"], complete=full,
                            property_total=period["property_total"], rows=counts,
                            visible_impressions=sum(r["impressions"] for r in period["queries"]))
    if not all(w["query"] for w in windows):
        result.update(comparable=False, issues=["窗口缺少查询明细，不推断消失或归零"])
        for row in windows[0]["query"]:
            q=row["query"]
            result["terms"].append(dict(query=q,current=opportunities.metrics(row),previous=None,
                change=None,near_top=None,observed=pairs.get(q,[]),**labels[q]))
        return result
    report_data = opportunities.analyze(*windows, labels, confirmed=confirmed and data["comparable"] is True)
    result.update(comparable=report_data["comparable"],
                  issues=list(dict.fromkeys(report_data["issues"]+report_data["current"]["issues"]+report_data["previous"]["issues"])))
    for row in report_data["queries"]:
        q=row["query"]
        result["terms"].append(dict(row, observed=pairs.get(q,[]), **labels[q]))
    return result


def online(argv):
    parser = argparse.ArgumentParser(description="Read-only Search Console access")
    commands = parser.add_subparsers(dest="action", required=True)
    login = commands.add_parser("login", help="Authorize a Google account in the browser")
    login.add_argument("client_file", type=Path, help="Google Cloud Desktop app credentials JSON")
    commands.add_parser("sites", help="Read the account's Search Console properties")
    query = commands.add_parser("query", help="Read finalized web search performance")
    query.add_argument("property", help="Exact property ID from sites")
    query.add_argument("start", type=date.fromisoformat, help="First date in YYYY-MM-DD")
    query.add_argument("end", type=date.fromisoformat, help="Last date in YYYY-MM-DD")
    query.add_argument("--dimensions", nargs="*", choices=["date", "query", "page", "country", "device"], default=["date"])
    query.add_argument("--rows", type=int, default=1000)
    query.add_argument("--offset", type=int, default=0)

    for action in ("report","inspect"):
        sub = commands.add_parser(action)
        sub.add_argument("site")
        sub.add_argument("--out",type=Path,required=True)
        if action == "inspect":
            sub.add_argument("urls",nargs="+")
        else:
            for key in ("host","brand","category","product","guide"):
                sub.add_argument("--"+key,required=True)
    args = parser.parse_args(argv)
    if args.action == "query" and (args.start > args.end or not 1 <= args.rows <= LIMIT or args.offset < 0):
        parser.error("Use ordered dates, 1–25000 rows, and a nonnegative offset.")
    if hasattr(args,"out") and (args.out.exists() or args.out.is_symlink()):
        parser.error("Output exists. Pick another file to retain the baseline.")
    if args.action == "inspect" and any(not u or not in_property(args.site,u) for u in args.urls):
        parser.error("URLs must belong to the selected property")
    try:
        from google.auth.exceptions import GoogleAuthError
        from google.auth.transport.requests import AuthorizedSession
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import WSGITimeoutError
        from oauthlib.oauth2 import OAuth2Error
        from requests import RequestException
    except ImportError:
        parser.exit(1,"Use the configured GSC interpreter for online operations. Local export and review need no Google client.\n")
    try:
        os.umask(0o077)
        if args.action == "login":
            authorize(args.client_file)
            return
        if not CREDENTIALS.is_file():
            raise SetupError("No saved read-only authorization. Use a local export or explicitly authorize login.")
        credentials = Credentials.from_authorized_user_file(CREDENTIALS,scopes=[SCOPE])
        with AuthorizedSession(credentials) as session:
            if args.action == "sites":
                response=session.get(API_ROOT, timeout=30)
                response.raise_for_status()
                data=response.json()
            elif args.action=="query":
                data=request_page(session,args.property,args.start,args.end,args.dimensions,args.rows,args.offset)
            elif args.action=="inspect":
                data={"property":args.site,"inspections":[inspect(session,args.site,u) for u in args.urls]}
            else:
                data=collect(session,args)
        if hasattr(args,"out"):
            args.out.parent.mkdir(parents=True,exist_ok=True)
            with args.out.open("x",encoding="utf-8") as f:
                json.dump(data,f,ensure_ascii=False,indent=2)
            print(f"Saved {args.action} to {args.out}")
        else:
            print(json.dumps(data,ensure_ascii=False,indent=2))
    except SetupError as exc:
        parser.exit(1,str(exc)+"\n")
    except RequestException as exc:
        status=exc.response.status_code if exc.response is not None else "network"
        parser.exit(1,f"GSC request failed ({status}). No empty result inferred.\n")
    except (GoogleAuthError,OAuth2Error,WSGITimeoutError,OSError,ValueError,KeyError,re.error) as exc:
        parser.exit(1,f"Check authorization, scope, parameters and response ({type(exc).__name__}).\n")


ONLINE = {"login","sites","query","report","inspect"}


def main(argv):
    if argv and argv[0] in ONLINE:
        return online(argv)
    if argv and argv[0] == "review":
        parser=argparse.ArgumentParser(description="Review a saved API report offline")
        parser.add_argument("input",type=Path)
        parser.add_argument("--host",required=True)
        parser.add_argument("--catalog",type=Path)
        parser.add_argument("--inspections",type=Path)
        parser.add_argument("--changes",type=Path)
        parser.add_argument("--crawl",type=Path,help="Crawl output directory")
        parser.add_argument("--confirmed",action="store_true",help="Coverage and matching query filters verified")
        args=parser.parse_args(argv[1:])
        catalog=json.loads(args.catalog.read_text(encoding="utf-8-sig")) if args.catalog else None
        data=json.loads(args.input.read_text(encoding="utf-8"))
        result=review(data,args.host,args.confirmed,catalog)
        inspections=json.loads(args.inspections.read_text()) if args.inspections else None
        changes=json.loads(args.changes.read_text()) if args.changes else None
        crawl=[]
        if args.crawl:
            summary=json.loads((args.crawl/"summary.json").read_text())
            crawl=[json.loads(line) for line in (args.crawl/"pages.jsonl").read_text().splitlines()]
            if summary["host"]!=result["host"] or summary["checked"]!=len(crawl):
                raise ValueError("Wrong crawl scope or missing pages")
            result["crawl"]={k:summary.get(k) for k in ("mode","partial","checked","stop_reason","crawled_at")}
        result["pages"]=page_review(result["host"],data["property"],data["current"]["pages"],
                                    inspections,changes,crawl)
        return result
    if argv and argv[0] in ("-h","--help"):
        print("Local: export (default), review. Google: login, sites, query, report, inspect. Use COMMAND --help.")
    return report(argv[1:] if argv and argv[0]=="export" else argv)


if __name__ == "__main__":
    try:
        output=main(sys.argv[1:])
        if output is not None:
            print(json.dumps(output,ensure_ascii=False,indent=2,allow_nan=False))
    except (OSError,KeyError,ET.ParseError,csv.Error,BadZipFile,CompressionError,OverflowError,UnicodeError,TypeError) as error:
        sys.exit(f"无法读取报表，请核对格式、窗口和来源（{type(error).__name__}）")
    except ValueError as error:
        sys.exit(f"GSC 输入检查失败：{error}")

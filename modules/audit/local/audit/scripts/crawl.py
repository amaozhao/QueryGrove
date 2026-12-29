#!/usr/bin/env python3
"""Whole-site crawler for the seo-audit skill. Python 3.9+, standard library only.

Crawls public HTML within the starting origin and writes:

  <out>/pages.jsonl   one JSON object per page checked
  <out>/summary.json  coverage, request count, and issue candidates

Use --url-list FILE to check only the specified pages, one per line. In this
mode sitemaps provide membership evidence without seeding the crawl.
"""
import argparse
from collections import Counter, defaultdict, deque
import gzip
import hashlib
from html.parser import HTMLParser
from http.client import HTTPException
import io
import json
import math
import os
import re
import time
from typing import Optional
from urllib import error, parse, request
import xml.etree.ElementTree as ET
from zlib import error as ZlibError

USER_AGENT = "seo-audit-skill/1.0"
SKIP_EXT = re.compile(r"\.(jpe?g|png|gif|webp|avif|svg|ico|css|js|mjs|map|woff2?|ttf|otf|eot|mp4|webm|mp3|wav|zip|gz|rar|7z|dmg|exe|json|xml|txt|csv|xlsx?|docx?|pptx?|pdf|epub|mobi|azw3?)$", re.I)
TRACKING = re.compile(r"(utm_\w+|gclid|fbclid|mc_\w+|ref|ref_\w+)", re.I)
ACTION_SEGMENTS = set(
    "action add-to-cart add_to_cart admin api cart checkout customer-logout delete delete-item delete-payment-method add-payment-method set-default-payment-method "
    "download downloads login logout log-out my-account account order-pay order-received "
    "remove remove-item remove_item sign-in sign-out wc-ajax wc-api wp-admin wp-json "
    "wp-activate wp-comments-post wp-content wp-cron wp-includes wp-login wp-mail "
    "wp-signup wp-trackback xmlrpc".split()
)
REDIRECTS = {301, 302, 303, 307, 308}
METADATA_SUFFIX = (".xml", ".xml.gz", ".txt")
HTML_TYPES = {"text/html", "application/xhtml+xml"}
ROBOTS_VALUE_DIRECTIVES = {"max-snippet", "max-image-preview", "max-video-preview", "unavailable_after"}
PROTECTED_FILE = re.compile(r"\.(epub|mobi|azw3?|pdf)(/|$)", re.I)
ESCAPE = re.compile(r"%([0-9a-fA-F]{2})")
UNRESERVED = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"


class Page(HTMLParser):
    """Pulls the SEO-relevant parts out of one HTML document."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = None; self.title_count = 0; self._in_title = False
        self.meta = {}; self.links = []; self.canonical = []; self.hreflang = []
        self.h1 = []; self._h1 = None; self.h2 = 0
        self.imgs = 0; self.imgs_no_alt = []
        self.jsonld = []; self._in_ld = False; self._ld = []
        self.lang = None; self._skip = 0; self.text = []; self.base = None
        self.amphtml = None

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "html": self.lang = a.get("lang")
        elif tag == "base" and self.base is None and "href" in a: self.base = a["href"].strip()
        elif tag == "title" and not self._skip:
            self.title_count += 1
            if self.title is None:
                self._in_title = True
                self.title = ""
        elif tag == "meta":
            k = (a.get("name") or a.get("property") or a.get("http-equiv") or "").lower()
            if k: self.meta.setdefault(k, []).append(a.get("content", ""))
        elif tag == "link":
            rel = a.get("rel", "").lower().split()
            if "canonical" in rel: self.canonical.append(a.get("href", ""))
            if "alternate" in rel and a.get("hreflang"): self.hreflang.append((a["hreflang"], a.get("href", "")))
            if "amphtml" in rel: self.amphtml = a.get("href")
        elif tag == "a" and a.get("href"):
            self.links.append((a["href"], a.get("rel", "").lower()))
        elif tag == "img":
            self.imgs += 1
            if "alt" not in a: self.imgs_no_alt.append(a.get("src") or a.get("data-src") or "")
        elif tag == "h1": self._h1 = []
        elif tag == "h2": self.h2 += 1
        elif tag == "script":
            if "ld+json" in a.get("type", "").lower(): self._in_ld = True; self._ld = []
            else: self._skip += 1
        elif tag in ("style", "noscript", "template", "svg"): self._skip += 1

    def handle_endtag(self, tag):
        if tag == "title": self._in_title = False
        elif tag == "h1" and self._h1 is not None:
            self.h1.append(" ".join("".join(self._h1).split())); self._h1 = None
        elif tag == "script":
            if self._in_ld: self._in_ld = False; self.jsonld.append("".join(self._ld))
            elif self._skip: self._skip -= 1
        elif tag in ("style", "noscript", "template", "svg") and self._skip: self._skip -= 1

    def handle_data(self, data):
        if self._in_title and self.title is not None: self.title += data
        if self._in_ld: self._ld.append(data); return
        if self._h1 is not None: self._h1.append(data)
        if not self._skip: self.text.append(data)


def url_origin(url):
    p = parse.urlsplit(url)
    if p.scheme not in ("http", "https") or not p.hostname or p.username is not None:
        raise ValueError("expected an HTTP(S) URL without credentials")
    port = p.port if p.port is not None else (443 if p.scheme == "https" else 80)
    if port == 0:
        raise ValueError("expected a valid port")
    return p.scheme, p.hostname, port


def join_url(base, url):
    try:
        return parse.urljoin(base, url)
    except ValueError:
        return ""


def public_url(url, origin, *, metadata=False):
    """Validate an absolute URL before it can enter the request queue."""
    try:
        p = parse.urlsplit(url)
        if url_origin(url) != origin or any(c.isspace() or ord(c) < 32 for c in url):
            return None
        if any(not TRACKING.fullmatch(key) for key, _ in parse.parse_qsl(p.query, keep_blank_values=True)):
            return None
        path = p.path or "/"
        decoded = path
        for _ in range(4):
            next_path = parse.unquote(decoded)
            if next_path == decoded:
                break
            decoded = next_path
        if re.search(r"[%?#;\\\x00-\x1f\x7f]", decoded):
            return None
        segments = decoded.lower().split("/")
        action_names = {segment.split("=", 1)[0].removesuffix(".php") for segment in segments}
        if ACTION_SEGMENTS.intersection(action_names) or "." in segments or ".." in segments:
            return None
        if PROTECTED_FILE.search(decoded):
            return None
        file_path = decoded.rstrip("/").lower()
        if SKIP_EXT.search(file_path) and (not metadata or not file_path.endswith(METADATA_SUFFIX)):
            return None
        host = f"[{origin[1]}]" if ":" in origin[1] else origin[1]
        netloc = host if origin[2] == (443 if origin[0] == "https" else 80) else f"{host}:{origin[2]}"
        return parse.urlunsplit((origin[0], netloc, normalized_path(path), "", ""))
    except (UnicodeError, ValueError):
        return None


def fetch(url, timeout=15, max_bytes=8_000_000, *, metadata=False):
    """Make one GET request, returning full headers and a bounded body."""
    class NoRedirect(request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None

    opener = request.build_opener(NoRedirect)
    # CrawlRequests validates every URL before reaching the transport.
    req = request.Request(url, headers={  # noqa: S310
        "User-Agent": USER_AGENT,
        "Accept": "*/*" if metadata else "text/html,application/xhtml+xml",
        "Accept-Encoding": "gzip",
    })
    t = time.monotonic()
    try:
        try:
            response = opener.open(req, timeout=timeout)
        except error.HTTPError as exc:
            response = exc
        with response:
            status, headers = response.status, response.headers
            ctype = headers.get("Content-Type", "").partition(";")[0].strip().lower()
            body = b""
            attachment = headers.get("Content-Disposition", "").strip().lower().startswith("attachment")
            metadata_body = (metadata and ctype not in HTML_TYPES
                             and (not ctype or ctype.startswith("text/") or "xml" in ctype
                                  or url.lower().endswith(".xml.gz")))
            if status == 200 and not attachment and (metadata_body or (not metadata and ctype in HTML_TYPES)):
                body = response.read(max_bytes + 1)
                if len(body) <= max_bytes and (
                    headers.get("Content-Encoding", "").lower() == "gzip" or body.startswith(b"\x1f\x8b")
                ):
                    with gzip.GzipFile(fileobj=io.BytesIO(body)) as zipped:
                        body = zipped.read(max_bytes + 1)
            ms = int((time.monotonic() - t) * 1000)
            if len(body) > max_bytes:
                return status, headers, b"", ms, "body_limit"
            return status, headers, body, ms, None
    except (OSError, EOFError, HTTPException, ValueError, ZlibError) as exc:
        return None, {}, b"", int((time.monotonic() - t) * 1000), type(exc).__name__


def pattern_matches(pattern, path):
    """Match robots.txt * and trailing $ without regex backtracking."""
    anchored = pattern.endswith("$")
    parts = pattern.removesuffix("$").split("*")
    if not path.startswith(parts[0]):
        return False
    if len(parts) == 1:
        return not anchored or path == parts[0]
    start = len(parts[0])
    end = len(path)
    if anchored:
        if not path.endswith(parts[-1]):
            return False
        end -= len(parts[-1])
        parts.pop()
    for part in parts[1:]:
        if not part:
            continue
        start = path.find(part, start, end)
        if start < 0:
            return False
        start += len(part)
    return start <= end


def normalized_path(value):
    def normalize_escape(match):
        char = chr(int(match[1], 16))
        return char if char in UNRESERVED else match[0].upper()

    return ESCAPE.sub(normalize_escape, parse.quote(value, safe="/%:@!$&'()*+,;=?-._~"))


class Robots:
    def __init__(self, text):
        self.sitemaps = []
        self.groups = []
        agents, directives = [], []
        for line in text.splitlines():
            key, sep, value = line.split("#", 1)[0].partition(":")
            key, value = key.strip().lower(), value.strip()
            if not sep or not value:
                continue
            if key == "sitemap":
                self.sitemaps.append(value)
            elif key == "user-agent":
                if directives:
                    self.groups.append((agents, directives))
                    agents, directives = [], []
                agents.append(value.lower())
            elif agents and key in ("allow", "disallow", "crawl-delay", "request-rate"):
                directives.append((key, value))
        if agents:
            self.groups.append((agents, directives))

    def directives(self, user_agent):
        scores = [
            (max((0 if agent == "*" else len(agent) for agent in agents
                  if agent == "*" or user_agent.lower().split("/", 1)[0] == agent), default=-1), directives)
            for agents, directives in self.groups
        ]
        best = max((score for score, _ in scores), default=-1)
        return [item for score, rules in scores if score == best and best >= 0 for item in rules]

    def can_fetch(self, user_agent, url):
        p = parse.urlsplit(url)
        path = normalized_path((p.path or "/") + ("?" + p.query if p.query else ""))
        rules = ((key, normalized_path(value)) for key, value in self.directives(user_agent)
                 if key in ("allow", "disallow"))
        matches = ((len(pattern), key == "allow") for key, pattern in rules if pattern_matches(pattern, path))
        return max(matches, default=(0, True))[1]

    def delay(self):
        intervals = [0.0]
        for key, value in self.directives(USER_AGENT):
            if key == "crawl-delay" and re.fullmatch(r"\d{1,6}(\.\d{1,3})?", value):
                intervals.append(float(value))
            if key == "request-rate" and re.fullmatch(r"[1-9]\d{0,5}/\d{1,6}", value):
                requests, seconds = map(int, value.split("/"))
                intervals.append(seconds / requests)
        return max(intervals)


def x_robots_fields(headers):
    if hasattr(headers, "get_all"):
        return headers.get_all("X-Robots-Tag") or []
    return [value for key, value in headers.items() if key.lower() == "x-robots-tag"]


def has_noindex(values, *, header=False):
    """Check generic and Googlebot-scoped directives against exact tokens."""
    for value in values:
        scope = ""
        for part in value.lower().split(","):
            part = part.strip()
            if header:
                prefix, separator, rest = part.partition(":")
                if separator and re.fullmatch(r"[a-z][a-z0-9_.-]*", prefix.strip()):
                    if prefix.strip() not in ROBOTS_VALUE_DIRECTIVES:
                        scope, part = prefix.strip(), rest.strip()
            if scope in ("", "googlebot") and part in ("noindex", "none"):
                return True
    return False


def canonical_urls(page, base):
    urls = []
    for value in page.canonical:
        if not value.strip():
            continue
        joined = join_url(base, value.strip())
        try:
            url_origin(joined)
        except ValueError:
            continue
        if not any(c.isspace() or ord(c) < 32 for c in joined):
            urls.append(joined)
    return urls


def page_depths(home, links, redirects):
    """Shortest HTML link paths from home, with automatic redirects costing zero clicks."""
    depth = {home: 0}
    pending = deque([home])
    while pending:
        url = pending.popleft()
        target = redirects.get(url)
        if target and depth.get(target, float("inf")) > depth[url]:
            depth[target] = depth[url]
            pending.appendleft(target)
        for target in links.get(url, ()):
            step = depth[url] + 1
            if depth.get(target, float("inf")) > step:
                depth[target] = step
                pending.append(target)
    return depth


CHALLENGE_TITLE = re.compile(
    rb"<title\b[^>]*>\s*(?:verify (?:that )?you are (?:a )?human|just a moment(?:\.{3})?|"
    rb"attention required!?|access denied)(?:\s*[|:-]\s*cloudflare)?\s*</title\s*>", re.I
)


class CrawlRequests:
    """Shared request scope, rate limit and budget, including redirects and metadata."""
    def __init__(self, start, delay, timeout, limit):
        self.origin = url_origin(start)
        self.delay = delay
        self.timeout = timeout
        self.limit = limit
        self.count = 0
        self.previous_request = None
        self.stop_reason = None
        self.robots: Optional[Robots] = None

    def follow(self, url, *, metadata=False, hops=5):
        chain = []
        cur = public_url(url, self.origin, metadata=metadata)
        for _ in range(hops + 1):
            err = self.stop_reason
            if not err and not cur:
                err = "redirect_out_of_scope" if chain else "url_out_of_scope"
            if not err and self.robots and not self.robots.can_fetch(USER_AGENT, cur):
                err = "robots" if not chain else "redirect_blocked_by_robots"
            if not err and any(c["url"] == cur for c in chain):
                err = "redirect_loop"
            if not err and self.count >= self.limit:
                self.stop_reason = err = "request_budget"
            if err:
                if chain:
                    chain[-1]["error"] = err
                else:
                    chain.append({"url": url, "status": None, "ms": 0, "error": err})
                return chain, {}, b""
            if self.previous_request is not None:
                time.sleep(max(0, self.delay - (time.monotonic() - self.previous_request)))
            self.previous_request = time.monotonic()
            self.count += 1
            byte_limit = 512_000 if self.robots is None else 8_000_000
            st, hd, body, ms, err = fetch(cur, timeout=self.timeout, max_bytes=byte_limit, metadata=metadata)
            chain.append({"url": cur, "status": st, "ms": ms, "error": err})
            if (st in (401, 403, 429, 503) or hd.get("cf-mitigated", "").lower() == "challenge"
                    or (st == 200 and not metadata and CHALLENGE_TITLE.search(body[:65536]))):
                self.stop_reason = f"HTTP {st}" if st in (401, 403, 429, 503) else "challenge"
                chain[-1]["error"] = self.stop_reason
            if st not in REDIRECTS:
                return chain, hd, body
            if not hd.get("Location"):
                chain[-1]["error"] = "redirect_missing_location"
                return chain, hd, body
            cur = public_url(join_url(cur, hd["Location"]), self.origin, metadata=metadata)
        chain[-1]["error"] = "redirect_limit"
        return chain, {}, b""


def read_sitemaps(start, robots, client, limit=50):
    files, urls, problems = set(), [], []
    seeds = robots.sitemaps or ["/sitemap.xml", "/sitemap_index.xml"]
    todo = deque(seeds)
    while todo and len(files) < limit and not client.stop_reason:
        raw = todo.popleft()
        sm = public_url(join_url(start, raw), client.origin, metadata=True)
        if not sm:
            problems.append({"sitemap": None, "status": None, "error": "out_of_scope"})
            continue
        if sm in files:
            continue
        files.add(sm)
        chain, _, body = client.follow(sm, metadata=True)
        status, err = chain[-1]["status"], chain[-1]["error"]
        if status != 200 or err or not body:
            problems.append({"sitemap": sm, "status": status, "error": err or ("unusable_sitemap" if status == 200 else None)})
            continue
        try:
            root = ET.fromstring(body)
            kind = root.tag.rsplit("}", 1)[-1]
            if kind not in {"sitemapindex", "urlset"}:
                raise ValueError("unexpected sitemap root")
            locs = [node.text.strip() for node in root.findall("./{*}sitemap/{*}loc" if kind == "sitemapindex" else "./{*}url/{*}loc") if node.text]
        except (ET.ParseError, ValueError, LookupError):
            problems.append({"sitemap": sm, "status": status, "error": "invalid_xml"})
            continue
        if kind == "sitemapindex":
            todo.extend(locs)
        else:
            urls.extend(locs)
    if todo and not client.stop_reason:
        problems.append({"sitemap": None, "status": None, "error": "sitemap_limit"})
    return files, urls, problems


def main():
    ap = argparse.ArgumentParser(description="Crawl public same-origin HTML or a supplied sample.")
    ap.add_argument("start")
    ap.add_argument("--out", required=True)
    ap.add_argument("--max", type=int, default=300, help="maximum distinct page URLs (default: 300)")
    ap.add_argument("--workers", type=int, choices=[1], default=1, help="one worker to limit server load")
    ap.add_argument("--delay", type=float, default=0.5, help="minimum seconds between requests (at least 0.5)")
    ap.add_argument("--max-requests", type=int, default=450, help="total budget, including metadata and redirects (default: 450)")
    ap.add_argument("--timeout", type=float, default=15, help="network timeout in seconds per request (default: 15)")
    ap.add_argument("--url-list", help="read only listed pages, one URL or root-relative path per line")
    ap.add_argument("--obey-robots", action="store_true", help="accepted for compatibility, always enabled")
    a = ap.parse_args()
    if a.max < 1 or a.max_requests < 1:
        ap.error("--max and --max-requests must be positive")
    if not math.isfinite(a.delay) or a.delay < 0.5 or not math.isfinite(a.timeout) or not 0 < a.timeout <= 60:
        ap.error("use a finite --delay of at least 0.5 and --timeout between 0 and 60")
    start = a.start if "://" in a.start else "https://" + a.start
    try:
        client = CrawlRequests(start, a.delay, a.timeout, a.max_requests)
        start = public_url(start, client.origin)
    except ValueError:
        ap.error("start must be a public HTTP(S) URL without credentials or action parameters")
    if not start:
        ap.error("start must be a public HTTP(S) URL without credentials or action parameters")

    sample = a.url_list is not None
    selected = []
    rejected_urls = 0
    if sample:
        try:
            with open(a.url_list, encoding="utf-8-sig") as f:
                selected = [line for raw in f if (line := raw.strip()) and not line.startswith("#")]
        except OSError as exc:
            ap.error(f"cannot read --url-list: {exc}")
        reviewed = [public_url(join_url(start, raw), client.origin) for raw in selected
                    if raw.startswith(("https://", "http://")) or (raw.startswith("/") and not raw.startswith("//"))]
        accepted = [url for url in reviewed if url]
        rejected_urls = len(selected) - len(accepted)
        selected = accepted
        if not selected:
            ap.error("--url-list contains no accepted public same-origin pages")
    if any(os.path.lexists(os.path.join(a.out, f)) for f in ("summary.json", "pages.jsonl")):
        ap.error("Select a new output folder to preserve previous evidence")
    os.makedirs(a.out, mode=0o700, exist_ok=True)

    home = start
    host = parse.urlsplit(home).netloc.lower()
    robots_url = parse.urljoin(home, "/robots.txt")
    rob_chain, rob_headers, rb = client.follow(robots_url, metadata=True)
    robots_status = rob_chain[-1]["status"]
    robots_txt = rb.decode("utf-8-sig", "replace") if robots_status == 200 else ""
    robot_type = rob_headers.get("Content-Type", "").partition(";")[0].strip().lower()
    if (rob_chain[-1]["error"] or robots_status not in (200, 404, 410)
            or (robots_status == 200 and (robot_type not in ("", "text/plain")
                or rob_headers.get("Content-Disposition", "").strip().lower().startswith("attachment")
                or robots_txt.lstrip().startswith("<")))):
        client.stop_reason = client.stop_reason or "robots_unavailable"
    robots = Robots(robots_txt)
    client.robots = robots
    client.delay = max(client.delay, robots.delay())
    if client.delay > 60:
        client.stop_reason = "robots_delay_over_60_seconds"
    sm_files, sm_urls, sm_problems = read_sitemaps(home, robots, client)
    in_sitemap = {p for u in sm_urls if (p := public_url(u, client.origin))}

    q = deque()
    seen = set()
    links = defaultdict(set)
    inlinks = defaultdict(set)
    redirects = {}
    records = {}
    ext_links = Counter()
    limit_reached = False

    def add(u):
        nonlocal rejected_urls, limit_reached
        u = public_url(u, client.origin)
        if not u:
            rejected_urls += 1
            return
        if u in seen:
            return
        if len(seen) >= a.max:
            limit_reached = True
            return
        seen.add(u)
        q.append(u)

    if sample:
        for raw in selected:
            add(raw)
    else:
        add(home)
        for u in sorted(in_sitemap):
            add(u)

    while q:
        u = q.popleft()
        if client.stop_reason or not robots.can_fetch(USER_AGENT, u):
            records[u] = {"url": u, "initial_status": None, "html_checked": False,
                          "skipped": client.stop_reason or "robots", "in_sitemap": u in in_sitemap,
                          "robots_blocked_googlebot": None if client.stop_reason else not robots.can_fetch("Googlebot", u)}
            continue
        ch, hdr, body = client.follow(u)
        final = ch[-1]
        rec = {"url": u, "initial_status": ch[0]["status"], "status": final["status"],
               "final_url": final["url"] if len(ch) > 1 else None,
               "redirects": [c["status"] for c in ch[:-1]], "ms": sum(c.get("ms") or 0 for c in ch),
               "error": final.get("error"), "in_sitemap": u in in_sitemap, "html_checked": False,
               "robots_blocked_googlebot": not robots.can_fetch("Googlebot", u)}
        if rec["initial_status"] in REDIRECTS:
            rec["redirect_chain"] = ch
        ctype = hdr.get("Content-Type", "").partition(";")[0].strip().lower()
        rec["content_type"] = ctype
        header_robots = x_robots_fields(hdr)
        rec["x_robots_tag"] = ", ".join(header_robots) or None
        rec["bytes"] = len(body)
        rec["server"] = hdr.get("Server")
        rec["cf_ray"] = bool(hdr.get("CF-Ray"))
        page = None
        if final["status"] == 200 and not final.get("error"):
            if ctype not in HTML_TYPES:
                rec["html_unavailable"] = "non_html_200"
            elif not body.strip():
                rec["html_unavailable"] = "empty_html_200"
            else:
                pg = Page()
                try:
                    pg.feed(body.decode("utf-8", "replace"))
                    pg.close()
                except (AssertionError, ValueError):
                    rec["html_unavailable"] = "invalid_html"
                else:
                    page = pg
        if page is not None:
            rec["html_checked"] = True
            if u != final["url"]:
                redirects[u] = final["url"]
            page_text = " ".join(" ".join(page.text).split())
            words = len(re.findall(r"\w+", page_text))
            meta_directives = page.meta.get("robots", []) + page.meta.get("googlebot", [])
            meta_robots = ",".join(meta_directives).lower()
            types = []
            for blob in page.jsonld:
                try:
                    d = json.loads(blob)
                    stack = d if isinstance(d, list) else [d]
                    while stack:
                        x = stack.pop()
                        if isinstance(x, dict):
                            t = x.get("@type")
                            types += t if isinstance(t, list) else ([t] if t else [])
                            stack += [v for v in x.values() if isinstance(v, (dict, list))]
                        elif isinstance(x, list):
                            stack += x
                except (ValueError, RecursionError):
                    types.append("INVALID_JSON")
            base = join_url(final["url"], page.base) if page.base else final["url"]
            if not base.startswith(("http://", "https://")):
                base = final["url"]
            internal, external, nofollow_int = [], 0, 0
            for href, rel in page.links:
                if href.startswith(("mailto:", "tel:", "javascript:", "#")):
                    continue
                try:
                    full = parse.urljoin(base, href.split("#")[0])
                    ph = parse.urlsplit(full).hostname
                except ValueError:
                    continue
                link = public_url(full, client.origin)
                if link:
                    internal.append(link)
                    if "nofollow" in rel.split():
                        nofollow_int += 1
                elif ph and ph != client.origin[1]:
                    external += 1
                    ext_links[ph] += 1
            canon = canonical_urls(page, base)
            rec.update({
                "title": (page.title or "").strip() or None, "title_count": page.title_count,
                "description": (page.meta.get("description") or [None])[0], "description_count": len(page.meta.get("description", [])),
                "meta_robots": meta_robots or None, "noindex": has_noindex(meta_directives) or has_noindex(header_robots, header=True),
                "canonical": canon[0] if canon else None, "canonical_count": len(page.canonical),
                "canonical_invalid_count": len(page.canonical) - len(canon),
                "h1": page.h1[:5], "h1_count": len(page.h1), "h2_count": page.h2, "words": words,
                "text_hash": hashlib.md5(page_text.lower().encode()).hexdigest() if words > 30 else None,
                "lang": page.lang, "hreflang": page.hreflang[:50], "jsonld_types": sorted(set(map(str, types))),
                "og_title": (page.meta.get("og:title") or [None])[0], "og_image": (page.meta.get("og:image") or [None])[0],
                "twitter_card": (page.meta.get("twitter:card") or [None])[0], "viewport": bool(page.meta.get("viewport")),
                "imgs": page.imgs, "imgs_no_alt": len(page.imgs_no_alt), "internal_links": len(internal),
                "unique_internal_links": len(set(internal)), "external_links": external, "nofollow_internal": nofollow_int,
                "amphtml": page.amphtml,
                "mixed_content": len(re.findall(rb'src=["\']http://', body)) if final["url"].startswith("https") else 0,
            })
            source = final["url"]
            for link in sorted(set(internal)):
                if not sample:
                    add(link)
                if link in seen and link != source:
                    links[source].add(link)
                    inlinks[link].add(source)
        records[u] = rec

    pages = list(records.values())
    depth = {} if sample else page_depths(home, links, redirects)
    for p in pages:
        p["inlinks"] = len(inlinks.get(p["url"], ()))
        p["depth"] = depth.get(p["url"])
    with open(os.path.join(a.out, "pages.jsonl"), "x", encoding="utf-8") as f:
        for p in sorted(pages, key=lambda x: x["url"]):
            f.write(json.dumps(p) + "\n")

    html = [p for p in pages if p.get("initial_status") == 200 and p["html_checked"]]
    idx = [p for p in html if not p.get("noindex") and not p.get("robots_blocked_googlebot")
           and not p.get("canonical_invalid_count") and p.get("canonical_count", 0) <= 1
           and (not p.get("canonical") or public_url(p["canonical"], client.origin) == p["url"])]
    incomplete_pages = any(
        p.get("skipped") or p.get("error") or p.get("html_unavailable")
        or p.get("status") not in (200, 404, 410)
        for p in pages
    )
    partial = sample or limit_reached or bool(client.stop_reason or sm_problems) or incomplete_pages

    def dupes(key):
        g = defaultdict(list)
        for p in idx:
            v = p.get(key)
            if v: g[v.strip().lower() if isinstance(v, str) else v].append(p["url"])
        return [{"value": k, "urls": v} for k, v in sorted(g.items(), key=lambda x: -len(x[1])) if len(v) > 1]
    tmpl = defaultdict(list)
    for p in idx:
        seg = parse.urlsplit(p["url"]).path.strip("/").split("/")
        tmpl["/" + seg[0] + "/*" if len(seg) > 1 else "/" + seg[0]].append(p)
    thin = []
    for t, ps in tmpl.items():
        if partial or len(ps) < 4: continue
        med = sorted(x["words"] for x in ps)[len(ps) // 2]
        thin += [{"url": x["url"], "words": x["words"], "template": t, "template_median": med} for x in ps if x["words"] < 0.25 * med]
    linked = set(inlinks) | set(depth)
    linked.update(target for url, target in redirects.items() if url in inlinks)
    broken_links = defaultdict(list)
    for p in pages:
        if p.get("status") in (404, 410) and not p.get("error"):
            for src in inlinks.get(p["url"], ()): broken_links[p["url"]].append(src)
    redirect_targets = [p for p in pages if p.get("initial_status") in REDIRECTS and p.get("inlinks")]

    summary = {
        "start": start, "home": home, "host": host, "crawled_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "limit_reached": limit_reached, "max": a.max, "mode": "sample" if sample else "discovery",
        "partial": partial, "requests": client.count, "max_requests": a.max_requests,
        "stop_reason": client.stop_reason, "rejected_page_urls": rejected_urls,
        "robots_status": robots_status, "robots_error": rob_chain[-1]["error"],
        "skipped_pages": dict(Counter(p["skipped"] for p in pages if "skipped" in p)),
        "robots_txt": robots_txt[:5000], "sitemaps": sorted(sm_files), "sitemap_problems": sm_problems, "sitemap_urls": len(in_sitemap),
        "fetched": sum(p.get("status") is not None for p in pages), "checked": len(pages), "html_200": len(html), "indexable": len(idx),
        "status_counts": dict(Counter(str(p.get("status")) for p in pages)),
        "initial_status_counts": dict(Counter(str(p.get("initial_status")) for p in pages)),
        "html_unavailable": dict(Counter(p["html_unavailable"] for p in pages if "html_unavailable" in p)),
        "templates": {t: len(ps) for t, ps in sorted(tmpl.items(), key=lambda x: -len(x[1]))},
        "depth_counts": dict(Counter(str(p.get("depth")) for p in pages)),
        "problems": {
            "non_200_in_sitemap": [
                {"url": p["url"], "status": p["initial_status"]} for p in pages
                if p.get("in_sitemap") and p["initial_status"] not in ({None, 200} | REDIRECTS) and not p.get("error")
            ],
            "sitemap_redirects": [
                {"url": p["url"], "status": p["initial_status"], "final_status": p.get("status"),
                 "to": p.get("final_url"), "error": p.get("error")}
                for p in pages if p.get("in_sitemap") and p["initial_status"] in REDIRECTS
            ],
            "noindex_in_sitemap": [p["url"] for p in html if p.get("in_sitemap") and p.get("noindex")],
            "canonicalised_in_sitemap": [{"url": p["url"], "canonical": p["canonical"]} for p in html if p.get("in_sitemap") and p.get("canonical") and public_url(p["canonical"], client.origin) != p["url"]],
            "indexable_not_in_sitemap": [p["url"] for p in idx if not sm_problems and sm_files and not p.get("in_sitemap")],
            "orphans_in_sitemap": [p["url"] for p in idx if not partial and p.get("in_sitemap") and p["url"] not in linked],
            "unreachable_in_sitemap": [p["url"] for p in idx if not partial and p.get("in_sitemap")
                                       and p["url"] not in depth and p["url"] in linked],
            "broken_internal_links": [{"url": u, "status": next((p.get("status") for p in pages if p["url"] == u), None), "linked_from": sorted(s)[:20], "sources": len(s)} for u, s in broken_links.items()],
            "redirected_internal_links": [{"url": p["url"], "hops": p["redirects"], "to": p.get("final_url"), "sources": p["inlinks"]} for p in redirect_targets],
            "missing_title": [p["url"] for p in idx if not p.get("title")],
            "multiple_titles_or_descriptions": [p["url"] for p in idx if (p.get("title_count") or 0) > 1 or (p.get("description_count") or 0) > 1],
            "missing_description": [p["url"] for p in idx if not p.get("description")],
            "duplicate_titles": dupes("title"), "duplicate_descriptions": dupes("description"), "duplicate_content": dupes("text_hash"),
            "missing_h1": [p["url"] for p in idx if not p.get("h1_count")],
            "invalid_canonicals": [p["url"] for p in html if p.get("canonical_invalid_count")],
            "multiple_canonicals": [p["url"] for p in html if (p.get("canonical_count") or 0) > 1],
            "canonical_other_host": [{"url": p["url"], "canonical": p["canonical"]} for p in html if p.get("canonical") and parse.urlsplit(p["canonical"]).netloc.lower() != host],
            "thin_vs_template": thin,
            "deep_pages": [{"url": p["url"], "depth": p["depth"]} for p in idx if not partial and isinstance(p.get("depth"), int) and p["depth"] > 3],
            "blocked_for_googlebot": [p["url"] for p in pages if p.get("robots_blocked_googlebot")],
            "images_without_alt": sorted([{"url": p["url"], "count": p["imgs_no_alt"], "of": p["imgs"]} for p in idx if p.get("imgs_no_alt")], key=lambda x: -x["count"])[:100],
            "no_og_image": [p["url"] for p in idx if not p.get("og_image")],
            "no_viewport": [p["url"] for p in idx if not p.get("viewport")],
            "mixed_content": [p["url"] for p in html if p.get("mixed_content")],
            "slow_html": sorted([{"url": p["url"], "ms": p["ms"]} for p in html if p.get("ms", 0) > 1500], key=lambda x: -x["ms"])[:50],
            "large_html": [{"url": p["url"], "bytes": p["bytes"]} for p in html if p.get("bytes", 0) > 2_000_000],
            "errors": [{"url": p["url"], "error": p.get("error")} for p in pages if p.get("error")],
        },
        "jsonld_types": dict(Counter(t for p in idx for t in p.get("jsonld_types", []))),
        "top_external_hosts": ext_links.most_common(20),
    }
    summary["counts"] = {k: len(v) for k, v in summary["problems"].items()}
    with open(os.path.join(a.out, "summary.json"), "x") as f: json.dump(summary, f, indent=1)
    fields = ("mode", "partial", "fetched", "indexable", "requests", "sitemap_urls", "status_counts",
              "limit_reached", "stop_reason", "skipped_pages", "html_unavailable", "initial_status_counts", "counts")
    print(json.dumps({key: summary[key] for key in fields}, indent=1))


if __name__ == "__main__":
    main()

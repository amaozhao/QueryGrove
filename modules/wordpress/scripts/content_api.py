#!/usr/bin/env python3
"""Conservative WordPress/WooCommerce content API client.

The CLI intentionally defaults to a dry run.  Credentials live outside profiles,
redirects are refused, writes are serialized, and every write is read back before
it is reported as verified.
"""

from __future__ import annotations

import argparse
import base64
import copy
import hashlib
import html
import importlib.util
import json
import mimetypes
import os
import re
import socket
import ssl
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, MutableMapping, Optional, Tuple


TRANSIENT_CODES = {429, 500, 502, 503, 504}
ACTIVE_STATUSES = {"publish", "private", "future"}
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
SUPPORTED = {
    "post", "post_category", "post_tag", "media", "product",
    "product_category", "product_tag", "product_attribute",
    "attribute_term", "variation",
}
STATUS_RESOURCES = {"post", "product", "variation"}
MEDIA_MIMES = {
    ".webp": "image/webp", ".png": "image/png", ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg", ".gif": "image/gif", ".pdf": "application/pdf",
    ".zip": "application/zip", ".txt": "text/plain",
}
MEDIA_METADATA_FIELDS = {"alt_text", "title", "caption", "description"}
_REST_PATHS = (
    re.compile(r"^/wp-json/wp/v2/(?:posts|categories|tags|media)(?:/[1-9][0-9]*)?$"),
    re.compile(r"^/wp-json/wp/v2/product/[1-9][0-9]*$"),
    re.compile(r"^/wp-json/wp/v2/book-author(?:/[1-9][0-9]*)?$"),
    re.compile(r"^/wp-json/wc/v3/products(?:/[1-9][0-9]*)?$"),
    re.compile(r"^/wp-json/wc/v3/products/(?:categories|tags)(?:/[1-9][0-9]*)?$"),
    re.compile(r"^/wp-json/wc/v3/products/attributes(?:/[1-9][0-9]*)?$"),
    re.compile(r"^/wp-json/wc/v3/products/attributes/[1-9][0-9]*/terms(?:/[1-9][0-9]*)?$"),
    re.compile(r"^/wp-json/wc/v3/products/[1-9][0-9]*/variations(?:/[1-9][0-9]*)?$"),
    re.compile(r"^/wp-json/wp-abilities/v1/abilities$"),
    re.compile(r"^/wp-json/wp-abilities/v1/abilities/siteseo-posts/seo-data-(?:get|update)(?:/run)?$"),
)
_SEO_ACTIONS = {"siteseo_save_universal_metabox", "siteseo_refresh_analysis"}
_REST_NONCE_QUERY = "action=rest-nonce"
_REST_NONCE_RE = re.compile(r"^[A-Za-z0-9]{8,32}$")
_TERM_SEO_TABS = {"title-settings", "social-settings"}


class ContentAPIError(RuntimeError):
    """A safe-to-display API error (never includes response bodies/secrets)."""


class UncertainWriteError(ContentAPIError):
    """A write may have reached the server; callers must reconcile before retry."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


def _origin(url: str) -> Tuple[str, str, int]:
    p = urllib.parse.urlsplit(url)
    port = p.port or (443 if p.scheme == "https" else 80)
    return p.scheme.lower(), (p.hostname or "").lower(), port


def _json_load(path: Path) -> Any:
    try:
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError) as exc:
        raise ContentAPIError(f"cannot read JSON file: {path}") from exc


def _atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(value, fh, ensure_ascii=False, indent=2, sort_keys=True)
            fh.write("\n")
        os.replace(tmp, path)
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass


def _safe_scalar(value: Any) -> str:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return html.escape("" if value is None else str(value), quote=True)
    raise ContentAPIError("template references must resolve to scalar values")


def _walk(obj: Any, dotted: str) -> Any:
    cur = obj
    for part in dotted.split("."):
        if not part or not isinstance(cur, Mapping) or part not in cur:
            raise ContentAPIError(f"unresolved reference: {dotted}")
        cur = cur[part]
    return cur


_TPL = re.compile(r"\{\{\s*([A-Za-z0-9_.-]+)\s*\}\}")


def resolve_refs(value: Any, results: Mapping[str, Any]) -> Any:
    if isinstance(value, list):
        return [resolve_refs(v, results) for v in value]
    if not isinstance(value, dict):
        return value
    if set(value) == {"$ref"}:
        ref = value["$ref"]
        if not isinstance(ref, str):
            raise ContentAPIError("$ref must be a string")
        return copy.deepcopy(_walk(results, ref))
    if set(value) == {"$html_template"}:
        template = value["$html_template"]
        if not isinstance(template, str):
            raise ContentAPIError("$html_template must be a string")
        return _TPL.sub(lambda m: _safe_scalar(_walk(results, m.group(1))), template)
    if "$ref" in value or "$html_template" in value:
        raise ContentAPIError("reference objects may not contain other keys")
    return {k: resolve_refs(v, results) for k, v in value.items()}


def redact_output(value: Any) -> Any:
    """Recursively redact credential-like fields from user-facing CLI output."""
    if isinstance(value, list):
        return [redact_output(item) for item in value]
    if not isinstance(value, Mapping):
        return value
    redacted = {}
    exact = {
        "authorization", "authentication", "auth", "auth_key", "api_key",
        "consumer_key", "consumer_secret", "application_password",
    }
    sensitive_parts = {"password", "cookie", "nonce", "token", "secret", "auth"}
    for key, item in value.items():
        normalized = re.sub(r"[^a-z0-9]+", "_", str(key).lower()).strip("_")
        parts = set(normalized.split("_")) if normalized else set()
        if (normalized in exact or parts & sensitive_parts or
                normalized.startswith("cookie") or normalized.endswith("cookie")):
            redacted[key] = "[REDACTED]"
        else:
            redacted[key] = redact_output(item)
    return redacted


def _normalize_blocks(text: str) -> str:
    """Normalize JSON whitespace inside Gutenberg block comments only."""
    def repl(match: re.Match) -> str:
        prefix, raw, suffix = match.group(1), match.group(2), match.group(3)
        try:
            packed = json.dumps(json.loads(raw), ensure_ascii=False,
                                sort_keys=True, separators=(",", ":"))
        except ValueError:
            return match.group(0)
        return prefix + packed + suffix
    text = re.sub(r"(<!--\s*wp:[^\s>]+\s+)(\{.*?\})(\s*(?:/)?-->)",
                  repl, text, flags=re.S)
    return text.replace("\r\n", "\n").strip()


def _actual_value(actual: Any, key: Optional[str], expected: Any) -> Any:
    if key in {"title", "content", "excerpt", "caption", "description"} and isinstance(actual, Mapping):
        if "raw" in actual:
            return actual["raw"]
        if "rendered" in actual:
            return actual["rendered"]
    if isinstance(expected, int) and isinstance(actual, Mapping) and "id" in actual:
        return actual["id"]
    return actual


def compare_subset(expected: Any, actual: Any, path: str = "") -> List[str]:
    """Compare write payloads with strict ordered arrays and recursive subsets."""
    mismatches: List[str] = []
    if isinstance(expected, Mapping):
        if not isinstance(actual, Mapping):
            return [path or "$"]
        for key, val in expected.items():
            here = f"{path}.{key}" if path else key
            if key not in actual:
                mismatches.append(here)
                continue
            got = _actual_value(actual[key], key, val)
            mismatches.extend(compare_subset(val, got, here))
        return mismatches
    if isinstance(expected, list):
        if not isinstance(actual, list) or len(expected) != len(actual):
            return [path or "$"]
        for idx, val in enumerate(expected):
            got = _actual_value(actual[idx], None, val)
            mismatches.extend(compare_subset(val, got, f"{path}[{idx}]"))
        return mismatches
    if isinstance(expected, str) and isinstance(actual, str):
        if "<!--" in expected and "wp:" in expected:
            if _normalize_blocks(expected) != _normalize_blocks(actual):
                mismatches.append(path or "$")
        elif expected != actual:
            mismatches.append(path or "$")
    elif expected != actual:
        mismatches.append(path or "$")
    return mismatches


class Client:
    def __init__(self, profile: dict):
        if not isinstance(profile, dict):
            raise ContentAPIError("profile must be a JSON object")
        if "username" in profile or "password" in profile or "cookie" in profile:
            raise ContentAPIError("secrets must not be stored directly in the profile")
        base = str(profile.get("base_url", "")).rstrip("/")
        parsed = urllib.parse.urlsplit(base)
        if parsed.scheme.lower() != "https" or not parsed.hostname:
            raise ContentAPIError("base_url must be an HTTPS origin")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ContentAPIError("base_url must not contain credentials/query/fragment")
        self.base_url = base
        self._base_origin = _origin(base)
        self.api_only = profile.get("api_only", False)
        if not isinstance(self.api_only, bool):
            raise ContentAPIError("api_only must be a boolean")
        self.rest_auth = str(profile.get("rest_auth", "basic")).lower()
        if self.rest_auth not in {"basic", "cookie"}:
            raise ContentAPIError("rest_auth must be basic or cookie")
        if self.api_only and self.rest_auth != "basic":
            raise ContentAPIError("API-only mode requires Basic REST authentication; Cookie auth is forbidden")
        self.timeout = float(profile.get("timeout", 30))
        self._profile_dir = Path(profile.get("_profile_dir", os.getcwd())).resolve()
        self.auth_file: Optional[Path] = None
        self.session_file: Optional[Path] = None
        self.username = ""
        self.password = ""
        self.cookie = ""
        self._rest_nonce: Optional[str] = None
        if profile.get("auth_file"):
            self.auth_file = self._resolve_external(profile["auth_file"])
            auth = _json_load(self.auth_file)
            if not isinstance(auth, dict):
                raise ContentAPIError("auth_file must contain a JSON object")
            auth_base = auth.get("base_url")
            if auth_base:
                try:
                    auth_parsed = urllib.parse.urlsplit(str(auth_base).rstrip("/"))
                    auth_origin = _origin(str(auth_base))
                except ValueError as exc:
                    raise ContentAPIError("invalid auth_file base_url") from exc
                if (auth_parsed.scheme.lower() != "https" or not auth_parsed.hostname or
                        auth_parsed.username or auth_parsed.password or auth_parsed.query or
                        auth_parsed.fragment or auth_origin != self._base_origin):
                    raise ContentAPIError("auth_file base_url does not match profile origin")
            wp_pair = (auth.get("username"), auth.get("password"))
            woo_pair = (auth.get("consumer_key"), auth.get("consumer_secret"))
            if all(wp_pair):
                self.username, self.password = map(str, wp_pair)
            elif all(woo_pair):
                self.username, self.password = map(str, woo_pair)
            elif any(wp_pair) or any(woo_pair):
                raise ContentAPIError("auth_file contains an incomplete credential pair")
        else:
            user_env = profile.get("username_env")
            pass_env = profile.get("password_env")
            if user_env and pass_env:
                self.username = os.environ.get(str(user_env), "")
                self.password = os.environ.get(str(pass_env), "")
        if profile.get("session_file"):
            self.session_file = self._resolve_external(profile["session_file"])
        if self.session_file and not self.api_only:
            session = _json_load(self.session_file)
            if not isinstance(session, dict):
                raise ContentAPIError("session_file must contain a JSON object")
            self.cookie = str(session.get("cookie", ""))
            if self.rest_auth == "cookie":
                session_base = session.get("base_url")
                if not session_base:
                    raise ContentAPIError(
                        "cookie REST authentication requires session_file base_url"
                    )
                try:
                    session_parsed = urllib.parse.urlsplit(str(session_base).rstrip("/"))
                    session_origin = _origin(str(session_base))
                except ValueError as exc:
                    raise ContentAPIError("invalid session_file base_url") from exc
                if (session_parsed.scheme.lower() != "https" or
                        not session_parsed.hostname or session_parsed.username or
                        session_parsed.password or session_parsed.query or
                        session_parsed.fragment or session_origin != self._base_origin):
                    raise ContentAPIError(
                        "session_file base_url does not match profile origin"
                    )
        if self.rest_auth == "cookie":
            if not self.session_file:
                raise ContentAPIError(
                    "cookie REST authentication requires session_file"
                )
            if not self.cookie:
                raise ContentAPIError(
                    "cookie REST authentication requires session_file cookie"
                )
        self.protected_files = {p.resolve() for p in
                                (self.auth_file, self.session_file) if p}
        profile_path = profile.get("_profile_path")
        if profile_path:
            self.protected_files.add(Path(profile_path).resolve())
        self._opener = urllib.request.build_opener(_NoRedirect())

    def _resolve_external(self, value: Any) -> Path:
        p = Path(str(value)).expanduser()
        if not p.is_absolute():
            p = self._profile_dir / p
        return p.resolve()

    def _url(self, path: str) -> str:
        if not isinstance(path, str) or not path.startswith("/") or path.startswith("//"):
            raise ContentAPIError("API path must be an origin-relative path")
        split = urllib.parse.urlsplit(path)
        if split.scheme or split.netloc or split.fragment:
            raise ContentAPIError("absolute/off-origin API URLs are forbidden")
        try:
            query_names = {key.lower() for key, _ in urllib.parse.parse_qsl(
                split.query, keep_blank_values=True, max_num_fields=200
            )}
        except ValueError as exc:
            raise ContentAPIError("invalid or excessive query parameters") from exc
        if query_names & {"consumer_key", "consumer_secret", "username", "password"}:
            raise ContentAPIError("credentials in query parameters are forbidden")
        lowered = split.path.lower().rstrip("/")
        if lowered in {"/wp-json", "/wp-json/"}:
            if split.query:
                raise ContentAPIError("REST discovery does not accept query parameters")
        elif lowered == "/wp-admin/admin.php":
            try:
                query = urllib.parse.parse_qs(split.query, keep_blank_values=True,
                                              strict_parsing=True, max_num_fields=4)
            except ValueError as exc:
                raise ContentAPIError("invalid SiteSEO metabox query") from exc
            post = query.get("post", [])
            page = query.get("page", [])
            if (set(query) != {"page", "post"} or page != ["siteseo-metabox-wizard"] or
                    len(post) != 1 or not post[0].isdigit() or int(post[0]) <= 0):
                raise ContentAPIError("only the exact SiteSEO metabox admin route is allowed")
        elif lowered == "/wp-admin/admin-ajax.php":
            if split.query and split.query != _REST_NONCE_QUERY:
                raise ContentAPIError(
                    "admin-ajax.php accepts only the exact REST nonce query"
                )
        elif lowered == "/wp-admin/term.php":
            try:
                query = urllib.parse.parse_qs(split.query, keep_blank_values=True,
                                              strict_parsing=True, max_num_fields=3)
            except ValueError as exc:
                raise ContentAPIError("invalid product category term query") from exc
            tag_id = query.get("tag_ID", [])
            if (set(query) != {"taxonomy", "tag_ID", "post_type"} or
                    query.get("taxonomy") != ["product_cat"] or
                    query.get("post_type") != ["product"] or
                    len(tag_id) != 1 or not tag_id[0].isdigit() or int(tag_id[0]) <= 0):
                raise ContentAPIError("only the exact product category term route is allowed")
        elif lowered == "/wp-admin/edit-tags.php":
            if split.query:
                raise ContentAPIError("product category term updates do not accept query parameters")
        elif not any(pattern.fullmatch(lowered) for pattern in _REST_PATHS):
            raise ContentAPIError("unsupported API route")
        url = self.base_url + path
        if _origin(url) != self._base_origin:
            raise ContentAPIError("off-origin API URL is forbidden")
        return url

    def _accepted_term_redirect(self, location: str, request_url: str,
                                form: Mapping[str, str]) -> bool:
        """Recognize only WordPress' narrow successful edited-term redirect."""
        if not location or location.startswith("//"):
            return False
        target = urllib.parse.urljoin(request_url, location)
        split = urllib.parse.urlsplit(target)
        if (split.fragment or split.username or split.password or
                _origin(target) != self._base_origin):
            return False
        base_path = urllib.parse.urlsplit(self.base_url).path.rstrip("/")
        term_path = (base_path + "/wp-admin/term.php").lower()
        list_path = (base_path + "/wp-admin/edit-tags.php").lower()
        try:
            query = urllib.parse.parse_qs(split.query, keep_blank_values=True,
                                          strict_parsing=True, max_num_fields=4)
        except ValueError:
            return False
        if split.path.lower() == term_path:
            return (
                set(query) == {"taxonomy", "tag_ID", "post_type", "message"} and
                query.get("taxonomy") == ["product_cat"] and
                query.get("tag_ID") == [form["tag_ID"]] and
                query.get("post_type") == ["product"] and
                query.get("message") == ["3"]
            )
        if split.path.lower() == list_path:
            if set(query) not in ({"taxonomy", "message"},
                                  {"taxonomy", "post_type", "message"}):
                return False
            return (
                query.get("taxonomy") == ["product_cat"] and
                query.get("message") == ["3"] and
                ("post_type" not in query or query.get("post_type") == ["product"])
            )
        return False

    def _get_rest_nonce(self) -> str:
        if self._rest_nonce:
            return self._rest_nonce
        payload = self.request(
            "/wp-admin/admin-ajax.php?" + _REST_NONCE_QUERY,
            method="GET",
            raw=True,
            session=True,
        )
        try:
            nonce = payload.decode("ascii")
        except (AttributeError, UnicodeDecodeError) as exc:
            raise ContentAPIError("invalid REST nonce response") from exc
        if not _REST_NONCE_RE.fullmatch(nonce):
            raise ContentAPIError("invalid REST nonce response")
        self._rest_nonce = nonce
        return nonce

    def request(self, path: str, data: Any = None, method: Optional[str] = None,
                raw: bool = False, session: bool = False,
                headers: Optional[Mapping[str, str]] = None) -> Any:
        if self.api_only and session:
            raise ContentAPIError("API-only mode forbids Cookie sessions and admin AJAX/form requests")
        url = self._url(path)
        safe_path = urllib.parse.urlsplit(path).path
        verb = (method or ("POST" if data is not None else "GET")).upper()
        if verb == "DELETE":
            raise ContentAPIError("DELETE requests are forbidden")
        admin_path = safe_path.lower()
        request_query = urllib.parse.urlsplit(path).query
        is_rest = admin_path == "/wp-json" or admin_path.startswith("/wp-json/")
        is_rest_nonce_request = (
            admin_path == "/wp-admin/admin-ajax.php" and
            request_query == _REST_NONCE_QUERY
        )
        if is_rest and session:
            raise ContentAPIError("REST authentication is selected by profile")
        if admin_path.rstrip("/") == "/wp-json" and verb not in {"GET", "OPTIONS"}:
            raise ContentAPIError("REST discovery supports only GET/OPTIONS")
        if admin_path == "/wp-admin/admin.php":
            if verb != "GET" or data is not None or not session:
                raise ContentAPIError("SiteSEO metabox requires an authenticated session GET")
        elif admin_path == "/wp-admin/term.php":
            if verb != "GET" or data is not None or not session:
                raise ContentAPIError("product category term editing requires a session GET")
        elif admin_path == "/wp-admin/edit-tags.php":
            if verb != "POST" or not session or not isinstance(data, bytes) or len(data) > 1048576:
                raise ContentAPIError("product category term updates require a bounded session POST form")
            try:
                pairs = urllib.parse.parse_qsl(data.decode("utf-8"), keep_blank_values=True,
                                               strict_parsing=True, max_num_fields=100)
            except (UnicodeDecodeError, ValueError) as exc:
                raise ContentAPIError("invalid product category term form") from exc
            values: Dict[str, List[str]] = {}
            for key, value in pairs:
                values.setdefault(key, []).append(value)
            required = {
                "action": "editedtag", "taxonomy": "product_cat", "post_type": "product",
            }
            if any(values.get(key) != [expected] for key, expected in required.items()):
                raise ContentAPIError("unsupported product category term update")
            tag_ids = values.get("tag_ID", [])
            if (len(tag_ids) != 1 or not tag_ids[0].isdigit() or int(tag_ids[0]) <= 0):
                raise ContentAPIError("product category term update requires one positive tag_ID")
            for nonce_name in ("_wpnonce", "siteseo_metabox_nonce"):
                nonce = values.get(nonce_name, [])
                if len(nonce) != 1 or not nonce[0].strip():
                    raise ContentAPIError(f"product category term update requires {nonce_name}")
            tabs = values.get("analysis_tabs", [])
            if len(tabs) != 1:
                raise ContentAPIError("product category term update requires analysis_tabs")
            try:
                decoded_tabs = json.loads(tabs[0])
            except (TypeError, ValueError) as exc:
                raise ContentAPIError("analysis_tabs must be valid JSON") from exc
            if (not isinstance(decoded_tabs, list) or not decoded_tabs or
                    any(not isinstance(tab, str) or tab not in _TERM_SEO_TABS
                        for tab in decoded_tabs) or
                    len(decoded_tabs) != len(set(decoded_tabs))):
                raise ContentAPIError(
                    "analysis_tabs must be a unique nonempty title/social subset"
                )
            term_form = {key: items[0] for key, items in values.items()
                         if len(items) == 1}
        elif admin_path == "/wp-admin/admin-ajax.php":
            if is_rest_nonce_request:
                if verb != "GET" or data is not None or not session or not raw:
                    raise ContentAPIError(
                        "REST nonce AJAX requires an authenticated raw GET"
                    )
            elif (verb != "POST" or not session or not isinstance(data, bytes) or
                  len(data) > 1048576):
                raise ContentAPIError("SiteSEO AJAX requires a bounded session POST form")
            else:
                try:
                    pairs = urllib.parse.parse_qsl(data.decode("utf-8"), keep_blank_values=True,
                                                   strict_parsing=True, max_num_fields=100)
                except (UnicodeDecodeError, ValueError) as exc:
                    raise ContentAPIError("invalid admin AJAX form") from exc
                actions = [value for key, value in pairs if key == "action"]
                if len(actions) != 1 or actions[0] not in _SEO_ACTIONS:
                    raise ContentAPIError("unsupported admin AJAX action")
        supplied = {str(k): str(v) for k, v in (headers or {}).items()}
        for forbidden in ("authorization", "cookie", "host", "x-wp-nonce"):
            if any(k.lower() == forbidden for k in supplied):
                raise ContentAPIError(f"caller-supplied {forbidden} header is forbidden")
        if session:
            if not self.cookie:
                raise ContentAPIError("session_file with a cookie is required")
            supplied["Cookie"] = self.cookie
        else:
            if urllib.parse.urlsplit(path).path.lower() == "/wp-admin/admin-ajax.php":
                raise ContentAPIError("admin-ajax.php requires session authentication")
            if is_rest and self.rest_auth == "cookie":
                supplied["Cookie"] = self.cookie
                supplied["X-WP-Nonce"] = self._get_rest_nonce()
            else:
                if not self.username or not self.password:
                    raise ContentAPIError("REST credentials are unavailable")
                token = base64.b64encode(f"{self.username}:{self.password}".encode()).decode()
                supplied["Authorization"] = "Basic " + token
        body: Optional[bytes]
        if data is None:
            body = None
        elif isinstance(data, bytes):
            body = data
            if admin_path in {"/wp-admin/admin-ajax.php", "/wp-admin/edit-tags.php"}:
                supplied.setdefault("Content-Type", "application/x-www-form-urlencoded")
        else:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            supplied.setdefault("Content-Type", "application/json; charset=utf-8")
        supplied.setdefault("Accept", "application/json")
        attempts = 3 if verb in {"GET", "OPTIONS"} else 1
        for attempt in range(attempts):
            req = urllib.request.Request(url, data=body, method=verb, headers=supplied)
            try:
                with self._opener.open(req, timeout=self.timeout) as response:
                    final = response.geturl()
                    if final != url or _origin(final) != self._base_origin:
                        raise ContentAPIError("redirected API response refused")
                    payload = response.read()
                    if not payload and verb in WRITE_METHODS:
                        raise UncertainWriteError(f"uncertain_write for {verb} {safe_path}")
                    if raw:
                        return payload
                    if not payload:
                        return None
                    try:
                        return json.loads(payload.decode("utf-8"))
                    except (UnicodeDecodeError, ValueError) as exc:
                        if verb in WRITE_METHODS:
                            raise UncertainWriteError(
                                f"uncertain_write for {verb} {safe_path}"
                            ) from None
                        raise ContentAPIError(f"non-JSON response from {safe_path}") from exc
            except urllib.error.HTTPError as exc:
                if 300 <= exc.code < 400:
                    if (admin_path == "/wp-admin/edit-tags.php" and
                            exc.code in {302, 303} and raw and
                            self._accepted_term_redirect(
                                exc.headers.get("Location", ""), url, term_form
                            )):
                        return b""
                    # All redirects outside the exact edited-term success route are errors.
                    raise ContentAPIError(f"redirect refused for {safe_path} (HTTP {exc.code})")
                if verb in {"GET", "OPTIONS"} and exc.code in TRANSIENT_CODES and attempt < 2:
                    time.sleep(0.2 * (attempt + 1))
                    continue
                if verb in WRITE_METHODS and exc.code >= 500:
                    raise UncertainWriteError(
                        f"uncertain_write for {verb} {safe_path} (HTTP {exc.code})"
                    ) from None
                raise ContentAPIError(f"HTTP {exc.code} for {verb} {safe_path}") from None
            except (urllib.error.URLError, TimeoutError, socket.timeout, ssl.SSLError) as exc:
                if verb in WRITE_METHODS:
                    raise UncertainWriteError(f"uncertain_write for {verb} {safe_path}") from None
                if attempt < 2:
                    time.sleep(0.2 * (attempt + 1))
                    continue
                raise ContentAPIError(f"network failure for {verb} {safe_path}") from None
        raise ContentAPIError(f"request failed for {verb} {safe_path}")

    def anonymous(self, url: str) -> bytes:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme.lower() != "https" or not parsed.hostname:
            raise ContentAPIError("media source URL must use HTTPS")
        req = urllib.request.Request(url, headers={"Accept": "*/*"})
        try:
            with self._opener.open(req, timeout=self.timeout) as response:
                if response.geturl() != url:
                    raise ContentAPIError("redirected media download refused")
                return response.read()
        except urllib.error.HTTPError as exc:
            raise ContentAPIError(f"HTTP {exc.code} reading media candidate") from None
        except (urllib.error.URLError, TimeoutError, socket.timeout, ssl.SSLError):
            raise ContentAPIError("network failure reading media candidate") from None


def _route(resource: str, obj_id: Optional[int] = None,
           product_id: Optional[int] = None,
           attribute_id: Optional[int] = None) -> str:
    if resource not in SUPPORTED:
        raise ContentAPIError(f"unsupported resource: {resource}")
    bases = {
        "post": "/wp-json/wp/v2/posts",
        "post_category": "/wp-json/wp/v2/categories",
        "post_tag": "/wp-json/wp/v2/tags",
        "media": "/wp-json/wp/v2/media",
        "product": "/wp-json/wc/v3/products",
        "product_category": "/wp-json/wc/v3/products/categories",
        "product_tag": "/wp-json/wc/v3/products/tags",
        "product_attribute": "/wp-json/wc/v3/products/attributes",
    }
    if resource == "attribute_term":
        if not attribute_id:
            raise ContentAPIError("attribute_term requires attribute_id")
        base = f"/wp-json/wc/v3/products/attributes/{int(attribute_id)}/terms"
    elif resource == "variation":
        if not product_id:
            raise ContentAPIError("variation requires product_id")
        base = f"/wp-json/wc/v3/products/{int(product_id)}/variations"
    else:
        base = bases[resource]
    return f"{base}/{int(obj_id)}" if obj_id is not None else base


def _paged(client: Client, path: str, params: Mapping[str, Any]) -> Iterable[dict]:
    page = 1
    while True:
        query = dict(params)
        query.update({"per_page": 100, "page": page})
        sep = "&" if "?" in path else "?"
        url = path + sep + urllib.parse.urlencode(query, doseq=True)
        try:
            rows = client.request(url)
        except ContentAPIError as exc:
            # WP/WC return 400 when page exceeds the collection.
            if page > 1 and "HTTP 400" in str(exc):
                return
            raise
        if not isinstance(rows, list):
            raise ContentAPIError(f"collection did not return a list: {path}")
        yield from rows
        if len(rows) < 100:
            return
        page += 1


def _norm_attr(value: str) -> str:
    value = value.strip().lower().replace(" ", "-")
    return value[3:] if value.startswith("pa_") else value


def _identity_match(resource: str, obj: Mapping[str, Any], match: Mapping[str, Any]) -> bool:
    if "sku" in match and str(obj.get("sku", "")) != str(match["sku"]):
        return False
    if "slug" in match:
        got, want = str(obj.get("slug", "")), str(match["slug"])
        if resource == "product_attribute":
            if _norm_attr(got) != _norm_attr(want):
                return False
        elif got != want:
            return False
    if "parent" in match and int(obj.get("parent", 0) or 0) != int(match["parent"] or 0):
        return False
    return True


def find_matches(client: Client, resource: str, match: Mapping[str, Any],
                 product_id: Optional[int] = None,
                 attribute_id: Optional[int] = None) -> List[dict]:
    if not match or not any(k in match for k in ("slug", "sku")):
        raise ContentAPIError(f"{resource} lookup requires match.slug or match.sku")
    path = _route(resource, product_id=product_id, attribute_id=attribute_id)
    params: Dict[str, Any] = {}
    if resource == "post":
        params["status"] = "any"
        if "slug" in match:
            params["slug"] = match["slug"]
        params["context"] = "edit"
    elif resource in {"product", "variation"}:
        params["status"] = "any"
        if "sku" in match:
            params["sku"] = match["sku"]
        if "slug" in match:
            params["slug"] = match["slug"]
    elif "slug" in match and resource != "product_attribute":
        params["slug"] = match["slug"]
    # Woo attributes do not provide a reliable exact-slug query.
    found = [row for row in _paged(client, path, params)
             if isinstance(row, Mapping) and _identity_match(resource, row, match)]
    if len(found) > 1:
        raise ContentAPIError(f"ambiguous {resource} identity: more than one match")
    return found


def read_object(client: Client, resource: str, obj_id: int,
                product_id: Optional[int] = None,
                attribute_id: Optional[int] = None) -> dict:
    path = _route(resource, obj_id, product_id, attribute_id)
    if resource in {"post", "media", "post_category", "post_tag"}:
        path += "?context=edit"
    obj = client.request(path)
    if not isinstance(obj, dict):
        raise ContentAPIError(f"{resource} readback was not an object")
    return obj


def _infer_match(resource: str, op: Mapping[str, Any], data: Mapping[str, Any]) -> dict:
    match = copy.deepcopy(op.get("match") or {})
    if not match:
        if resource in {"product", "variation"} and data.get("sku"):
            match["sku"] = data["sku"]
        elif data.get("slug"):
            match["slug"] = data["slug"]
    return match


def _media_info(path: Path) -> Tuple[str, str, bytes]:
    ext = path.suffix.lower()
    mime = MEDIA_MIMES.get(ext)
    if not mime:
        raise ContentAPIError(f"unsupported media extension: {ext}")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", path.name):
        raise ContentAPIError("media filename must use ASCII letters, digits, dot, dash or underscore")
    try:
        content = path.read_bytes()
    except OSError as exc:
        raise ContentAPIError(f"cannot read media file: {path}") from exc
    valid = False
    if ext == ".webp":
        valid = len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP"
    elif ext == ".png":
        valid = content.startswith(b"\x89PNG\r\n\x1a\n")
    elif ext in {".jpg", ".jpeg"}:
        valid = content.startswith(b"\xff\xd8\xff")
    elif ext == ".gif":
        valid = content.startswith((b"GIF87a", b"GIF89a"))
    elif ext == ".pdf":
        valid = content.startswith(b"%PDF-")
    elif ext == ".zip":
        valid = content.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"))
    elif ext == ".txt":
        try:
            content.decode("utf-8")
        except UnicodeDecodeError:
            valid = False
        else:
            valid = b"\x00" not in content
    if not valid:
        raise ContentAPIError(f"file signature does not match {ext}: {path}")
    return mime, hashlib.sha256(content).hexdigest(), content


def _source_url(obj: Mapping[str, Any]) -> Optional[str]:
    value = obj.get("source_url")
    return str(value) if value else None


def _media_mismatches(client: Client, obj: Mapping[str, Any],
                      expected_mime: str, expected_sha256: str) -> List[str]:
    """Verify the stored media record and anonymously served bytes."""
    mismatches: List[str] = []
    if str(obj.get("mime_type", "")).lower() != expected_mime.lower():
        mismatches.append("mime_type")
    source = _source_url(obj)
    if not source:
        mismatches.append("source_url")
    else:
        try:
            actual_sha = hashlib.sha256(client.anonymous(source)).hexdigest()
        except ContentAPIError:
            mismatches.append("binary_unverified")
        else:
            if actual_sha != expected_sha256:
                mismatches.append("binary_sha256")
    if expected_mime.startswith("image/"):
        details = obj.get("media_details")
        try:
            width = int(details.get("width", 0)) if isinstance(details, Mapping) else 0
            height = int(details.get("height", 0)) if isinstance(details, Mapping) else 0
        except (TypeError, ValueError):
            width = height = 0
        if width <= 0 or height <= 0:
            mismatches.append("media_details.dimensions")
    return mismatches


def _find_media(client: Client, filename: str, sha256: str,
                known: Mapping[str, Any]) -> List[dict]:
    matches: Dict[int, dict] = {}
    known_item = known.get(sha256) if isinstance(known, Mapping) else None
    if (isinstance(known_item, Mapping) and known_item.get("id") and
            known_item.get("filename") == filename):
        try:
            obj = read_object(client, "media", int(known_item["id"]))
            url = _source_url(obj)
            if url and hashlib.sha256(client.anonymous(url)).hexdigest() == sha256:
                matches[int(obj["id"])] = obj
        except ContentAPIError:
            pass
    stem = Path(filename).stem
    for row in _paged(client, _route("media"), {"search": stem, "context": "edit"}):
        url = _source_url(row)
        if not url or Path(urllib.parse.urlsplit(url).path).name != filename:
            continue
        if hashlib.sha256(client.anonymous(url)).hexdigest() == sha256:
            matches[int(row["id"])] = row
    if len(matches) > 1:
        raise ContentAPIError("ambiguous media identity: duplicate byte-identical candidates")
    return list(matches.values())


def _load_content(op: MutableMapping[str, Any], resource: str, manifest_dir: Path,
                  protected: set) -> None:
    if not op.get("content_file"):
        return
    p = (manifest_dir / str(op["content_file"])).resolve()
    if p in protected:
        raise ContentAPIError("credential/profile/session files cannot be used as content")
    try:
        text = p.read_text(encoding="utf-8")
    except OSError as exc:
        raise ContentAPIError(f"cannot read content_file: {p}") from exc
    target = "description" if resource == "product" else "content" if resource == "post" else None
    if not target:
        raise ContentAPIError("content_file is allowed only for post or product")
    data = op.setdefault("data", {})
    if target in data:
        raise ContentAPIError(f"both data.{target} and content_file were supplied")
    data[target] = text


def _public_result(obj: Mapping[str, Any]) -> dict:
    result = {"id": obj.get("id")}
    if obj.get("source_url"):
        result["source_url"] = obj["source_url"]
    if obj.get("slug"):
        result["slug"] = obj["slug"]
    if obj.get("sku"):
        result["sku"] = obj["sku"]
    if obj.get("status"):
        result["status"] = obj["status"]
    return result


def _checkpoint(ledger_path: Path, ledger: dict, key: str, **values: Any) -> None:
    item = ledger.setdefault("operations", {}).setdefault(key, {})
    item.update(values)
    ledger["updated_at"] = int(time.time())
    _atomic_json(ledger_path, ledger)


def _enforce_write_policy(resource: str, data: MutableMapping[str, Any],
                          existing: Optional[Mapping[str, Any]],
                          allow_publish: bool, allow_update_published: bool) -> None:
    if resource in STATUS_RESOURCES and existing is None:
        data.setdefault("status", "draft")
    status = data.get("status")
    if status in ACTIVE_STATUSES and not allow_publish:
        raise ContentAPIError("publish/private status requires --allow-publish")
    if existing and existing.get("status") in ACTIVE_STATUSES and not allow_update_published:
        raise ContentAPIError("updating published/private content requires --allow-update-published")


def apply_manifest(client: Client, manifest_path: Path, ledger_path: Path,
                   execute: bool = False, allow_publish: bool = False,
                   allow_update_published: bool = False) -> dict:
    manifest_path = manifest_path.resolve()
    ledger_path = ledger_path.resolve()
    credential_paths = {Path(p).resolve() for p in client.protected_files}
    if manifest_path in credential_paths:
        raise ContentAPIError("manifest cannot be a credential/profile/session file")
    if ledger_path in credential_paths or ledger_path == manifest_path:
        raise ContentAPIError("ledger cannot overwrite manifest or credential files")
    manifest = _json_load(manifest_path)
    operations = manifest.get("operations") if isinstance(manifest, dict) else None
    if not isinstance(operations, list):
        raise ContentAPIError("manifest.operations must be an array")
    if ledger_path.exists():
        ledger = _json_load(ledger_path)
        if not isinstance(ledger, dict):
            raise ContentAPIError("ledger must be a JSON object")
    else:
        ledger = {"version": 1, "operations": {}, "media": {}}
    ledger.setdefault("operations", {})
    ledger.setdefault("media", {})
    results: Dict[str, dict] = {}
    seen_keys = set()
    summary = {"dry_run": not execute, "operations": [], "verified": 0,
               "planned": 0, "mismatched": 0}
    protected = credential_paths | {manifest_path, ledger_path}

    for original in operations:
        if not isinstance(original, dict):
            raise ContentAPIError("every operation must be an object")
        op = copy.deepcopy(original)
        key = str(op.get("key", ""))
        resource = str(op.get("resource", ""))
        action = str(op.get("action", ""))
        if not key or key in seen_keys:
            raise ContentAPIError("operation keys must be nonempty and unique")
        seen_keys.add(key)
        if resource not in SUPPORTED or action not in {"ensure", "create", "update"}:
            raise ContentAPIError(f"invalid operation {key}")
        op = resolve_refs(op, results)
        _load_content(op, resource, manifest_path.parent, protected)
        data = op.get("data") or {}
        if not isinstance(data, dict):
            raise ContentAPIError(f"data must be an object in {key}")
        product_id = int(op["product_id"]) if op.get("product_id") is not None else None
        attribute_id = int(op["attribute_id"]) if op.get("attribute_id") is not None else None
        parent_field = "attribute_id" if resource == "attribute_term" else (
            "product_id" if resource == "variation" else None
        )
        parent_id = attribute_id if parent_field == "attribute_id" else product_id
        original_parent = original.get(parent_field) if parent_field else None
        ref_parent = (isinstance(original_parent, dict) and
                      set(original_parent) == {"$ref"})
        deferred_parent = bool(parent_field and not execute and ref_parent and
                               (parent_id is None or parent_id <= 0))
        if parent_field and not deferred_parent and (parent_id is None or parent_id <= 0):
            raise ContentAPIError(f"{resource} requires a positive resolved {parent_field}")
        prior = ledger["operations"].get(key, {})
        obj: Optional[dict] = None
        media_sha: Optional[str] = None
        media_bytes: Optional[bytes] = None
        media_mime: Optional[str] = None
        media_path: Optional[Path] = None
        media_metadata_only = False

        if resource == "media":
            if not op.get("file"):
                media_metadata_only = True
                if action != "update":
                    raise ContentAPIError(
                        f"media operation {key} without file must be update"
                    )
                raw_media_id = op.get("id")
                if isinstance(raw_media_id, bool):
                    media_id = 0
                elif isinstance(raw_media_id, int):
                    media_id = raw_media_id
                elif (isinstance(raw_media_id, str) and
                      re.fullmatch(r"[1-9][0-9]*", raw_media_id)):
                    media_id = int(raw_media_id)
                else:
                    media_id = 0
                if media_id <= 0:
                    raise ContentAPIError(
                        f"metadata-only media update {key} requires a positive id"
                    )
                match = copy.deepcopy(op.get("match") or {})
                if (not isinstance(match, dict) or set(match) != {"slug"} or
                        not isinstance(match.get("slug"), str) or
                        not match["slug"].strip() or match["slug"] != match["slug"].strip()):
                    raise ContentAPIError(
                        f"metadata-only media update {key} requires match.slug"
                    )
                invalid_fields = set(data) - MEDIA_METADATA_FIELDS
                if invalid_fields or not data:
                    fields = ", ".join(sorted(invalid_fields)) or "none"
                    raise ContentAPIError(
                        f"metadata-only media update {key} has unsupported fields: {fields}"
                    )
                obj = read_object(client, "media", media_id)
                if int(obj.get("id", 0) or 0) != media_id or not _identity_match(
                        "media", obj, match):
                    raise ContentAPIError(f"id/match identity conflict in {key}")
            else:
                if op.get("id") is not None:
                    raise ContentAPIError(
                        f"file-backed media operation {key} must not specify id"
                    )
                media_path = (manifest_path.parent / str(op["file"])).resolve()
                if media_path in protected:
                    raise ContentAPIError("credential/profile/session files cannot be uploaded")
                media_mime, media_sha, media_bytes = _media_info(media_path)
                if prior.get("id"):
                    try:
                        candidate = read_object(client, "media", int(prior["id"]))
                        url = _source_url(candidate)
                        prior_match = prior.get("match") if isinstance(prior.get("match"), Mapping) else {}
                        prior_result = prior.get("result") if isinstance(prior.get("result"), Mapping) else {}
                        recorded_url = prior.get("source_url") or prior_result.get("source_url")
                        same_upload_identity = (
                            prior.get("resource") == "media" and
                            prior.get("sha256") == media_sha and
                            prior_match.get("sha256") == media_sha and
                            prior_match.get("filename") == media_path.name and
                            bool(recorded_url) and recorded_url == url
                        )
                        if same_upload_identity:
                            # Keep the exact object previously created for this source
                            # even when its served bytes are now corrupt.  Verification
                            # below retains mismatch and prevents a duplicate upload.
                            obj = candidate
                        elif url and hashlib.sha256(client.anonymous(url)).hexdigest() == media_sha:
                            obj = candidate
                    except ContentAPIError:
                        obj = None
                if obj is None:
                    found_media = _find_media(client, media_path.name, media_sha, ledger["media"])
                    obj = found_media[0] if found_media else None
                match = {"sha256": media_sha, "filename": media_path.name}
        else:
            match = _infer_match(resource, op, data)
            if deferred_parent:
                # A dry run cannot query a nested collection until its planned
                # parent has a real server ID.  Keep validating the operation and
                # propagate another symbolic result without inventing an ID.
                obj = None
            elif op.get("id") is not None:
                obj = read_object(client, resource, int(op["id"]), product_id, attribute_id)
                if match and not _identity_match(resource, obj, match):
                    raise ContentAPIError(f"id/match identity conflict in {key}")
            elif prior.get("id"):
                # A cached ID is only a hint: read the live object and verify identity.
                try:
                    candidate = read_object(client, resource, int(prior["id"]), product_id, attribute_id)
                    if match and _identity_match(resource, candidate, match):
                        obj = candidate
                except ContentAPIError:
                    obj = None
            if obj is None and match and not deferred_parent:
                found = find_matches(client, resource, match, product_id, attribute_id)
                obj = found[0] if found else None

        if prior.get("state") in {"writing", "uncertain"} and obj is None:
            raise UncertainWriteError(f"uncertain_write remains unresolved for {key}")
        resume_states = {"writing", "uncertain", "uploaded", "written"}
        resuming_create = action == "create" and prior.get("state") in resume_states
        known_create = action == "create" and prior.get("state") in (
            resume_states | {"verified", "mismatch"}
        )
        resuming_ensure = action == "ensure" and prior.get("state") in {
            "writing", "uncertain", "uploaded", "written"
        }
        if action == "create" and obj is not None and not known_create:
            raise ContentAPIError(f"create refused: {key} already exists")
        if action == "update" and obj is None:
            raise ContentAPIError(f"update target not found: {key}")
        if action == "update" and not (op.get("id") is not None or match):
            raise ContentAPIError(f"update requires id or match: {key}")
        if action in {"create", "ensure"} and obj is None and resource != "media" and not match:
            raise ContentAPIError(f"{action} requires a stable slug or sku identity: {key}")

        expected = copy.deepcopy(data)
        _enforce_write_policy(resource, expected, obj, allow_publish, allow_update_published)
        differences = compare_subset(expected, obj) if obj is not None else ["object_missing"]
        media_integrity: List[str] = []
        if resource == "media" and obj is not None and not media_metadata_only:
            assert media_mime and media_sha
            media_integrity = _media_mismatches(client, obj, media_mime, media_sha)
            differences.extend(field for field in media_integrity if field not in differences)
            if execute and media_integrity:
                _checkpoint(ledger_path, ledger, key, state="mismatch", resource=resource,
                            action=action, id=obj.get("id"), result=_public_result(obj),
                            mismatches=differences)
        if action == "create" and obj is not None and differences and not resuming_create:
            raise ContentAPIError(f"completed create differs in {key}; use update")
        if action == "ensure" and obj is not None:
            if differences and not resuming_ensure:
                raise ContentAPIError(f"ensure differs in {key}: {', '.join(differences)}; use update")
            if not differences:
                result = _public_result(obj)
                results[key] = result
                _checkpoint(ledger_path, ledger, key, state="verified", resource=resource,
                            action=action, id=obj.get("id"), result=result)
                summary["operations"].append({"key": key, "state": "verified",
                                              "id": obj.get("id")})
                summary["verified"] += 1
                continue

        # A previous create may have completed before the process stopped.  Its
        # live object, not the cached ledger response, determines whether work is
        # already complete.  If metadata is incomplete the same identified object
        # is updated below; the create itself is never replayed blindly.
        if known_create and obj is not None and not differences:
            result = _public_result(obj)
            results[key] = result
            _checkpoint(ledger_path, ledger, key, state="verified", resource=resource,
                        action=action, id=obj.get("id"), result=result, mismatches=[])
            summary["operations"].append({"key": key, "state": "verified",
                                          "id": obj.get("id"), "resumed": True})
            summary["verified"] += 1
            continue

        if not execute:
            result = _public_result(obj) if obj else {}
            if result:
                results[key] = result
            else:
                # Symbolic values let later operations validate their dependency
                # graph in a dry run without pretending an external ID exists.
                results[key] = {"id": 0,
                                "source_url": "https://dry-run.invalid/" +
                                              urllib.parse.quote(key, safe="")}
            summary["operations"].append({"key": key, "state": "planned",
                                          "action": action, "existing_id": obj.get("id") if obj else None})
            if deferred_parent:
                summary["operations"][-1]["dependency"] = {
                    "state": "planned_parent", "field": parent_field
                }
            summary["planned"] += 1
            continue

        # Serial external write with a durable pre-write checkpoint.
        _checkpoint(ledger_path, ledger, key, state="writing", resource=resource,
                    action=action, id=obj.get("id") if obj else None, match=match)
        try:
            if resource == "media" and obj is None:
                assert media_path and media_bytes is not None and media_mime and media_sha
                upload_headers = {
                    "Content-Type": media_mime,
                    "Content-Disposition": "attachment; filename=" +
                                           urllib.parse.quote(media_path.name),
                }
                created = client.request(_route("media"), data=media_bytes, method="POST",
                                         headers=upload_headers)
                if not isinstance(created, dict) or not created.get("id"):
                    raise ContentAPIError("media upload did not return an ID")
                obj = created
                # The media ID is checkpointed before the optional metadata write.
                _checkpoint(ledger_path, ledger, key, state="uploaded", resource=resource,
                            action=action, id=obj["id"], sha256=media_sha,
                            source_url=_source_url(obj))
                ledger["media"][media_sha] = {"id": obj["id"], "filename": media_path.name,
                                                "source_url": _source_url(obj)}
                _atomic_json(ledger_path, ledger)
                if expected:
                    client.request(_route("media", int(obj["id"])), data=expected, method="POST")
            else:
                target = _route(resource, int(obj["id"]) if obj else None,
                                product_id, attribute_id)
                written = client.request(target, data=expected, method="POST")
                if isinstance(written, dict):
                    obj = written
        except UncertainWriteError:
            _checkpoint(ledger_path, ledger, key, state="uncertain", resource=resource,
                        action=action, id=obj.get("id") if obj else None, match=match)
            raise

        if obj is None or not obj.get("id"):
            raise ContentAPIError(f"write did not return an object ID: {key}")
        _checkpoint(ledger_path, ledger, key, state="written", resource=resource,
                    action=action, id=obj["id"], source_url=_source_url(obj))
        actual = read_object(client, resource, int(obj["id"]), product_id, attribute_id)
        if (match and (resource != "media" or media_metadata_only) and
                not _identity_match(resource, actual, match)):
            mismatches = ["identity"]
        else:
            mismatches = compare_subset(expected, actual)
            if resource == "media" and not media_metadata_only:
                assert media_mime and media_sha
                mismatches.extend(field for field in
                                  _media_mismatches(client, actual, media_mime, media_sha)
                                  if field not in mismatches)
        result = _public_result(actual)
        if mismatches:
            _checkpoint(ledger_path, ledger, key, state="mismatch", resource=resource,
                        action=action, id=actual.get("id"), result=result,
                        mismatches=mismatches)
            summary["operations"].append({"key": key, "state": "mismatch",
                                          "id": actual.get("id"), "fields": mismatches})
            summary["mismatched"] += 1
        else:
            results[key] = result
            _checkpoint(ledger_path, ledger, key, state="verified", resource=resource,
                        action=action, id=actual.get("id"), result=result,
                        mismatches=[])
            summary["operations"].append({"key": key, "state": "verified",
                                          "id": actual.get("id")})
            summary["verified"] += 1
    return summary


def _load_profile(path: Path) -> Tuple[dict, Client]:
    path = path.resolve()
    profile = _json_load(path)
    if not isinstance(profile, dict):
        raise ContentAPIError("profile must be a JSON object")
    profile = dict(profile)
    profile["_profile_dir"] = str(path.parent)
    profile["_profile_path"] = str(path)
    return profile, Client(profile)


def _discover(client: Client, profile: Mapping[str, Any]) -> dict:
    index = client.request("/wp-json/")
    routes = index.get("routes", {}) if isinstance(index, dict) else {}
    prefixes = ("/wp/v2/posts", "/wp/v2/categories", "/wp/v2/tags", "/wp/v2/media",
                "/wc/v3/products")
    discovered_content_routes = sorted(r for r in routes if r.startswith(prefixes))
    adapter_status = []
    for name in profile.get("adapters", []) if isinstance(profile.get("adapters", []), list) else []:
        safe_name = str(name)
        available = False
        if safe_name in {"siteseo", "siteseo_abilities"}:
            available = importlib.util.find_spec(safe_name) is not None
            if not available:
                available = (Path(__file__).resolve().parent / f"{safe_name}.py").exists()
        adapter_status.append({"name": safe_name, "available": available,
                               "loaded": False})
    return {"site": index.get("name") if isinstance(index, dict) else None,
            "namespaces": index.get("namespaces", []) if isinstance(index, dict) else [],
            "discovered_content_routes": discovered_content_routes,
            "helper_resources": sorted(SUPPORTED), "adapters": adapter_status}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", required=True, type=Path,
                        help="non-secret JSON profile")
    subs = parser.add_subparsers(dest="command", required=True)
    subs.add_parser("discover", help="inspect WordPress/Woo API capabilities")
    get = subs.add_parser("get", help="read one supported content object")
    get.add_argument("--resource", required=True, choices=sorted(SUPPORTED))
    get.add_argument("--id", type=int)
    get.add_argument("--product-id", type=int)
    get.add_argument("--attribute-id", type=int)
    get.add_argument("--slug")
    get.add_argument("--sku")
    apply_p = subs.add_parser("apply", help="validate/apply a resumable manifest")
    apply_p.add_argument("--manifest", required=True, type=Path)
    apply_p.add_argument("--ledger", type=Path)
    apply_p.add_argument("--execute", action="store_true")
    apply_p.add_argument("--allow-publish", action="store_true")
    apply_p.add_argument("--allow-update-published", action="store_true")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = _parser().parse_args(argv)
    try:
        profile, client = _load_profile(args.profile)
        if args.command == "discover":
            result = _discover(client, profile)
        elif args.command == "get":
            if args.id is not None:
                result = read_object(client, args.resource, args.id,
                                     args.product_id, args.attribute_id)
            else:
                match = {k: v for k, v in {"slug": args.slug, "sku": args.sku}.items() if v}
                result = find_matches(client, args.resource, match,
                                      args.product_id, args.attribute_id)
        else:
            ledger = args.ledger or args.manifest.with_suffix(".ledger.json")
            result = apply_manifest(client, args.manifest, ledger, args.execute,
                                    args.allow_publish, args.allow_update_published)
        print(json.dumps(redact_output(result), ensure_ascii=False, indent=2, sort_keys=True))
        return 2 if isinstance(result, dict) and result.get("mismatched") else 0
    except ContentAPIError as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""SiteSEO 1.4.2 adapter for WordPress posts and WooCommerce products.

The public functions in this module deliberately separate inspection from
mutation.  ``apply_seo`` is a dry run unless ``execute=True`` is supplied.
Authentication is delegated to ``content_api.Client``; this module never
prints or persists cookies or WordPress nonces.
"""

from __future__ import annotations

import argparse
import html
from html.parser import HTMLParser
import json
import math
from pathlib import Path
import re
import sys
from typing import Any, Dict, Iterable, List, Mapping, MutableMapping, Optional, Tuple
from urllib.parse import urlencode


AJAX_PATH = "/wp-admin/admin-ajax.php"
METABOX_PATH = "/wp-admin/admin.php?page=siteseo-metabox-wizard&post={post_id}"

SAFE_FIELD_MAP = {
    "target_keyword_string": "siteseo_analysis_target_kw",
    "seo_title": "siteseo_titles_title",
    "description": "siteseo_titles_desc",
    "facebook_title": "siteseo_social_fb_title",
    "facebook_description": "siteseo_social_fb_desc",
    "facebook_image": "siteseo_social_fb_img",
    "x_title": "siteseo_social_twitter_title",
    "x_description": "siteseo_social_twitter_desc",
    "x_image": "siteseo_social_twitter_img",
}

IMAGE_FIELD_SUFFIXES = {
    "facebook": {
        "id": "siteseo_social_fb_img_attachment_id",
        "width": "siteseo_social_fb_img_width",
        "height": "siteseo_social_fb_img_height",
    },
    "x": {
        "id": "siteseo_social_twitter_img_attachment_id",
        "width": "siteseo_social_twitter_img_width",
        "height": "siteseo_social_twitter_img_height",
    },
}


class SiteSEOError(RuntimeError):
    """Expected SiteSEO adapter failure with a stable machine-readable code."""

    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details

    def as_dict(self) -> Dict[str, Any]:
        result: Dict[str, Any] = {"ok": False, "error": self.code, "message": self.message}
        if self.details:
            result["details"] = self.details
        return result


class AuthenticationRequired(SiteSEOError):
    def __init__(self, message: str = "WordPress authentication is required for this SiteSEO operation.") -> None:
        super().__init__(
            "authentication_required",
            message,
            action=(
                "Verify auth_file contains valid REST credentials and refresh session_file with a current "
                "WordPress admin cookie. SiteSEO admin AJAX requires the session even when REST authentication works."
            ),
        )


class _FormParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.fields: Dict[str, str] = {}
        self._textarea_name: Optional[str] = None
        self._textarea_parts: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        attrs_dict = {key: (value or "") for key, value in attrs}
        if tag.lower() == "input" and attrs_dict.get("name"):
            self.fields[attrs_dict["name"]] = attrs_dict.get("value", "")
        elif tag.lower() == "textarea" and attrs_dict.get("name"):
            self._textarea_name = attrs_dict["name"]
            self._textarea_parts = []

    def handle_data(self, data: str) -> None:
        if self._textarea_name is not None:
            self._textarea_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "textarea" and self._textarea_name is not None:
            self.fields[self._textarea_name] = "".join(self._textarea_parts)
            self._textarea_name = None
            self._textarea_parts = []


def _load_client_class() -> Any:
    try:
        from content_api import Client  # type: ignore
    except ImportError:
        try:
            from .content_api import Client  # type: ignore
        except ImportError as exc:
            raise SiteSEOError(
                "adapter_unavailable",
                "Could not import Client from scripts/content_api.py.",
            ) from exc
    return Client


def make_client(profile: Mapping[str, Any]) -> Any:
    if profile.get("api_only") is True:
        raise SiteSEOError(
            "api_only_unsupported",
            "SiteSEO native analysis/admin AJAX has no verified Cookie-free API; API-only mode will not use a session.",
        )
    try:
        return _load_client_class()(dict(profile))
    except SiteSEOError:
        raise
    except Exception as exc:
        raise SiteSEOError("invalid_profile", "Could not initialize the WordPress API client.") from exc


def _decode_raw(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, str):
        return value
    raise SiteSEOError("invalid_response", "Expected an HTTP text response from WordPress.")


def _looks_like_login_page(text: str) -> bool:
    lowered = text.lower()
    return (
        "name=\"log\"" in lowered
        or "id=\"loginform\"" in lowered
        or "wp-login.php" in lowered and "user_login" in lowered
    )


def _safe_request(client: Any, path: str, **kwargs: Any) -> Any:
    try:
        return client.request(path, **kwargs)
    except SiteSEOError:
        raise
    except Exception as exc:
        message = str(exc)
        lowered = message.lower()
        if "uncertain_write" in lowered or exc.__class__.__name__ == "UncertainWriteError":
            raise SiteSEOError(
                "uncertain_write",
                "The SiteSEO write may have reached WordPress. Reconcile with a read before deciding whether to retry.",
                path=path,
            ) from exc
        session_request = kwargs.get("session") is True
        if any(marker in lowered for marker in ("401", "403", "forbidden", "unauthorized", "login")) or (
            session_request and any(marker in lowered for marker in ("redirect refused", "session_file", "cookie"))
        ):
            raise AuthenticationRequired() from exc
        raise SiteSEOError("http_error", "WordPress request failed.") from exc


def _request_form(client: Any, fields: Mapping[str, Any]) -> str:
    body = urlencode({key: str(value) for key, value in fields.items()}).encode("utf-8")
    response = _safe_request(
        client,
        AJAX_PATH,
        data=body,
        method="POST",
        raw=True,
        session=True,
        headers={"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"},
    )
    return _decode_raw(response)


def _extract_admin_nonce(page: str) -> Optional[str]:
    patterns = (
        r"(?:var\s+)?siteseoAdminAjax\s*=\s*\{.*?[\"']nonce[\"']\s*:\s*[\"']([^\"']+)",
        r"[\"']siteseoAdminAjax[\"']\s*:\s*\{.*?[\"']nonce[\"']\s*:\s*[\"']([^\"']+)",
    )
    for pattern in patterns:
        match = re.search(pattern, page, flags=re.DOTALL)
        if match:
            return html.unescape(match.group(1))
    return None


def _read_metabox(client: Any, post_id: int, include_tokens: bool = False) -> Dict[str, Any]:
    raw = _safe_request(
        client,
        METABOX_PATH.format(post_id=post_id),
        method="GET",
        raw=True,
        session=True,
    )
    page = _decode_raw(raw)
    if _looks_like_login_page(page):
        raise AuthenticationRequired()

    parser = _FormParser()
    parser.feed(page)
    fields = parser.fields
    security = fields.get("security") or fields.get("siteseo_universal_nonce")
    metabox_nonce = fields.get("siteseo_metabox_nonce")
    admin_nonce = _extract_admin_nonce(page)
    if not security or not metabox_nonce or not admin_nonce:
        raise AuthenticationRequired(
            "The SiteSEO metabox loaded without all required current-session nonces."
        )

    seo = {safe_name: fields.get(field_name, "") for safe_name, field_name in SAFE_FIELD_MAP.items()}
    keyword_string = seo["target_keyword_string"]
    seo["target_keywords"] = [part.strip() for part in keyword_string.split(",") if part.strip()]
    result: Dict[str, Any] = {"seo": seo}
    if include_tokens:
        result["_tokens"] = {
            "security": security,
            "metabox_nonce": metabox_nonce,
            "admin_nonce": admin_nonce,
        }
    return result


def _validate_post_type(post_type: str) -> str:
    if post_type not in {"post", "product"}:
        raise SiteSEOError(
            "unsupported_object_type",
            "SiteSEO content operations support only post or product objects; taxonomy terms are not supported.",
            post_type=post_type,
        )
    return post_type


def _identity_path(post_id: int, post_type: str) -> str:
    if post_type == "post":
        return f"/wp-json/wp/v2/posts/{post_id}?context=edit"
    return f"/wp-json/wc/v3/products/{post_id}"


def _read_identity(client: Any, post_id: int, post_type: str) -> Dict[str, Any]:
    _validate_post_type(post_type)
    raw = _safe_request(client, _identity_path(post_id, post_type), method="GET")
    if not isinstance(raw, Mapping):
        raise SiteSEOError("invalid_response", "The content identity endpoint did not return a JSON object.")
    actual_id = int(raw.get("id", 0) or 0)
    if actual_id != post_id:
        raise SiteSEOError(
            "identity_mismatch",
            "The REST object identity did not match the requested ID.",
            expected_id=post_id,
            actual_id=actual_id,
        )
    status = str(raw.get("status", ""))
    if not status:
        raise SiteSEOError("invalid_response", "The REST object did not include a status.")

    if post_type == "post":
        featured_media_id = int(raw.get("featured_media", 0) or 0)
    else:
        images = raw.get("images") or []
        featured_media_id = int(images[0].get("id", 0) or 0) if images and isinstance(images[0], Mapping) else 0
    return {
        "id": actual_id,
        "post_type": post_type,
        "status": status,
        "featured_media_id": featured_media_id,
    }


def _read_media(client: Any, media_id: int) -> Dict[str, Any]:
    raw = _safe_request(
        client,
        f"/wp-json/wp/v2/media/{media_id}?context=edit",
        method="GET",
    )
    if not isinstance(raw, Mapping) or int(raw.get("id", 0) or 0) != media_id:
        raise SiteSEOError("media_identity_mismatch", "The featured media record could not be verified.")
    details = raw.get("media_details") if isinstance(raw.get("media_details"), Mapping) else {}
    source_url = str(raw.get("source_url", ""))
    width = int(details.get("width", 0) or 0)
    height = int(details.get("height", 0) or 0)
    if not source_url or width <= 0 or height <= 0:
        raise SiteSEOError(
            "invalid_featured_media",
            "The featured image must have a source URL and positive pixel dimensions.",
            media_id=media_id,
        )
    return {"id": media_id, "source_url": source_url, "width": width, "height": height}


def _assert_stable_identity(before: Mapping[str, Any], after: Mapping[str, Any]) -> None:
    for key in ("id", "post_type", "status", "featured_media_id"):
        if before.get(key) != after.get(key):
            raise SiteSEOError(
                "object_changed_during_operation",
                "The underlying content object changed while SiteSEO was being updated.",
                field=key,
                before=before.get(key),
                after=after.get(key),
            )


def read_seo(client: Any, post_id: int, post_type: str) -> Dict[str, Any]:
    """Read the content identity and a safe subset of SiteSEO metabox fields."""
    identity = _read_identity(client, post_id, _validate_post_type(post_type))
    metabox = _read_metabox(client, post_id, include_tokens=False)
    identity_after = _read_identity(client, post_id, post_type)
    _assert_stable_identity(identity, identity_after)
    return {"ok": True, "content": identity_after, **metabox}


def _analysis_warnings(analysis_data: Mapping[str, Any]) -> List[Dict[str, Any]]:
    warnings: List[Dict[str, Any]] = []
    checks = analysis_data.get("checks")
    if isinstance(checks, Mapping):
        iterable: Iterable[Tuple[Any, Any]] = checks.items()
    elif isinstance(checks, list):
        iterable = enumerate(checks)
    else:
        return warnings
    for key, value in iterable:
        if not isinstance(value, Mapping):
            continue
        if "status" not in value:
            continue
        status = str(value.get("status", "")).lower()
        if status not in {"good", "success", "passed", "pass"}:
            item = {"check": str(key)}
            item.update({str(k): v for k, v in value.items()})
            warnings.append(item)
    return warnings


def _analysis_auxiliary_checks(analysis_data: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Return analysis entries that have data but no warning/good status."""
    auxiliary: List[Dict[str, Any]] = []
    checks = analysis_data.get("checks")
    if isinstance(checks, Mapping):
        iterable: Iterable[Tuple[Any, Any]] = checks.items()
    elif isinstance(checks, list):
        iterable = enumerate(checks)
    else:
        return auxiliary
    for key, value in iterable:
        if isinstance(value, Mapping) and "status" not in value:
            item = {"check": str(key)}
            item.update({str(k): v for k, v in value.items()})
            auxiliary.append(item)
    return auxiliary


def refresh_analysis(
    client: Any,
    post_id: int,
    post_type: str,
    min_score: Optional[float] = None,
) -> Dict[str, Any]:
    """Refresh SiteSEO analysis using the target keywords currently stored in SiteSEO."""
    identity_before = _read_identity(client, post_id, _validate_post_type(post_type))
    metabox = _read_metabox(client, post_id, include_tokens=True)
    stored_keyword_string = metabox["seo"]["target_keyword_string"]
    response_text = _request_form(
        client,
        {
            "action": "siteseo_refresh_analysis",
            "nonce": metabox["_tokens"]["admin_nonce"],
            "post_id": post_id,
            "post_type": post_type,
            "target_keywords": stored_keyword_string,
        },
    )
    try:
        payload = json.loads(response_text)
    except json.JSONDecodeError as exc:
        if "nonce" in response_text.lower() or response_text.strip() in {"-1", "403"}:
            raise AuthenticationRequired("SiteSEO rejected the current analysis nonce.") from exc
        raise SiteSEOError("invalid_analysis_response", "SiteSEO analysis did not return valid JSON.") from exc
    if not isinstance(payload, Mapping) or payload.get("success") is not True:
        message = json.dumps(payload, ensure_ascii=False)[:500]
        if "nonce" in message.lower() or "permission" in message.lower():
            raise AuthenticationRequired("SiteSEO rejected the current session or analysis nonce.")
        raise SiteSEOError("analysis_failed", "SiteSEO reported that analysis refresh failed.")

    data = payload.get("data")
    analysis_data = data.get("analysis_data") if isinstance(data, Mapping) else None
    if not isinstance(analysis_data, Mapping) or "total_score" not in analysis_data:
        raise SiteSEOError("invalid_analysis_response", "SiteSEO did not return a fresh total_score.")
    try:
        score = float(analysis_data["total_score"])
    except (TypeError, ValueError) as exc:
        raise SiteSEOError("invalid_analysis_response", "SiteSEO returned a non-numeric total_score.") from exc

    identity_after = _read_identity(client, post_id, post_type)
    _assert_stable_identity(identity_before, identity_after)
    normalized_min = _normalize_min_score(min_score)
    return {
        "ok": True,
        "content": identity_after,
        "analysis": {
            "fresh": True,
            "total_score": score,
            "min_score": normalized_min,
            "passes_min_score": None if normalized_min is None else score >= normalized_min,
            "good_count": analysis_data.get("good_count"),
            "warning_count": analysis_data.get("warning_count"),
            "error_count": analysis_data.get("error_count"),
            "warnings": _analysis_warnings(analysis_data),
            "auxiliary_checks": _analysis_auxiliary_checks(analysis_data),
            "checks": analysis_data.get("checks", {}),
        },
        "seo": {
            "target_keyword_string": stored_keyword_string,
            "target_keywords": metabox["seo"]["target_keywords"],
        },
    }


def _seo_config(profile: Mapping[str, Any]) -> Mapping[str, Any]:
    value = profile.get("seo", {})
    return value if isinstance(value, Mapping) else {}


def _normalize_min_score(value: Optional[float]) -> Optional[float]:
    if value is None:
        return None
    try:
        score = float(value)
    except (TypeError, ValueError) as exc:
        raise SiteSEOError("invalid_input", "min_score must be numeric when provided.") from exc
    if not math.isfinite(score) or score < 0:
        raise SiteSEOError("invalid_input", "min_score must be a finite non-negative number.")
    return score


def _clean_text(value: Any, field: str, max_chars: int) -> str:
    if not isinstance(value, str):
        raise SiteSEOError("invalid_input", f"{field} must be a string.", field=field)
    cleaned = " ".join(value.split()).strip()
    if not cleaned:
        raise SiteSEOError("invalid_input", f"{field} cannot be empty.", field=field)
    if len(cleaned) > max_chars:
        raise SiteSEOError(
            "invalid_input",
            f"{field} exceeds the configured character limit.",
            field=field,
            length=len(cleaned),
            max_chars=max_chars,
        )
    return cleaned


def normalize_focus_keywords(data: Mapping[str, Any], profile: Mapping[str, Any]) -> Tuple[str, List[str]]:
    """Validate one primary keyword and a configurable number of related keywords."""
    config = _seo_config(profile)
    max_chars = int(config.get("max_keyword_chars", 200))
    max_words = int(config.get("max_keyword_words", 20))
    primary = _clean_text(data.get("primary_keyword"), "primary_keyword", max_chars)
    raw_related = data.get("related_keywords")
    if not isinstance(raw_related, list):
        raise SiteSEOError("invalid_input", "related_keywords must be a JSON array.")
    related = [_clean_text(value, f"related_keywords[{index}]", max_chars) for index, value in enumerate(raw_related)]

    expected_count = config.get("related_keyword_count")
    if expected_count is not None and len(related) != int(expected_count):
        raise SiteSEOError(
            "invalid_input",
            "related_keywords does not match the profile's required count.",
            expected=int(expected_count),
            actual=len(related),
        )
    all_keywords = [primary, *related]
    folded = [keyword.casefold() for keyword in all_keywords]
    if len(set(folded)) != len(folded):
        raise SiteSEOError("invalid_input", "Primary and related keywords must be unique.")
    for index, keyword in enumerate(all_keywords):
        if "," in keyword:
            raise SiteSEOError(
                "invalid_input",
                "Keywords cannot contain commas because SiteSEO stores the focus list as comma-separated text.",
                keyword_index=index,
            )
        word_count = len(re.findall(r"[^\W_]+", keyword, flags=re.UNICODE))
        if word_count > max_words:
            raise SiteSEOError(
                "invalid_input",
                "A focus keyword exceeds the configured word limit.",
                keyword_index=index,
                words=word_count,
                max_words=max_words,
            )
    return primary, related


def _prepare_apply_data(
    data: Mapping[str, Any],
    profile: Mapping[str, Any],
    identity: Mapping[str, Any],
    media: Mapping[str, Any],
) -> Dict[str, str]:
    primary, related = normalize_focus_keywords(data, profile)
    seo_title = _clean_text(data.get("seo_title"), "seo_title", 300)
    description = _clean_text(data.get("description"), "description", 1000)
    fb_title = _clean_text(data.get("facebook_title", seo_title), "facebook_title", 300)
    fb_description = _clean_text(data.get("facebook_description", description), "facebook_description", 1000)
    x_title = _clean_text(data.get("x_title", seo_title), "x_title", 300)
    x_description = _clean_text(data.get("x_description", description), "x_description", 1000)

    if data.get("use_featured_image", True) is not True:
        raise SiteSEOError(
            "unsupported_image_mode",
            "This adapter uses the content object's actual featured image for Facebook and X.",
        )
    requested_media_id = data.get("featured_media_id")
    if requested_media_id is not None and int(requested_media_id) != int(identity["featured_media_id"]):
        raise SiteSEOError(
            "featured_media_mismatch",
            "featured_media_id must match the image already bound to the post or product.",
            requested=int(requested_media_id),
            actual=int(identity["featured_media_id"]),
        )

    focus = ",".join([primary, *related])
    image_url = str(media["source_url"])
    image_id = str(media["id"])
    width = str(media["width"])
    height = str(media["height"])
    fields = {
        "action": "siteseo_save_universal_metabox",
        "post_id": str(identity["id"]),
        "analysis_tabs": json.dumps(
            ["title-settings", "social-settings", "content-analysis"],
            separators=(",", ":"),
        ),
        "siteseo_analysis_target_kw": focus,
        "siteseo_titles_title": seo_title,
        "siteseo_titles_desc": description,
        "siteseo_social_fb_title": fb_title,
        "siteseo_social_fb_desc": fb_description,
        "siteseo_social_fb_img": image_url,
        "siteseo_social_twitter_title": x_title,
        "siteseo_social_twitter_desc": x_description,
        "siteseo_social_twitter_img": image_url,
    }
    for prefix in ("facebook", "x"):
        fields[IMAGE_FIELD_SUFFIXES[prefix]["id"]] = image_id
        fields[IMAGE_FIELD_SUFFIXES[prefix]["width"]] = width
        fields[IMAGE_FIELD_SUFFIXES[prefix]["height"]] = height
    return fields


def _safe_apply_preview(fields: Mapping[str, str]) -> Dict[str, Any]:
    return {
        "target_keyword_string": fields["siteseo_analysis_target_kw"],
        "target_keywords": fields["siteseo_analysis_target_kw"].split(","),
        "seo_title": fields["siteseo_titles_title"],
        "description": fields["siteseo_titles_desc"],
        "facebook_title": fields["siteseo_social_fb_title"],
        "facebook_description": fields["siteseo_social_fb_desc"],
        "facebook_image": fields["siteseo_social_fb_img"],
        "x_title": fields["siteseo_social_twitter_title"],
        "x_description": fields["siteseo_social_twitter_desc"],
        "x_image": fields["siteseo_social_twitter_img"],
    }


def _verify_apply_readback(expected: Mapping[str, str], actual: Mapping[str, Any]) -> None:
    seo = actual["seo"]
    comparisons = {
        "target_keyword_string": "siteseo_analysis_target_kw",
        "seo_title": "siteseo_titles_title",
        "description": "siteseo_titles_desc",
        "facebook_title": "siteseo_social_fb_title",
        "facebook_description": "siteseo_social_fb_desc",
        "facebook_image": "siteseo_social_fb_img",
        "x_title": "siteseo_social_twitter_title",
        "x_description": "siteseo_social_twitter_desc",
        "x_image": "siteseo_social_twitter_img",
    }
    mismatches = []
    for safe_name, field_name in comparisons.items():
        if seo.get(safe_name, "") != expected[field_name]:
            mismatches.append(safe_name)
    if mismatches:
        raise SiteSEOError(
            "save_verification_failed",
            "SiteSEO save returned but readback did not match the requested fields.",
            fields=mismatches,
        )


def apply_seo(
    client: Any,
    profile: Mapping[str, Any],
    post_id: int,
    post_type: str,
    data: Mapping[str, Any],
    *,
    execute: bool = False,
    allow_update_published: bool = False,
    refresh: bool = True,
    min_score: Optional[float] = None,
) -> Dict[str, Any]:
    """Plan or apply SiteSEO fields without changing the content object's status or image binding."""
    identity_before = _read_identity(client, post_id, _validate_post_type(post_type))
    if identity_before["status"] in {"publish", "future", "private"} and not allow_update_published:
        raise SiteSEOError(
            "published_update_not_allowed",
            "Refusing to update published, scheduled, or private content without explicit authorization.",
            status=identity_before["status"],
        )
    if not identity_before["featured_media_id"]:
        raise SiteSEOError(
            "featured_media_required",
            "Bind a featured image to the post or product before applying SiteSEO social images.",
        )
    media = _read_media(client, int(identity_before["featured_media_id"]))
    fields = _prepare_apply_data(data, profile, identity_before, media)
    preview = _safe_apply_preview(fields)
    if not execute:
        return {
            "ok": True,
            "mode": "plan",
            "content": identity_before,
            "featured_media": media,
            "seo": preview,
            "would_refresh_analysis": bool(refresh),
            "min_score": _normalize_min_score(min_score),
        }

    metabox = _read_metabox(client, post_id, include_tokens=True)
    fields["security"] = metabox["_tokens"]["security"]
    fields["siteseo_metabox_nonce"] = metabox["_tokens"]["metabox_nonce"]
    save_response = _request_form(client, fields)
    lowered = save_response.lower()
    if "nonce" in lowered or save_response.strip() in {"-1", "403"}:
        raise AuthenticationRequired("SiteSEO rejected the current save nonce.")

    # A blank or "0" handler response is not proof of success. Verify every
    # ordinary title/social/content-analysis value from a fresh metabox read.
    readback = _read_metabox(client, post_id, include_tokens=False)
    _verify_apply_readback(fields, readback)
    identity_after = _read_identity(client, post_id, post_type)
    _assert_stable_identity(identity_before, identity_after)
    if readback["seo"]["facebook_image"] != media["source_url"] or readback["seo"]["x_image"] != media["source_url"]:
        raise SiteSEOError("save_verification_failed", "Social images do not match the verified featured media URL.")

    result: Dict[str, Any] = {
        "ok": True,
        "mode": "executed",
        "content": identity_after,
        "featured_media": media,
        "seo": readback["seo"],
        "verified": True,
    }
    if refresh:
        result["analysis_result"] = refresh_analysis(
            client,
            post_id,
            post_type,
            min_score=min_score,
        )
    return result


def load_profile(path: str) -> Dict[str, Any]:
    profile_path = Path(path).expanduser().resolve()
    try:
        value = json.loads(profile_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SiteSEOError("invalid_profile", "Could not read the JSON profile.", path=path) from exc
    if not isinstance(value, dict):
        raise SiteSEOError("invalid_profile", "The JSON profile must be an object.")
    value["_profile_path"] = str(profile_path)
    value["_profile_dir"] = str(profile_path.parent)
    return value


def load_data(path: str) -> Dict[str, Any]:
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SiteSEOError("invalid_input", "Could not read the apply JSON data file.", path=path) from exc
    if not isinstance(value, dict):
        raise SiteSEOError("invalid_input", "The apply JSON data must be an object.")
    return value


def _write_result(
    result: Mapping[str, Any],
    output: Optional[str],
    protected_files: Iterable[Path] = (),
) -> None:
    rendered = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if output:
        output_path = Path(output).expanduser().resolve()
        if output_path in {Path(item).resolve() for item in protected_files}:
            raise SiteSEOError(
                "protected_output_path",
                "The report path cannot overwrite the profile, auth file, or session file.",
            )
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Read and update SiteSEO fields through existing WordPress HTTP APIs.")
    parser.add_argument("--profile", required=True, help="Path to a wp-content-api JSON profile.")
    parser.add_argument("--post-id", required=True, type=int, help="WordPress post or WooCommerce product ID.")
    parser.add_argument("--post-type", required=True, choices=("post", "product"))
    parser.add_argument("--output", help="Optional local JSON report path. Secrets and nonces are never included.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("read", help="Read safe SiteSEO fields and object status.")
    refresh_parser = subparsers.add_parser("refresh", help="Run a fresh SiteSEO analysis using stored target keywords.")
    refresh_parser.add_argument(
        "--min-score",
        type=float,
        default=None,
        help="Optional pass threshold; comparison is score >= threshold.",
    )

    apply_parser = subparsers.add_parser("apply", help="Plan or explicitly execute a SiteSEO update.")
    apply_parser.add_argument("--data", required=True, help="Path to the requested SiteSEO JSON data.")
    apply_parser.add_argument("--execute", action="store_true", help="Perform the mutation. Omit for a dry-run plan.")
    apply_parser.add_argument(
        "--allow-update-published",
        action="store_true",
        help="Allow a human-authorized update to published, scheduled, or private content.",
    )
    apply_parser.add_argument("--no-refresh", action="store_true", help="Skip the fresh analysis after verified save.")
    apply_parser.add_argument(
        "--min-score",
        type=float,
        default=None,
        help="Optional pass threshold; comparison is score >= threshold.",
    )
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    protected_files = {Path(args.profile).expanduser().resolve()}
    try:
        profile = load_profile(args.profile)
        client = make_client(profile)
        protected_files.update(getattr(client, "protected_files", set()))
        configured_min = _seo_config(profile).get("min_score")
        try:
            profile_min_score = _normalize_min_score(configured_min)
        except SiteSEOError as exc:
            raise SiteSEOError("invalid_profile", "seo.min_score must be a finite non-negative number.") from exc
        requested_min_score = getattr(args, "min_score", None)
        min_score = profile_min_score if requested_min_score is None else _normalize_min_score(requested_min_score)
        if args.command == "read":
            result = read_seo(client, args.post_id, args.post_type)
        elif args.command == "refresh":
            result = refresh_analysis(client, args.post_id, args.post_type, min_score=min_score)
        else:
            data_path = Path(args.data).expanduser().resolve()
            if data_path in {Path(item).resolve() for item in protected_files}:
                raise SiteSEOError(
                    "protected_input_path",
                    "The profile, auth file, and session file cannot be used as SiteSEO apply data.",
                )
            result = apply_seo(
                client,
                profile,
                args.post_id,
                args.post_type,
                load_data(args.data),
                execute=args.execute,
                allow_update_published=args.allow_update_published,
                refresh=not args.no_refresh,
                min_score=min_score,
            )
        _write_result(result, args.output, protected_files)
        analysis = result.get("analysis") or result.get("analysis_result", {}).get("analysis")
        if isinstance(analysis, Mapping) and analysis.get("passes_min_score") is False:
            return 3
        return 0
    except SiteSEOError as exc:
        try:
            _write_result(exc.as_dict(), args.output, protected_files)
        except SiteSEOError:
            sys.stdout.write(json.dumps(exc.as_dict(), ensure_ascii=False, indent=2) + "\n")
        return 2
    except Exception:
        result = {
            "ok": False,
            "error": "internal_error",
            "message": "The SiteSEO adapter encountered an unexpected local error.",
        }
        try:
            _write_result(result, args.output, protected_files)
        except SiteSEOError:
            sys.stdout.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Conservative SiteSEO adapter for WooCommerce product categories.

SiteSEO 1.4.2 stores taxonomy SEO through the ordinary WordPress term edit
form, not through the post metabox AJAX API.  This module reads that live form,
preserves its successful controls, and submits only an explicitly selected
title/social SiteSEO tab.  It never changes plugins and never invents a term
SEO score (SiteSEO exposes no term analysis operation here).
"""

from __future__ import annotations

import argparse
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sys
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import urlencode, urlsplit


TERM_EDIT_PATH = "/wp-admin/term.php?taxonomy={taxonomy}&tag_ID={term_id}&post_type=product"
TERM_SAVE_PATH = "/wp-admin/edit-tags.php"
CATEGORY_PATH = "/wp-json/wc/v3/products/categories/{term_id}"

TITLE_FIELDS = {
    "seo_title": "siteseo_titles_title",
    "description": "siteseo_titles_desc",
}
SOCIAL_FIELDS = {
    "facebook_title": "siteseo_social_fb_title",
    "facebook_description": "siteseo_social_fb_desc",
    "facebook_image": "siteseo_social_fb_img",
    "x_title": "siteseo_social_twitter_title",
    "x_description": "siteseo_social_twitter_desc",
    "x_image": "siteseo_social_twitter_img",
}
IMAGE_AUX_FIELDS = {
    "siteseo_social_fb_img_attachment_id": "id",
    "siteseo_social_fb_img_width": "width",
    "siteseo_social_fb_img_height": "height",
    "siteseo_social_twitter_img_attachment_id": "id",
    "siteseo_social_twitter_img_width": "width",
    "siteseo_social_twitter_img_height": "height",
}
SAFE_FIELD_MAP = {**TITLE_FIELDS, **SOCIAL_FIELDS}
ALLOWED_DATA_KEYS = {
    "seo_title", "description", "facebook_title", "facebook_description",
    "x_title", "x_description", "use_category_image", "social_media_id",
    "copy_seo_to_social", "expected_slug",
}
TOKEN_FIELDS = {"_wpnonce", "siteseo_metabox_nonce"}


class TermSEOError(RuntimeError):
    """Expected, safe-to-display taxonomy adapter failure."""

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


def _load_client_class() -> Any:
    try:
        from content_api import Client  # type: ignore
    except ImportError:
        try:
            from .content_api import Client  # type: ignore
        except ImportError as exc:
            raise TermSEOError("adapter_unavailable", "Could not import content_api.Client.") from exc
    return Client


def make_client(profile: Mapping[str, Any]) -> Any:
    if profile.get("api_only") is True:
        raise TermSEOError(
            "api_only_unsupported",
            "SiteSEO term SEO has no verified Cookie-free API; API-only mode will not use an admin form session.",
        )
    try:
        return _load_client_class()(dict(profile))
    except TermSEOError:
        raise
    except Exception as exc:
        raise TermSEOError("invalid_profile", "Could not initialize the WordPress API client.") from exc


def load_profile(path: str) -> Dict[str, Any]:
    profile_path = Path(path).expanduser().resolve()
    try:
        value = json.loads(profile_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise TermSEOError("invalid_profile", "Could not read the JSON profile.", path=path) from exc
    if not isinstance(value, dict):
        raise TermSEOError("invalid_profile", "The JSON profile must be an object.")
    value["_profile_path"] = str(profile_path)
    value["_profile_dir"] = str(profile_path.parent)
    return value


def load_data(path: str) -> Dict[str, Any]:
    try:
        value = json.loads(Path(path).expanduser().resolve().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise TermSEOError("invalid_input", "Could not read the term SEO JSON file.", path=path) from exc
    if not isinstance(value, dict):
        raise TermSEOError("invalid_input", "The term SEO data must be a JSON object.")
    return value


def _safe_request(client: Any, path: str, **kwargs: Any) -> Any:
    try:
        return client.request(path, **kwargs)
    except Exception as exc:
        lowered = str(exc).lower()
        if "uncertain_write" in lowered or exc.__class__.__name__ == "UncertainWriteError":
            raise TermSEOError(
                "uncertain_write",
                "The term update may have reached WordPress. Reconcile with read before any retry.",
                path=urlsplit(path).path,
            ) from exc
        if any(marker in lowered for marker in (
            "401", "403", "forbidden", "unauthorized", "login", "session_file", "cookie",
        )):
            raise TermSEOError(
                "authentication_required",
                "A current WordPress admin session and REST credentials are required.",
            ) from exc
        raise TermSEOError("http_error", "The WordPress request failed.", path=urlsplit(path).path) from exc


def _decode_html(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, str):
        return value
    raise TermSEOError("invalid_response", "Expected an HTML response from WordPress.")


def _looks_like_login(text: str) -> bool:
    lowered = text.lower()
    return "id=\"loginform\"" in lowered or "name=\"log\"" in lowered or (
        "wp-login.php" in lowered and "user_login" in lowered
    )


class _EditTagFormParser(HTMLParser):
    """Collect browser-successful controls from form#edittag in document order."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found = 0
        self.in_form = False
        self.complete = False
        self.method = ""
        self.action = ""
        self.pairs: List[Tuple[str, str]] = []
        self._textarea: Optional[Tuple[str, List[str]]] = None
        self._select: Optional[Dict[str, Any]] = None
        self._option: Optional[Dict[str, Any]] = None
        self._fieldsets: List[Dict[str, bool]] = []
        self._optgroups: List[bool] = []

    @staticmethod
    def _attrs(attrs: Sequence[Tuple[str, Optional[str]]]) -> Dict[str, Optional[str]]:
        return {str(key).lower(): value for key, value in attrs}

    def _fieldset_disabled(self) -> bool:
        return any(item["disabled"] and not item["legend_active"] for item in self._fieldsets)

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        tag = tag.lower()
        values = self._attrs(attrs)
        if tag == "form" and values.get("id") == "edittag":
            self.found += 1
            if self.found == 1:
                self.in_form = True
                self.method = str(values.get("method") or "get").lower()
                self.action = str(values.get("action") or "")
            return
        if not self.in_form:
            return
        if tag == "fieldset":
            self._fieldsets.append({
                "disabled": "disabled" in values,
                "first_legend_seen": False,
                "legend_active": False,
            })
            return
        if tag == "legend" and self._fieldsets:
            current = self._fieldsets[-1]
            if not current["first_legend_seen"]:
                current["first_legend_seen"] = True
                current["legend_active"] = True
            return
        inherited_disabled = self._fieldset_disabled()
        if tag == "input":
            name = values.get("name")
            kind = str(values.get("type") or "text").lower()
            if (not name or inherited_disabled or "disabled" in values or
                    kind in {"submit", "button", "reset", "file", "image"}):
                return
            if kind in {"checkbox", "radio"} and "checked" not in values:
                return
            raw = values.get("value")
            default = "on" if kind in {"checkbox", "radio"} else ""
            self.pairs.append((str(name), default if raw is None else str(raw)))
        elif (tag == "textarea" and values.get("name") and not inherited_disabled and
              "disabled" not in values):
            self._textarea = (str(values["name"]), [])
        elif (tag == "select" and values.get("name") and not inherited_disabled and
              "disabled" not in values):
            self._select = {
                "name": str(values["name"]), "multiple": "multiple" in values, "options": [],
            }
        elif tag == "optgroup" and self._select is not None:
            self._optgroups.append(inherited_disabled or "disabled" in values)
        elif tag == "option" and self._select is not None:
            self._option = {
                "value": values.get("value"), "selected": "selected" in values,
                "disabled": inherited_disabled or "disabled" in values or any(self._optgroups),
                "text": [],
            }

    def handle_data(self, data: str) -> None:
        if self._textarea is not None:
            self._textarea[1].append(data)
        if self._option is not None:
            self._option["text"].append(data)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if not self.in_form:
            return
        if tag == "textarea" and self._textarea is not None:
            self.pairs.append((self._textarea[0], "".join(self._textarea[1])))
            self._textarea = None
        elif tag == "option" and self._option is not None and self._select is not None:
            value = self._option["value"]
            if value is None:
                value = "".join(self._option["text"]).strip()
            self._select["options"].append((str(value), self._option["selected"], self._option["disabled"]))
            self._option = None
        elif tag == "select" and self._select is not None:
            options = [item for item in self._select["options"] if not item[2]]
            selected = [item[0] for item in options if item[1]]
            if not selected and options and not self._select["multiple"]:
                selected = [options[0][0]]
            self.pairs.extend((self._select["name"], value) for value in selected)
            self._select = None
            self._option = None
            self._optgroups = []
        elif tag == "optgroup" and self._optgroups:
            self._optgroups.pop()
        elif tag == "legend" and self._fieldsets:
            self._fieldsets[-1]["legend_active"] = False
        elif tag == "fieldset" and self._fieldsets:
            self._fieldsets.pop()
        elif tag == "form":
            self.in_form = False
            self.complete = True


def _values(pairs: Sequence[Tuple[str, str]], name: str) -> List[str]:
    return [value for key, value in pairs if key == name]


def _one(pairs: Sequence[Tuple[str, str]], name: str, *, required: bool = True) -> str:
    found = _values(pairs, name)
    if len(found) > 1:
        raise TermSEOError("unexpected_form", "The term form contains a duplicate singleton field.", field=name)
    if not found:
        if required:
            raise TermSEOError("missing_form_field", "The term form is missing a required field.", field=name)
        return ""
    return found[0]


def _validate_form(parser: _EditTagFormParser, term_id: int, taxonomy: str) -> Dict[str, Any]:
    if parser.found != 1 or not parser.complete:
        raise TermSEOError("unexpected_form", "WordPress did not expose one complete form#edittag.")
    action_path = urlsplit(parser.action).path
    if parser.method != "post" or action_path not in {"edit-tags.php", "/wp-admin/edit-tags.php"}:
        raise TermSEOError("unexpected_form", "The term edit form method or action was unexpected.")
    pairs = parser.pairs
    expected = {"tag_ID": str(term_id), "taxonomy": taxonomy, "action": "editedtag"}
    for name, value in expected.items():
        if _one(pairs, name) != value:
            raise TermSEOError("identity_mismatch", "The term form identity did not match the target.", field=name)
    for name in TOKEN_FIELDS:
        found = _values(pairs, name)
        if len(found) != 1:
            raise TermSEOError(
                "missing_form_field", "The term form did not expose one required security nonce.", field=name,
            )
        if not found[0].strip():
            raise TermSEOError(
                "authentication_required", "The term form contains an empty security nonce.", field=name,
            )
    for name in (*TITLE_FIELDS.values(), *SOCIAL_FIELDS.values()):
        _one(pairs, name)
    return {"pairs": pairs, "method": parser.method, "action": parser.action}


def _read_form(client: Any, term_id: int, taxonomy: str) -> Dict[str, Any]:
    path = TERM_EDIT_PATH.format(taxonomy=taxonomy, term_id=term_id)
    page = _decode_html(_safe_request(client, path, method="GET", raw=True, session=True))
    if _looks_like_login(page):
        raise TermSEOError("authentication_required", "The term edit route returned a login page.")
    parser = _EditTagFormParser()
    parser.feed(page)
    parser.close()
    return _validate_form(parser, term_id, taxonomy)


def _category_core(raw: Mapping[str, Any], term_id: int) -> Dict[str, Any]:
    if int(raw.get("id", 0) or 0) != term_id:
        raise TermSEOError("identity_mismatch", "WooCommerce returned a different product category ID.")
    image = raw.get("image")
    image_id = int(image.get("id", 0) or 0) if isinstance(image, Mapping) else 0
    core = {
        "id": term_id,
        "name": str(raw.get("name", "")),
        "slug": str(raw.get("slug", "")),
        "parent": int(raw.get("parent", 0) or 0),
        "description": str(raw.get("description", "")),
        "image_id": image_id,
        "display": str(raw.get("display", "")),
        "menu_order": int(raw.get("menu_order", 0) or 0),
    }
    if not core["slug"]:
        raise TermSEOError("invalid_response", "WooCommerce did not return the product category slug.")
    return core


def _read_category(client: Any, term_id: int) -> Dict[str, Any]:
    raw = _safe_request(client, CATEGORY_PATH.format(term_id=term_id), method="GET")
    if not isinstance(raw, Mapping):
        raise TermSEOError("invalid_response", "WooCommerce category endpoint did not return an object.")
    return _category_core(raw, term_id)


def _read_media(client: Any, media_id: int) -> Dict[str, Any]:
    raw = _safe_request(client, f"/wp-json/wp/v2/media/{media_id}?context=edit", method="GET")
    if not isinstance(raw, Mapping) or int(raw.get("id", 0) or 0) != media_id:
        raise TermSEOError("media_identity_mismatch", "The requested social image could not be verified.")
    details = raw.get("media_details") if isinstance(raw.get("media_details"), Mapping) else {}
    media = {
        "id": media_id,
        "source_url": str(raw.get("source_url", "")),
        "width": int(details.get("width", 0) or 0),
        "height": int(details.get("height", 0) or 0),
    }
    if not media["source_url"] or media["width"] <= 0 or media["height"] <= 0:
        raise TermSEOError("invalid_social_media", "Social media must have a URL and positive dimensions.")
    return media


def _plugin_protected(pairs: Sequence[Tuple[str, str]]) -> List[Tuple[str, str]]:
    mutable = set(SAFE_FIELD_MAP.values()) | set(IMAGE_AUX_FIELDS) | {
        "siteseo_metabox_nonce", "analysis_tabs", "siteseo_social_use_og_settings",
    }
    return [(key, value) for key, value in pairs if key.startswith("siteseo_") and key not in mutable]


def _form_fingerprint(pairs: Sequence[Tuple[str, str]]) -> str:
    stable = [
        (key, value) for key, value in pairs
        if "referer" not in key.lower() and "nonce" not in key.lower()
    ]
    packed = json.dumps(stable, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(packed.encode("utf-8")).hexdigest()


def _snapshot(client: Any, term_id: int, taxonomy: str) -> Dict[str, Any]:
    category = _read_category(client, term_id)
    form = _read_form(client, term_id, taxonomy)
    pairs = form["pairs"]
    try:
        form_parent_raw = _one(pairs, "parent")
        form_parent = 0 if form_parent_raw in {"", "-1"} else int(form_parent_raw)
        thumbnail_raw = _one(pairs, "product_cat_thumbnail_id")
        form_thumbnail = int(thumbnail_raw or 0)
    except ValueError as exc:
        raise TermSEOError("unexpected_form", "The term form contains an invalid numeric core field.") from exc
    form_display = _one(pairs, "display_type") or "default"
    crosscheck = {
        "name": _one(pairs, "name"),
        "slug": _one(pairs, "slug"),
        "parent": form_parent,
        "description": _one(pairs, "description"),
        "image_id": form_thumbnail,
        "display": form_display,
    }
    mismatches = [key for key, value in crosscheck.items() if category.get(key) != value]
    if mismatches:
        raise TermSEOError(
            "identity_mismatch",
            "The WooCommerce category and WordPress term form did not describe the same current object.",
            fields=mismatches,
        )
    seo = {safe: _one(pairs, field) for safe, field in SAFE_FIELD_MAP.items()}
    return {
        "category": category,
        "seo": seo,
        "form": form,
        "form_fingerprint": _form_fingerprint(form["pairs"]),
        "protected_plugin_fields": _plugin_protected(form["pairs"]),
    }


def _public(snapshot: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "ok": True,
        "category": dict(snapshot["category"]),
        "seo": dict(snapshot["seo"]),
        "capabilities": {
            "title": True,
            "description": True,
            "social_titles_descriptions": True,
            "social_images": True,
            "focus_keywords": False,
            "score": False,
        },
    }


def _positive_id(value: Any, field: str) -> int:
    if isinstance(value, bool):
        raise TermSEOError("invalid_input", f"{field} must be a positive integer.", field=field)
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise TermSEOError("invalid_input", f"{field} must be a positive integer.", field=field) from exc
    if number <= 0 or str(value).strip() != str(number):
        raise TermSEOError("invalid_input", f"{field} must be a positive integer.", field=field)
    return number


def _clean_text(value: Any, field: str, limit: int) -> str:
    if not isinstance(value, str):
        raise TermSEOError("invalid_input", f"{field} must be a string.", field=field)
    cleaned = " ".join(value.split())
    if len(cleaned) > limit:
        raise TermSEOError("invalid_input", f"{field} is too long.", field=field, max_chars=limit)
    return cleaned


def _normalize_data(data: Mapping[str, Any]) -> Dict[str, Any]:
    unknown = sorted(set(data) - ALLOWED_DATA_KEYS)
    if unknown:
        raise TermSEOError(
            "unsupported_fields",
            "The requested taxonomy fields are not supported by this verified adapter.",
            fields=unknown,
        )
    normalized: Dict[str, Any] = {}
    for field in ("seo_title", "facebook_title", "x_title"):
        if field in data:
            normalized[field] = _clean_text(data[field], field, 300)
    for field in ("description", "facebook_description", "x_description"):
        if field in data:
            normalized[field] = _clean_text(data[field], field, 1000)
    for field in ("use_category_image", "copy_seo_to_social"):
        if field in data:
            if data[field] is not True:
                raise TermSEOError("invalid_input", f"{field} accepts only true when supplied.", field=field)
            normalized[field] = True
    if "social_media_id" in data:
        normalized["social_media_id"] = _positive_id(data["social_media_id"], "social_media_id")
    if normalized.get("use_category_image") and "social_media_id" in normalized:
        raise TermSEOError("invalid_input", "use_category_image and social_media_id are mutually exclusive.")
    if "expected_slug" in data:
        slug = str(data["expected_slug"]).strip()
        if not slug:
            raise TermSEOError("invalid_input", "expected_slug cannot be empty.")
        normalized["expected_slug"] = slug
    writable = set(normalized) - {"expected_slug"}
    if not writable:
        raise TermSEOError("invalid_input", "No supported term SEO changes were requested.")
    if normalized.get("copy_seo_to_social"):
        if "seo_title" not in normalized or "description" not in normalized:
            raise TermSEOError(
                "invalid_input", "copy_seo_to_social requires seo_title and description in the same request.",
            )
        conflicts = sorted(set(normalized) & {
            "facebook_title", "facebook_description", "x_title", "x_description",
        })
        if conflicts:
            raise TermSEOError("invalid_input", "copy_seo_to_social conflicts with explicit social text.", fields=conflicts)
        normalized.update({
            "facebook_title": normalized["seo_title"],
            "facebook_description": normalized["description"],
            "x_title": normalized["seo_title"],
            "x_description": normalized["description"],
        })
    return normalized


def _check_slug(category: Mapping[str, Any], expected_slug: Optional[str]) -> None:
    if expected_slug is not None and category.get("slug") != expected_slug:
        raise TermSEOError(
            "identity_mismatch", "The product category slug did not match the expected target.",
            expected_slug=expected_slug, actual_slug=category.get("slug"),
        )


def _replace(pairs: List[Tuple[str, str]], name: str, values: Sequence[str]) -> None:
    positions = [index for index, pair in enumerate(pairs) if pair[0] == name]
    insert_at = positions[0] if positions else len(pairs)
    pairs[:] = [pair for pair in pairs if pair[0] != name]
    for offset, value in enumerate(values):
        pairs.insert(insert_at + offset, (name, value))


def _prepare(
    client: Any,
    snapshot: Mapping[str, Any],
    data: Mapping[str, Any],
) -> Tuple[List[Tuple[str, str]], Dict[str, str], List[str], Optional[Dict[str, Any]]]:
    pairs = list(snapshot["form"]["pairs"])
    current = dict(snapshot["seo"])
    requested: Dict[str, str] = {}
    title_requested = any(field in data for field in TITLE_FIELDS)
    social_requested = any(field in data for field in (
        "facebook_title", "facebook_description", "x_title", "x_description",
        "use_category_image", "social_media_id", "copy_seo_to_social",
    ))
    tabs: List[str] = []
    if title_requested:
        tabs.append("title-settings")
        for safe, html_name in TITLE_FIELDS.items():
            value = str(data.get(safe, current[safe]))
            _replace(pairs, html_name, [value])
            if safe in data:
                requested[safe] = value

    media: Optional[Dict[str, Any]] = None
    if data.get("use_category_image"):
        media_id = int(snapshot["category"]["image_id"])
        if media_id <= 0:
            raise TermSEOError("category_image_required", "The product category has no image to use for social media.")
        media = _read_media(client, media_id)
    elif "social_media_id" in data:
        media = _read_media(client, int(data["social_media_id"]))

    if social_requested:
        tabs.append("social-settings")
        social_values = {safe: str(data.get(safe, current[safe])) for safe in SOCIAL_FIELDS}
        if media is not None:
            social_values["facebook_image"] = str(media["source_url"])
            social_values["x_image"] = str(media["source_url"])
        for safe, html_name in SOCIAL_FIELDS.items():
            _replace(pairs, html_name, [social_values[safe]])
            if safe in data or (media is not None and safe in {"facebook_image", "x_image"}):
                requested[safe] = social_values[safe]
        if media is not None:
            for html_name, key in IMAGE_AUX_FIELDS.items():
                _replace(pairs, html_name, [str(media[key])])
        # With no new image, the freshly read hidden controls remain byte-for-byte unchanged.

    _replace(pairs, "analysis_tabs", [json.dumps(tabs, separators=(",", ":"))])
    _replace(pairs, "action", ["editedtag"])
    _replace(pairs, "tag_ID", [str(snapshot["category"]["id"])])
    _replace(pairs, "taxonomy", ["product_cat"])
    _replace(pairs, "post_type", ["product"])
    return pairs, requested, tabs, media


def read_term_seo(client: Any, term_id: int, taxonomy: str = "product_cat") -> Dict[str, Any]:
    """Read safe product-category SiteSEO fields through existing HTTP interfaces."""
    term_id = _positive_id(term_id, "term_id")
    if taxonomy != "product_cat":
        raise TermSEOError("unsupported_taxonomy", "Only WooCommerce product_cat is verified.")
    return _public(_snapshot(client, term_id, taxonomy))


def apply_term_seo(
    client: Any,
    term_id: int,
    data: Mapping[str, Any],
    *,
    taxonomy: str = "product_cat",
    execute: bool = False,
    expected_slug: Optional[str] = None,
) -> Dict[str, Any]:
    """Plan or apply category title/social SEO while preserving the full term form."""
    term_id = _positive_id(term_id, "term_id")
    if taxonomy != "product_cat":
        raise TermSEOError("unsupported_taxonomy", "Only WooCommerce product_cat is verified.")
    normalized = _normalize_data(data)
    data_slug = normalized.pop("expected_slug", None)
    if expected_slug and data_slug and expected_slug != data_slug:
        raise TermSEOError("invalid_input", "CLI and data expected_slug values disagree.")
    guard_slug = expected_slug or data_slug

    initial = _snapshot(client, term_id, taxonomy)
    _check_slug(initial["category"], guard_slug)
    _pairs, requested, tabs, media = _prepare(client, initial, normalized)
    plan: Dict[str, Any] = {
        "ok": True,
        "mode": "plan",
        "category": dict(initial["category"]),
        "requested_seo": requested,
        "selected_tabs": tabs,
        "social_media": media,
        "capabilities": _public(initial)["capabilities"],
        "will_publish_products_or_posts": False,
    }
    if not execute:
        return plan

    fresh = _snapshot(client, term_id, taxonomy)
    _check_slug(fresh["category"], guard_slug)
    if (initial["category"] != fresh["category"] or
            initial["form_fingerprint"] != fresh["form_fingerprint"]):
        raise TermSEOError(
            "term_changed_during_operation",
            "The category or edit form changed after planning; no update was submitted.",
            term_id=term_id,
        )
    pairs, requested, tabs, media = _prepare(client, fresh, normalized)
    body = urlencode(pairs, doseq=False).encode("utf-8")
    try:
        _safe_request(
            client,
            TERM_SAVE_PATH,
            data=body,
            method="POST",
            raw=True,
            session=True,
            headers={"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"},
        )
    except TermSEOError as exc:
        if exc.code == "uncertain_write":
            exc.details.update({"term_id": term_id, "slug": fresh["category"]["slug"]})
        raise

    try:
        after = _snapshot(client, term_id, taxonomy)
    except TermSEOError as exc:
        if exc.code == "identity_mismatch":
            raise TermSEOError(
                "core_category_changed",
                "The WooCommerce category and WordPress term form diverged after the SEO update.",
                fields=exc.details.get("fields", []),
            ) from exc
        raise
    _check_slug(after["category"], guard_slug)
    mismatches = [key for key, value in requested.items() if after["seo"].get(key) != value]
    unrequested_changed = [
        key for key, value in fresh["seo"].items()
        if key not in requested and after["seo"].get(key) != value
    ]
    if mismatches or unrequested_changed:
        raise TermSEOError(
            "save_verification_failed",
            "The term SEO readback did not match the requested and preserved values.",
            requested_mismatches=mismatches,
            unrequested_changes=unrequested_changed,
        )
    if fresh["category"] != after["category"]:
        raise TermSEOError(
            "core_category_changed",
            "A WooCommerce category field changed during the SEO update.",
            fields=[key for key in fresh["category"] if fresh["category"][key] != after["category"].get(key)],
        )
    if fresh["protected_plugin_fields"] != after["protected_plugin_fields"]:
        raise TermSEOError(
            "protected_seo_changed",
            "Advanced, robots, canonical, or redirect controls changed unexpectedly.",
        )
    result = _public(after)
    result.update({
        "mode": "executed", "verified": True, "selected_tabs": tabs,
        "social_media": media, "will_publish_products_or_posts": False,
    })
    return result


def _write_result(result: Mapping[str, Any], output: Optional[str], protected: Iterable[Path]) -> None:
    rendered = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if not output:
        sys.stdout.write(rendered)
        return
    output_path = Path(output).expanduser().resolve()
    if output_path in {Path(item).resolve() for item in protected}:
        raise TermSEOError(
            "protected_output_path", "The report cannot overwrite profile, credentials, session, or input data.",
        )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(rendered, encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Read or update SiteSEO for a WooCommerce product category.")
    parser.add_argument("--profile", required=True, help="Path to a wp-content-api profile.")
    parser.add_argument("--term-id", required=True, type=int, help="Positive WooCommerce product category ID.")
    parser.add_argument("--taxonomy", default="product_cat", choices=("product_cat",))
    parser.add_argument("--expected-slug", help="Optional identity guard checked before any update.")
    parser.add_argument("--output", help="Optional safe JSON report path.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("read", help="Read stored term SEO fields and capabilities.")
    apply_parser = commands.add_parser("apply", help="Plan or execute a verified term SEO update.")
    apply_parser.add_argument("--data", required=True, help="JSON file containing supported term SEO fields.")
    apply_parser.add_argument("--execute", action="store_true", help="Submit the update; omitted means dry run.")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    protected = {Path(args.profile).expanduser().resolve()}
    try:
        if args.term_id <= 0:
            raise TermSEOError("invalid_input", "term_id must be a positive integer.")
        profile = load_profile(args.profile)
        client = make_client(profile)
        protected.update(getattr(client, "protected_files", set()))
        if args.command == "read":
            result = read_term_seo(client, args.term_id, args.taxonomy)
        else:
            data_path = Path(args.data).expanduser().resolve()
            if data_path in {Path(item).resolve() for item in protected}:
                raise TermSEOError("protected_input_path", "Credential files cannot be used as term SEO data.")
            protected.add(data_path)
            result = apply_term_seo(
                client,
                args.term_id,
                load_data(args.data),
                taxonomy=args.taxonomy,
                execute=args.execute,
                expected_slug=args.expected_slug,
            )
        _write_result(result, args.output, protected)
        return 0
    except TermSEOError as exc:
        try:
            _write_result(exc.as_dict(), args.output, protected)
        except TermSEOError:
            sys.stdout.write(json.dumps(exc.as_dict(), ensure_ascii=False, indent=2) + "\n")
        return 2
    except Exception:
        result = {
            "ok": False,
            "error": "internal_error",
            "message": "The term SEO adapter encountered an unexpected local error.",
        }
        try:
            _write_result(result, args.output, protected)
        except TermSEOError:
            sys.stdout.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

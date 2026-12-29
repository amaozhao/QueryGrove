#!/usr/bin/env python3
"""Narrow SiteSEO post-meta adapter over the WordPress Abilities REST API.

This adapter uses Application Password Basic authentication only. It can save
and verify SiteSEO metadata, but it cannot refresh SiteSEO content analysis.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import re
import sys
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple
from urllib.parse import urlencode


ABILITIES_PATH = "/wp-json/wp-abilities/v1/abilities"
GET_NAME = "siteseo-posts/seo-data-get"
UPDATE_NAME = "siteseo-posts/seo-data-update"
GET_PATH = ABILITIES_PATH + "/" + GET_NAME
UPDATE_PATH = ABILITIES_PATH + "/" + UPDATE_NAME
GET_RUN_PATH = GET_PATH + "/run"
UPDATE_RUN_PATH = UPDATE_PATH + "/run"

GET_INPUT_FIELDS = {"postId"}
UPDATE_INPUT_FIELDS = {
    "postId", "title", "description", "canonical_url", "focus_keyphrase",
    "robots", "social",
}
SOCIAL_FIELDS = {
    "og_title", "og_description", "og_image", "twitter_title",
    "twitter_description", "twitter_image",
}
DATA_FIELDS = {
    "primary_keyword", "related_keywords", "seo_title", "description",
    "use_featured_image", "facebook_title", "facebook_description",
    "x_title", "x_description",
}
ACTIVE_STATUSES = {"publish", "private", "future"}
STORED_SCORE_SOURCE = "woocommerce_rest.meta_data._siteseo_score"


class SiteSEOAbilitiesError(RuntimeError):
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


def _load_content_api() -> Any:
    try:
        import content_api  # type: ignore
    except ImportError:
        try:
            from . import content_api  # type: ignore
        except ImportError as exc:
            raise SiteSEOAbilitiesError(
                "adapter_unavailable", "Could not import scripts/content_api.py."
            ) from exc
    return content_api


def make_client(profile: Mapping[str, Any]) -> Any:
    try:
        if str(profile.get("rest_auth", "basic")).lower() != "basic":
            raise SiteSEOAbilitiesError(
                "basic_auth_required",
                "SiteSEO Abilities require Application Password Basic authentication; Cookie auth is forbidden.",
            )
        api_profile = dict(profile)
        api_profile["api_only"] = True
        client = _load_content_api().Client(api_profile)
    except SiteSEOAbilitiesError:
        raise
    except Exception as exc:
        raise SiteSEOAbilitiesError(
            "invalid_profile", "Could not initialize the WordPress API client."
        ) from exc
    _require_basic(client)
    return client


def _require_basic(client: Any) -> None:
    if getattr(client, "rest_auth", None) != "basic":
        raise SiteSEOAbilitiesError(
            "basic_auth_required",
            "SiteSEO Abilities require the profile's Application Password Basic authentication.",
        )
    if not getattr(client, "username", "") or not getattr(client, "password", ""):
        raise SiteSEOAbilitiesError(
            "authentication_required", "Application Password REST credentials are unavailable."
        )


def _request(client: Any, path: str, **kwargs: Any) -> Any:
    _require_basic(client)
    try:
        return client.request(path, **kwargs)
    except SiteSEOAbilitiesError:
        raise
    except Exception as exc:
        message = str(exc).lower()
        if "uncertain_write" in message or exc.__class__.__name__ == "UncertainWriteError":
            raise SiteSEOAbilitiesError(
                "uncertain_write",
                "The SiteSEO ability write may have reached WordPress. Read back before any retry.",
                path=path,
            ) from exc
        if any(marker in message for marker in ("401", "403", "unauthorized", "forbidden")):
            raise SiteSEOAbilitiesError(
                "authentication_required", "WordPress rejected the Application Password request."
            ) from exc
        raise SiteSEOAbilitiesError("http_error", "WordPress ability request failed.", path=path) from exc


def _schema_fields(ability: Mapping[str, Any]) -> Tuple[Mapping[str, Any], set]:
    schema = ability.get("input_schema")
    if not isinstance(schema, Mapping) or schema.get("type") != "object":
        raise SiteSEOAbilitiesError("unsupported_schema", "Ability input schema is not an object.")
    properties = schema.get("properties")
    if not isinstance(properties, Mapping) or schema.get("additionalProperties") is not False:
        raise SiteSEOAbilitiesError(
            "unsupported_schema", "Ability input schema does not strictly declare its fields."
        )
    required = schema.get("required")
    if required != ["postId"]:
        raise SiteSEOAbilitiesError("unsupported_schema", "Ability does not require only postId.")
    return properties, set(properties)


def _validate_ability(ability: Mapping[str, Any], name: str) -> None:
    if ability.get("name") != name or ability.get("category") != "siteseo-posts":
        raise SiteSEOAbilitiesError("ability_identity_mismatch", f"Unexpected ability identity for {name}.")
    meta = ability.get("meta")
    if not isinstance(meta, Mapping) or meta.get("show_in_rest") is not True:
        raise SiteSEOAbilitiesError("ability_not_exposed", f"Ability {name} is not exposed in REST.")
    properties, fields = _schema_fields(ability)
    expected = GET_INPUT_FIELDS if name == GET_NAME else UPDATE_INPUT_FIELDS
    if fields != expected:
        raise SiteSEOAbilitiesError(
            "unsupported_schema", f"Ability {name} fields differ from the verified SiteSEO schema."
        )
    if properties.get("postId", {}).get("type") != "integer":
        raise SiteSEOAbilitiesError("unsupported_schema", f"Ability {name} postId is not integer.")
    annotations = meta.get("annotations")
    readonly = annotations.get("readonly") if isinstance(annotations, Mapping) else None
    if name == GET_NAME and readonly is not True:
        raise SiteSEOAbilitiesError("unsupported_schema", "SEO read ability is not marked readonly.")
    if name == UPDATE_NAME:
        if readonly is True:
            raise SiteSEOAbilitiesError("unsupported_schema", "SEO update ability is marked readonly.")
        social = properties.get("social")
        if (not isinstance(social, Mapping) or social.get("additionalProperties") is not False or
                set((social.get("properties") or {}).keys()) != SOCIAL_FIELDS):
            raise SiteSEOAbilitiesError("unsupported_schema", "SEO social schema differs from expected fields.")


def discover(client: Any) -> Dict[str, Any]:
    rows = _request(client, ABILITIES_PATH + "?per_page=100", method="GET")
    if not isinstance(rows, list):
        raise SiteSEOAbilitiesError("invalid_response", "Abilities discovery did not return a list.")
    by_name = {row.get("name"): row for row in rows if isinstance(row, Mapping)}
    for name in (GET_NAME, UPDATE_NAME):
        ability = by_name.get(name)
        if not isinstance(ability, Mapping):
            raise SiteSEOAbilitiesError("ability_unavailable", f"Required ability is absent: {name}")
        _validate_ability(ability, name)
    return {
        "authenticated": True,
        "verified": True,
        "abilities": {
            GET_NAME: {"method": "GET", "run_path": GET_RUN_PATH},
            UPDATE_NAME: {"method": "POST", "run_path": UPDATE_RUN_PATH},
        },
    }


def _positive_id(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise SiteSEOAbilitiesError("invalid_input", "post_id must be a positive integer.")
    return value


def _read_identity(client: Any, post_id: int, post_type: str = "post") -> Dict[str, Any]:
    if post_type not in {"post", "product"}:
        raise SiteSEOAbilitiesError("invalid_input", "post_type must be post or product.")
    rest_base = "posts" if post_type == "post" else "product"
    raw = _request(client, f"/wp-json/wp/v2/{rest_base}/{post_id}?context=edit", method="GET")
    if not isinstance(raw, Mapping) or raw.get("id") != post_id:
        raise SiteSEOAbilitiesError("identity_mismatch", "WordPress content identity did not match.")
    if raw.get("type") != post_type:
        raise SiteSEOAbilitiesError("identity_mismatch", "WordPress content type did not match.")
    return {
        "id": post_id,
        "post_type": post_type,
        "status": str(raw.get("status", "")),
        "slug": str(raw.get("slug", "")),
        "featured_media_id": int(raw.get("featured_media", 0) or 0),
    }


def _read_featured(client: Any, media_id: int) -> Dict[str, Any]:
    if media_id <= 0:
        raise SiteSEOAbilitiesError("featured_image_required", "The post has no featured image.")
    raw = _request(client, f"/wp-json/wp/v2/media/{media_id}?context=edit", method="GET")
    if not isinstance(raw, Mapping) or raw.get("id") != media_id:
        raise SiteSEOAbilitiesError("media_identity_mismatch", "Featured image identity did not match.")
    source_url = str(raw.get("source_url", ""))
    if not source_url:
        raise SiteSEOAbilitiesError("invalid_featured_image", "Featured image has no source URL.")
    return {
        "id": media_id,
        "source_url": source_url,
        "mime_type": str(raw.get("mime_type", "")),
    }


def _run_get(client: Any, post_id: int) -> Dict[str, Any]:
    path = GET_RUN_PATH + "?" + urlencode({"input[postId]": post_id})
    result = _request(client, path, method="GET")
    if not isinstance(result, Mapping):
        raise SiteSEOAbilitiesError("invalid_response", "SEO read ability returned a non-object.")
    required = {"title", "description", "canonical_url", "focus_keyphrase", "seo_score", "robots", "social"}
    if not required.issubset(result):
        raise SiteSEOAbilitiesError("invalid_response", "SEO read ability omitted required fields.")
    return dict(result)


def _normalize_stored_score(value: Any) -> Optional[Any]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError("invalid score type")
    if isinstance(value, str) and not value.strip():
        raise ValueError("empty score")
    try:
        score = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("non-numeric score") from exc
    if not math.isfinite(score) or score < 0 or score > 100:
        raise ValueError("score outside 0..100")
    return int(score) if score.is_integer() else score


def _read_product_stored_score(client: Any, post_id: int) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "stored_score": None,
        "stored_score_source": STORED_SCORE_SOURCE,
    }
    path = f"/wp-json/wc/v3/products/{post_id}?_fields=id,meta_data"
    try:
        raw = _request(client, path, method="GET")
    except SiteSEOAbilitiesError as exc:
        result["stored_score_error"] = exc.code
        return result
    if not isinstance(raw, Mapping) or raw.get("id") != post_id:
        result["stored_score_error"] = "woocommerce_score_identity_mismatch"
        return result
    meta_data = raw.get("meta_data")
    if not isinstance(meta_data, list):
        result["stored_score_error"] = "woocommerce_score_invalid_response"
        return result
    matches = [item for item in meta_data
               if isinstance(item, Mapping) and item.get("key") == "_siteseo_score"]
    if len(matches) > 1:
        result["stored_score_error"] = "woocommerce_score_duplicate_meta"
        return result
    if not matches:
        return result
    try:
        result["stored_score"] = _normalize_stored_score(matches[0].get("value"))
    except ValueError:
        result["stored_score_error"] = "woocommerce_score_invalid_value"
    return result


def read(client: Any, post_id: int, post_type: str = "post") -> Dict[str, Any]:
    post_id = _positive_id(post_id)
    capability = discover(client)
    identity = _read_identity(client, post_id, post_type)
    seo = _run_get(client, post_id)
    analysis = {
        "fresh": False,
        "cached_score": seo.get("seo_score"),
        "analysis_verification_required": True,
    }
    if post_type == "product":
        analysis.update(_read_product_stored_score(client, post_id))
    return {
        "ok": True,
        "capability": capability,
        "content": identity,
        "seo": seo,
        "analysis": analysis,
    }


def _clean_text(value: Any, field: str, maximum: int) -> str:
    if not isinstance(value, str):
        raise SiteSEOAbilitiesError("invalid_input", f"{field} must be a string.")
    cleaned = " ".join(value.split()).strip()
    if not cleaned or len(cleaned) > maximum:
        raise SiteSEOAbilitiesError("invalid_input", f"{field} is empty or too long.")
    return cleaned


def _prepare_input(
    data: Mapping[str, Any],
    featured: Mapping[str, Any],
    post_id: int,
    related_keyword_count: int = 5,
) -> Dict[str, Any]:
    if (type(related_keyword_count) is not int or
            related_keyword_count not in {4, 5}):
        raise SiteSEOAbilitiesError(
            "invalid_input", "related_keyword_count must be 4 or 5."
        )
    if not isinstance(data, Mapping) or set(data) - DATA_FIELDS:
        raise SiteSEOAbilitiesError("invalid_input", "Apply data contains unsupported fields.")
    if data.get("use_featured_image") is not True:
        raise SiteSEOAbilitiesError("invalid_input", "use_featured_image must be true.")
    primary = _clean_text(data.get("primary_keyword"), "primary_keyword", 200)
    related_raw = data.get("related_keywords")
    if (not isinstance(related_raw, list) or
            len(related_raw) != related_keyword_count):
        raise SiteSEOAbilitiesError(
            "invalid_input",
            f"Exactly {related_keyword_count} related keywords are required.",
        )
    related = [_clean_text(value, f"related_keywords[{index}]", 200)
               for index, value in enumerate(related_raw)]
    keywords = [primary, *related]
    if (any("," in value for value in keywords) or
            len({value.casefold() for value in keywords}) != len(keywords)):
        raise SiteSEOAbilitiesError(
            "invalid_input", "All keywords must be unique and contain no commas."
        )
    title = _clean_text(data.get("seo_title"), "seo_title", 300)
    description = _clean_text(data.get("description"), "description", 500)
    facebook_title = _clean_text(data.get("facebook_title", title), "facebook_title", 300)
    facebook_description = _clean_text(
        data.get("facebook_description", description), "facebook_description", 500
    )
    x_title = _clean_text(data.get("x_title", title), "x_title", 300)
    x_description = _clean_text(data.get("x_description", description), "x_description", 500)
    image = featured["source_url"]
    return {
        "postId": post_id,
        "title": title,
        "description": description,
        "focus_keyphrase": ",".join(keywords),
        "social": {
            "og_title": facebook_title,
            "og_description": facebook_description,
            "og_image": image,
            "twitter_title": x_title,
            "twitter_description": x_description,
            "twitter_image": image,
        },
    }


def _verify(expected: Mapping[str, Any], actual: Mapping[str, Any]) -> None:
    for field in ("title", "description", "focus_keyphrase"):
        if actual.get(field) != expected[field]:
            raise SiteSEOAbilitiesError("save_verification_failed", f"SEO field mismatch: {field}")
    social = actual.get("social")
    if not isinstance(social, Mapping):
        raise SiteSEOAbilitiesError("save_verification_failed", "SEO social readback is missing.")
    for field, value in expected["social"].items():
        if social.get(field) != value:
            raise SiteSEOAbilitiesError("save_verification_failed", f"SEO social mismatch: {field}")


def apply(
    client: Any,
    post_id: int,
    data: Mapping[str, Any],
    execute: bool = False,
    allow_update_published: bool = False,
    post_type: str = "post",
    related_keyword_count: int = 5,
) -> Dict[str, Any]:
    post_id = _positive_id(post_id)
    capability = discover(client)
    identity_before = _read_identity(client, post_id, post_type)
    if identity_before["status"] in ACTIVE_STATUSES and not allow_update_published:
        raise SiteSEOAbilitiesError(
            "published_update_not_allowed",
            "Updating published, scheduled, or private content requires --allow-update-published.",
        )
    featured = _read_featured(client, identity_before["featured_media_id"])
    before = _run_get(client, post_id)
    ability_input = _prepare_input(
        data, featured, post_id, related_keyword_count=related_keyword_count
    )
    base = {
        "ok": True,
        "mode": "executed" if execute else "plan",
        "capability": capability,
        "content": identity_before,
        "featured_media": featured,
        "planned_input": ability_input,
        "analysis": {
            "fresh": False,
            "cached_score": before.get("seo_score"),
            "analysis_verification_required": True,
            "profile_min_score_ignored": True,
        },
    }
    if not execute:
        return base

    response = _request(
        client, UPDATE_RUN_PATH, data={"input": ability_input}, method="POST"
    )
    if not isinstance(response, Mapping) or response.get("updated") is not True:
        raise SiteSEOAbilitiesError("invalid_response", "SEO update ability did not confirm an update.")
    after = _run_get(client, post_id)
    identity_after = _read_identity(client, post_id, post_type)
    if identity_after != identity_before:
        raise SiteSEOAbilitiesError(
            "object_changed_during_operation", "The WordPress post identity changed during SEO update."
        )
    _verify(ability_input, after)
    for preserved in ("canonical_url", "robots"):
        if after.get(preserved) != before.get(preserved):
            raise SiteSEOAbilitiesError(
                "preservation_failed", f"Unrequested SEO field changed: {preserved}"
            )
    base.update({
        "content": identity_after,
        "seo": after,
        "verified": True,
        "preserved": {"canonical_url": after.get("canonical_url"), "robots": after.get("robots")},
    })
    base["analysis"]["cached_score"] = after.get("seo_score")
    return base


def load_json(path: str, kind: str) -> Dict[str, Any]:
    source = Path(path).expanduser().resolve()
    try:
        value = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SiteSEOAbilitiesError(f"invalid_{kind}", f"Could not read {kind} JSON.") from exc
    if not isinstance(value, dict):
        raise SiteSEOAbilitiesError(f"invalid_{kind}", f"{kind} JSON must be an object.")
    return value


def load_profile(path: str) -> Dict[str, Any]:
    profile_path = Path(path).expanduser().resolve()
    value = load_json(path, "profile")
    value["_profile_path"] = str(profile_path)
    value["_profile_dir"] = str(profile_path.parent)
    return value


def _write_result(result: Mapping[str, Any], output: Optional[str], protected: Iterable[Path]) -> None:
    rendered = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if output:
        path = Path(output).expanduser().resolve()
        if path in {Path(item).resolve() for item in protected}:
            raise SiteSEOAbilitiesError("protected_output_path", "Output cannot overwrite credentials.")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Read and update SiteSEO metadata through WordPress Abilities.")
    parser.add_argument("--profile", required=True)
    parser.add_argument("--post-id", required=True, type=int)
    parser.add_argument("--post-type", choices=("post", "product"), default="post")
    parser.add_argument("--output")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("read")
    apply_parser = commands.add_parser("apply")
    apply_parser.add_argument("--data", required=True)
    apply_parser.add_argument("--execute", action="store_true")
    apply_parser.add_argument("--allow-update-published", action="store_true")
    apply_parser.add_argument(
        "--related-keyword-count", type=int, choices=(4, 5), default=5,
        help="required related-keyword count for the target site",
    )
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    protected = {Path(args.profile).expanduser().resolve()}
    try:
        profile = load_profile(args.profile)
        client = make_client(profile)
        protected.update(getattr(client, "protected_files", set()))
        if args.command == "read":
            result = read(client, args.post_id, args.post_type)
        else:
            data_path = Path(args.data).expanduser().resolve()
            if data_path in {Path(item).resolve() for item in protected}:
                raise SiteSEOAbilitiesError("protected_input_path", "Credentials cannot be apply data.")
            result = apply(
                client, args.post_id, load_json(args.data, "input"),
                execute=args.execute,
                allow_update_published=args.allow_update_published,
                post_type=args.post_type,
                related_keyword_count=args.related_keyword_count,
            )
        _write_result(result, args.output, protected)
        return 0
    except SiteSEOAbilitiesError as exc:
        try:
            _write_result(exc.as_dict(), args.output, protected)
        except SiteSEOAbilitiesError:
            sys.stdout.write(json.dumps(exc.as_dict(), ensure_ascii=False, indent=2) + "\n")
        return 2
    except Exception:
        result = {"ok": False, "error": "internal_error", "message": "Unexpected local adapter error."}
        try:
            _write_result(result, args.output, protected)
        except SiteSEOAbilitiesError:
            sys.stdout.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

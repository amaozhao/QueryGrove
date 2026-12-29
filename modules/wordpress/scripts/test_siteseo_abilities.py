#!/usr/bin/env python3

from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from urllib.parse import parse_qs, urlsplit


SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

import content_api  # noqa: E402
import siteseo_abilities as adapter  # noqa: E402


def ability_rows():
    snapshot = {
        "type": "object",
        "properties": {
            "title": {"type": ["string", "null"]},
            "description": {"type": ["string", "null"]},
            "canonical_url": {"type": ["string", "null"]},
            "focus_keyphrase": {"type": ["string", "null"]},
            "seo_score": {"type": ["string", "null"]},
            "robots": {"type": "object"},
            "social": {"type": "object"},
        },
    }
    social = {
        "type": "object",
        "properties": {name: {"type": ["string", "null"]}
                       for name in adapter.SOCIAL_FIELDS},
        "additionalProperties": False,
    }
    return [
        {
            "name": adapter.GET_NAME,
            "category": "siteseo-posts",
            "input_schema": {
                "type": "object", "properties": {"postId": {"type": "integer"}},
                "required": ["postId"], "additionalProperties": False,
            },
            "output_schema": snapshot,
            "meta": {"show_in_rest": True, "annotations": {"readonly": True}},
        },
        {
            "name": adapter.UPDATE_NAME,
            "category": "siteseo-posts",
            "input_schema": {
                "type": "object",
                "properties": {
                    "postId": {"type": "integer"},
                    "title": {"type": ["string", "null"]},
                    "description": {"type": ["string", "null"]},
                    "canonical_url": {"type": ["string", "null"]},
                    "focus_keyphrase": {"type": ["string", "null"]},
                    "robots": {"type": "object", "additionalProperties": False},
                    "social": social,
                },
                "required": ["postId"], "additionalProperties": False,
            },
            "output_schema": {"type": "object"},
            "meta": {"show_in_rest": True, "annotations": {"readonly": None}},
        },
    ]


class FakeClient:
    rest_auth = "basic"
    username = "editor"
    password = "application-password"
    protected_files = set()

    def __init__(self, status="publish"):
        self.status = status
        self.requests = []
        self.rows = ability_rows()
        self.fail_update = False
        self.last_post_id = 8004
        self.woo_score = "92"
        self.woo_score_entries = None
        self.woo_error = None
        self.woo_product_id = 8002
        self.seo = {
            "title": "Old title",
            "description": "Old description",
            "canonical_url": "https://example.test/canonical",
            "focus_keyphrase": "old keyword",
            "seo_score": "92",
            "robots": {
                "noindex": False, "nofollow": False, "noimageindex": False,
                "noarchive": False, "nosnippet": False,
            },
            "social": {
                "og_title": None, "og_description": None, "og_image": None,
                "twitter_title": None, "twitter_description": None,
                "twitter_image": None,
            },
        }

    def request(self, path, data=None, method=None, **kwargs):
        del kwargs
        verb = method or ("POST" if data is not None else "GET")
        self.requests.append({"path": path, "method": verb, "data": copy.deepcopy(data)})
        parsed = urlsplit(path)
        if parsed.path == adapter.ABILITIES_PATH:
            return copy.deepcopy(self.rows)
        if parsed.path == "/wp-json/wp/v2/posts/8004":
            return {
                "id": 8004, "type": "post", "status": self.status,
                "slug": "watercolor-techniques",
                "featured_media": 8003,
            }
        if parsed.path == "/wp-json/wp/v2/product/8002":
            self.last_post_id = 8002
            return {
                "id": 8002, "type": "product", "status": self.status,
                "slug": "translated-novel", "featured_media": 8003,
            }
        if parsed.path == "/wp-json/wp/v2/media/8003":
            return {
                "id": 8003, "source_url": "https://example.test/cover.webp",
                "mime_type": "image/webp",
            }
        if parsed.path == "/wp-json/wc/v3/products/8002":
            if self.woo_error:
                raise content_api.ContentAPIError(self.woo_error)
            entries = self.woo_score_entries
            if entries is None:
                entries = [] if self.woo_score is ... else [
                    {"id": 99, "key": "_siteseo_score", "value": self.woo_score}
                ]
            return {"id": self.woo_product_id, "meta_data": copy.deepcopy(entries)}
        if parsed.path == adapter.GET_RUN_PATH:
            query = parse_qs(parsed.query)
            if query.get("input[postId]") != [str(self.last_post_id)]:
                raise AssertionError("wrong GET ability input")
            return copy.deepcopy(self.seo)
        if parsed.path == adapter.UPDATE_RUN_PATH:
            if self.fail_update:
                raise content_api.UncertainWriteError("uncertain_write")
            self.assert_input(data["input"])
            supplied = data["input"]
            for field in ("title", "description", "focus_keyphrase"):
                self.seo[field] = supplied[field]
            self.seo["social"] = copy.deepcopy(supplied["social"])
            return {"updated": True, "post": copy.deepcopy(self.seo)}
        raise AssertionError(f"unexpected request: {verb} {path}")

    def assert_input(self, value):
        if value.get("postId") != self.last_post_id:
            raise AssertionError("wrong post id")


class CookieClient(FakeClient):
    rest_auth = "cookie"


class SiteSEOAbilitiesTests(unittest.TestCase):
    data = {
        "primary_keyword": "watercolor techniques for beginners",
        "related_keywords": [
            "watercolor brush basics", "watercolor palette",
            "mixing primary colors", "wet paint exercise", "sketchbook practice",
        ],
        "seo_title": "Watercolor techniques for beginners | Example Press",
        "description": "Understand watercolor techniques for beginners and practice color mixing.",
        "use_featured_image": True,
    }
    custom_count_data = {
        **data,
        "primary_keyword": "portable studio light",
        "related_keywords": [
            "lighting stand kit", "portable camera light",
            "dimmable desk light", "daylight studio light",
        ],
        "seo_title": "Portable Studio Light RFQ | Example Studio",
        "description": "Source a portable studio light by confirmed application requirements.",
    }

    def test_make_client_uses_api_without_loading_optional_session(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            auth = root / "auth.json"
            auth.write_text(json.dumps({"base_url": "https://fake.test",
                                        "username": "editor", "password": "test-app-password"}))
            missing = root / "expired-session.json"
            client = adapter.make_client({"base_url": "https://fake.test",
                                          "auth_file": str(auth), "session_file": str(missing)})
            self.assertTrue(client.api_only)
            self.assertEqual("basic", client.rest_auth)
            self.assertEqual("", client.cookie)
            self.assertIn(missing.resolve(), client.protected_files)

    def test_make_client_reports_cookie_auth_before_loading_credentials(self):
        with self.assertRaises(adapter.SiteSEOAbilitiesError) as error:
            adapter.make_client({"base_url": "https://fake.test", "rest_auth": "cookie",
                                 "auth_file": "/missing/auth.json",
                                 "session_file": "/missing/session.json"})
        self.assertEqual("basic_auth_required", error.exception.code)

    def test_discovery_rejects_cookie_auth_and_schema_drift(self):
        with self.assertRaises(adapter.SiteSEOAbilitiesError) as error:
            adapter.discover(CookieClient())
        self.assertEqual("basic_auth_required", error.exception.code)

        client = FakeClient()
        client.rows[1]["input_schema"]["properties"]["settings"] = {"type": "object"}
        with self.assertRaises(adapter.SiteSEOAbilitiesError) as error:
            adapter.discover(client)
        self.assertEqual("unsupported_schema", error.exception.code)
        self.assertFalse(any(req["method"] == "POST" for req in client.requests))

    def test_read_uses_get_with_json_input_and_marks_cached_score_not_fresh(self):
        client = FakeClient()
        result = adapter.read(client, 8004)
        run = [req for req in client.requests if urlsplit(req["path"]).path == adapter.GET_RUN_PATH]
        self.assertEqual(1, len(run))
        self.assertEqual("GET", run[0]["method"])
        self.assertEqual("92", result["analysis"]["cached_score"])
        self.assertFalse(result["analysis"]["fresh"])
        self.assertTrue(result["analysis"]["analysis_verification_required"])
        self.assertFalse(any(
            urlsplit(req["path"]).path.startswith("/wp-json/wc/v3/products/")
            for req in client.requests
        ))

    def test_apply_maps_six_keywords_and_social_to_current_featured_image(self):
        client = FakeClient()
        result = adapter.apply(
            client, 8004, self.data, execute=True, allow_update_published=True
        )
        updates = [req for req in client.requests if req["path"] == adapter.UPDATE_RUN_PATH]
        self.assertEqual(1, len(updates))
        self.assertEqual("POST", updates[0]["method"])
        payload = updates[0]["data"]["input"]
        self.assertEqual(6, len(payload["focus_keyphrase"].split(",")))
        self.assertNotIn(", ", payload["focus_keyphrase"])
        self.assertNotIn("canonical_url", payload)
        self.assertNotIn("robots", payload)
        self.assertEqual("https://example.test/cover.webp", payload["social"]["og_image"])
        self.assertEqual(payload["social"]["og_image"], payload["social"]["twitter_image"])
        self.assertTrue(result["verified"])
        self.assertEqual("https://example.test/canonical", result["preserved"]["canonical_url"])
        self.assertTrue(result["analysis"]["analysis_verification_required"])
        self.assertTrue(result["analysis"]["profile_min_score_ignored"])

    def test_apply_maps_custom_count_one_plus_four_and_preserves_seo_fields(self):
        client = FakeClient()
        robots_before = copy.deepcopy(client.seo["robots"])
        result = adapter.apply(
            client, 8004, self.custom_count_data, execute=True,
            allow_update_published=True, related_keyword_count=4,
        )
        updates = [req for req in client.requests if req["path"] == adapter.UPDATE_RUN_PATH]
        self.assertEqual(1, len(updates))
        payload = updates[0]["data"]["input"]
        self.assertEqual(5, len(payload["focus_keyphrase"].split(",")))
        self.assertEqual("https://example.test/cover.webp", payload["social"]["og_image"])
        self.assertEqual(payload["social"]["og_image"], payload["social"]["twitter_image"])
        self.assertEqual(payload["focus_keyphrase"], result["seo"]["focus_keyphrase"])
        self.assertEqual(payload["social"], result["seo"]["social"])
        self.assertEqual("https://example.test/canonical", result["preserved"]["canonical_url"])
        self.assertEqual(robots_before, result["preserved"]["robots"])
        self.assertTrue(result["verified"])

    def test_dry_run_and_published_guard_do_not_write(self):
        client = FakeClient()
        with self.assertRaises(adapter.SiteSEOAbilitiesError) as error:
            adapter.apply(client, 8004, self.data)
        self.assertEqual("published_update_not_allowed", error.exception.code)
        self.assertFalse(any(req["path"] == adapter.UPDATE_RUN_PATH for req in client.requests))

        client = FakeClient(status="draft")
        result = adapter.apply(client, 8004, self.data)
        self.assertEqual("plan", result["mode"])
        self.assertFalse(any(req["path"] == adapter.UPDATE_RUN_PATH for req in client.requests))

    def test_uncertain_write_is_not_retried(self):
        client = FakeClient()
        client.fail_update = True
        with self.assertRaises(adapter.SiteSEOAbilitiesError) as error:
            adapter.apply(
                client, 8004, self.data, execute=True, allow_update_published=True
            )
        self.assertEqual("uncertain_write", error.exception.code)
        self.assertEqual(1, sum(req["path"] == adapter.UPDATE_RUN_PATH for req in client.requests))

    def test_rejects_non_six_keyword_payload_and_unrequested_fields(self):
        client = FakeClient(status="draft")
        bad = copy.deepcopy(self.data)
        bad["related_keywords"] = bad["related_keywords"][:-1]
        with self.assertRaises(adapter.SiteSEOAbilitiesError):
            adapter.apply(client, 8004, bad)
        bad = copy.deepcopy(self.data)
        bad["canonical_url"] = "https://example.test/new"
        with self.assertRaises(adapter.SiteSEOAbilitiesError):
            adapter.apply(FakeClient(status="draft"), 8004, bad)

    def test_related_keyword_count_is_explicit_and_strict(self):
        for count in (True, 3, 6, 4.0, "4", None, []):
            with self.subTest(count=count):
                with self.assertRaises(adapter.SiteSEOAbilitiesError) as error:
                    adapter.apply(
                        FakeClient(status="draft"), 8004, self.custom_count_data,
                        related_keyword_count=count,
                    )
                self.assertEqual("invalid_input", error.exception.code)

        with self.assertRaises(adapter.SiteSEOAbilitiesError) as error:
            adapter.apply(FakeClient(status="draft"), 8004, self.custom_count_data)
        self.assertEqual("invalid_input", error.exception.code)

        bad = copy.deepcopy(self.data)
        with self.assertRaises(adapter.SiteSEOAbilitiesError) as error:
            adapter.apply(
                FakeClient(status="draft"), 8004, bad,
                related_keyword_count=4,
            )
        self.assertEqual("invalid_input", error.exception.code)

    def test_product_identity_uses_product_cpt_route_and_stays_stable(self):
        client = FakeClient()
        result = adapter.apply(
            client, 8002, self.data, execute=True,
            allow_update_published=True, post_type="product",
        )
        self.assertEqual("product", result["content"]["post_type"])
        identity_requests = [
            req for req in client.requests
            if urlsplit(req["path"]).path == "/wp-json/wp/v2/product/8002"
        ]
        self.assertEqual(2, len(identity_requests))
        self.assertFalse(any(
            urlsplit(req["path"]).path == "/wp-json/wp/v2/posts/8002"
            for req in client.requests
        ))

    def test_cli_post_type_defaults_to_post_and_accepts_product(self):
        parser = adapter.build_parser()
        default = parser.parse_args([
            "--profile", "profile.json", "--post-id", "1", "read",
        ])
        product = parser.parse_args([
            "--profile", "profile.json", "--post-id", "1",
            "--post-type", "product", "read",
        ])
        custom_count = parser.parse_args([
            "--profile", "profile.json", "--post-id", "1", "apply",
            "--data", "seo.json", "--related-keyword-count", "4",
        ])
        self.assertEqual("post", default.post_type)
        self.assertEqual("product", product.post_type)
        self.assertEqual(4, custom_count.related_keyword_count)

    def test_product_read_reports_woo_stored_score_as_separate_nonfresh_evidence(self):
        client = FakeClient()
        client.seo["seo_score"] = None
        result = adapter.read(client, 8002, "product")
        analysis = result["analysis"]
        self.assertEqual(92, analysis["stored_score"])
        self.assertEqual(adapter.STORED_SCORE_SOURCE, analysis["stored_score_source"])
        self.assertIsNone(analysis["cached_score"])
        self.assertFalse(analysis["fresh"])
        self.assertTrue(analysis["analysis_verification_required"])
        self.assertNotIn("passes_min_score", analysis)
        woo = [req for req in client.requests
               if urlsplit(req["path"]).path == "/wp-json/wc/v3/products/8002"]
        self.assertEqual(1, len(woo))
        self.assertEqual({"_fields": ["id,meta_data"]}, parse_qs(urlsplit(woo[0]["path"]).query))

    def test_product_stored_score_accepts_zero_and_null_or_missing(self):
        client = FakeClient()
        client.woo_score = "0"
        self.assertEqual(0, adapter.read(client, 8002, "product")["analysis"]["stored_score"])

        client = FakeClient()
        client.woo_score = None
        analysis = adapter.read(client, 8002, "product")["analysis"]
        self.assertIsNone(analysis["stored_score"])
        self.assertNotIn("stored_score_error", analysis)

        client = FakeClient()
        client.woo_score = ...
        analysis = adapter.read(client, 8002, "product")["analysis"]
        self.assertIsNone(analysis["stored_score"])
        self.assertNotIn("stored_score_error", analysis)

    def test_product_stored_score_rejects_duplicates_and_invalid_values(self):
        invalid_values = (True, "not-a-score", "NaN", "Infinity", -1, 101)
        for value in invalid_values:
            with self.subTest(value=value):
                client = FakeClient()
                client.woo_score = value
                analysis = adapter.read(client, 8002, "product")["analysis"]
                self.assertIsNone(analysis["stored_score"])
                self.assertEqual(
                    "woocommerce_score_invalid_value", analysis["stored_score_error"]
                )
                self.assertFalse(analysis["fresh"])

        client = FakeClient()
        client.woo_score_entries = [
            {"key": "_siteseo_score", "value": "92"},
            {"key": "_siteseo_score", "value": "93"},
        ]
        analysis = adapter.read(client, 8002, "product")["analysis"]
        self.assertIsNone(analysis["stored_score"])
        self.assertEqual("woocommerce_score_duplicate_meta", analysis["stored_score_error"])

    def test_product_stored_score_permission_error_preserves_seo_read(self):
        client = FakeClient()
        client.woo_error = "HTTP 403 for GET product"
        result = adapter.read(client, 8002, "product")
        self.assertEqual("Old title", result["seo"]["title"])
        self.assertIsNone(result["analysis"]["stored_score"])
        self.assertEqual("authentication_required", result["analysis"]["stored_score_error"])
        self.assertNotIn("HTTP 403", json.dumps(result))
        self.assertFalse(result["analysis"]["fresh"])

    def test_product_stored_score_rejects_wrong_woo_product_identity(self):
        client = FakeClient()
        client.woo_product_id = 999
        result = adapter.read(client, 8002, "product")
        self.assertEqual("Old title", result["seo"]["title"])
        self.assertIsNone(result["analysis"]["stored_score"])
        self.assertEqual(
            "woocommerce_score_identity_mismatch",
            result["analysis"]["stored_score_error"],
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)

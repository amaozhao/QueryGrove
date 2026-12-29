#!/usr/bin/env python3
"""Offline behavioral tests for product-category SiteSEO updates.

The tests exercise the public term adapter through the real content_api.Client.
The opener below is an in-memory WordPress origin; it never opens a socket and
models WordPress' successful edit-term redirect explicitly.
"""

from __future__ import annotations

from email.message import Message
import html
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

import content_api  # noqa: E402
import siteseo_terms  # noqa: E402


FIXTURE = SCRIPT_DIR / "fixtures" / "term-edit-siteseo-1.4.2.html"


class FakeResponse:
    def __init__(self, url: str, payload):
        self._url = url
        self._payload = payload if isinstance(payload, bytes) else json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def geturl(self):
        return self._url

    def read(self):
        return self._payload


class FakeTermTransport:
    """Strict fake origin for the actual Client request and redirect policy."""

    def __init__(self, form_html: bytes):
        self.form_html = form_html
        self.requests = []
        self.posts = []
        self.post_mode = "save"
        self.category_after_post = {}
        self.rendered_use_og_checked = None
        self.redirect_location = (
            "/wp-admin/term.php?taxonomy=product_cat&tag_ID=8010&post_type=product&message=3"
        )
        self.readback_overrides = {}
        self.category = {
            "id": 8010,
            "name": "Lights",
            "slug": "portable-studio-lights",
            "parent": 0,
            "description": (
                "Portable studio lights for indoor product photography. Compare brightness, "
                "weight, wattage, dimensions and mounting options before requesting a "
                "model-specific quotation."
            ),
            "image": {"id": 8005, "src": "https://fake.test/uploads/lights.webp"},
            "display": "default",
            "menu_order": 7,
        }
        self.media = {
            "id": 8005,
            "source_url": "https://fake.test/uploads/lights.webp",
            "media_details": {"width": 1200, "height": 630},
        }

    def _form_from_pairs(self, pairs):
        values = {key: value for key, value in pairs}
        x_fields = (
            "siteseo_social_twitter_title",
            "siteseo_social_twitter_desc",
            "siteseo_social_twitter_img",
        )
        self.rendered_use_og_checked = all(not values.get(name, "") for name in x_fields)
        controls = "".join(
            '<input type="hidden" name="{}" value="{}">'.format(
                html.escape(key, quote=True), html.escape(value, quote=True)
            )
            for key, value in pairs
            if key != "siteseo_social_use_og_settings"
        )
        if self.rendered_use_og_checked:
            controls += '<input name="siteseo_social_use_og_settings" type="checkbox" checked>'
        return (
            '<form id="edittag" method="post" action="edit-tags.php">'
            + controls
            + "</form>"
        ).encode()

    @staticmethod
    def _redirect(url: str, location: str):
        headers = Message()
        headers["Location"] = location
        return urllib.error.HTTPError(url, 302, "Found", headers, None)

    def open(self, request, timeout=None):
        del timeout
        parsed = urllib.parse.urlsplit(request.full_url)
        method = request.get_method()
        self.requests.append((method, parsed.path, parsed.query))

        if method == "GET" and parsed.path == "/wp-json/wc/v3/products/categories/8010":
            return FakeResponse(request.full_url, self.category)
        if method == "GET" and parsed.path == "/wp-json/wp/v2/media/8005":
            return FakeResponse(request.full_url, self.media)
        if method == "GET" and parsed.path == "/wp-admin/term.php":
            return FakeResponse(request.full_url, self.form_html)
        if method == "POST" and parsed.path == "/wp-admin/edit-tags.php":
            pairs = urllib.parse.parse_qsl(
                (request.data or b"").decode(), keep_blank_values=True, strict_parsing=True
            )
            self.posts.append(pairs)
            if self.post_mode == "uncertain":
                raise urllib.error.URLError("connection lost after accept")
            if self.post_mode == "save":
                saved = [
                    (key, self.readback_overrides.get(key, value)) for key, value in pairs
                ]
                self.form_html = self._form_from_pairs(saved)
                self.category.update(self.category_after_post)
            elif self.post_mode != "ignore":
                raise AssertionError(f"unknown fake POST mode: {self.post_mode}")
            raise self._redirect(request.full_url, self.redirect_location)
        raise AssertionError(f"unexpected fake request: {method} {request.full_url}")


class ProductCategorySiteSEOTests(unittest.TestCase):
    def test_api_only_reports_unsupported_before_loading_credentials(self):
        with self.assertRaises(siteseo_terms.TermSEOError) as error:
            siteseo_terms.make_client({"api_only": True, "auth_file": "/missing/auth.json",
                                       "session_file": "/missing/session.json"})
        self.assertEqual("api_only_unsupported", error.exception.code)

    maxDiff = None

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.session = self.root / "session.json"
        self.session.write_text(json.dumps({"cookie": "wordpress=fake"}), encoding="utf-8")
        self.old_env = dict(os.environ)
        os.environ["TERM_TEST_USER"] = "editor"
        os.environ["TERM_TEST_PASSWORD"] = "application-password"
        self.transport = FakeTermTransport(FIXTURE.read_bytes())
        self.client = self._client()

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old_env)
        self.temp.cleanup()

    def _client(self, *, session=True):
        profile = {
            "base_url": "https://fake.test",
            "username_env": "TERM_TEST_USER",
            "password_env": "TERM_TEST_PASSWORD",
            "_profile_dir": str(self.root),
        }
        if session:
            profile["session_file"] = str(self.session)
        client = content_api.Client(profile)
        client._opener = self.transport
        return client

    def _post_values(self):
        self.assertEqual(1, len(self.transport.posts))
        values = {}
        for key, value in self.transport.posts[0]:
            values.setdefault(key, []).append(value)
        return values

    def _post_count(self):
        return sum(method == "POST" for method, _path, _query in self.transport.requests)

    def test_read_and_dry_run_do_not_post(self):
        read = siteseo_terms.read_term_seo(self.client, 8010)
        dry = siteseo_terms.apply_term_seo(
            self.client,
            8010,
            {"seo_title": "Updated studio lights", "expected_slug": "portable-studio-lights"},
        )

        self.assertEqual("Portable Studio Lights | Example Studio", read["seo"]["seo_title"])
        self.assertEqual("plan", dry["mode"])
        self.assertEqual(["title-settings"], dry["selected_tabs"])
        self.assertFalse(dry["will_publish_products_or_posts"])
        self.assertEqual(0, self._post_count())

    def test_partial_title_update_preserves_core_and_every_other_safe_field(self):
        before = siteseo_terms.read_term_seo(self.client, 8010)
        result = siteseo_terms.apply_term_seo(
            self.client,
            8010,
            {"seo_title": "Studio Lights for Product Photos"},
            execute=True,
            expected_slug="portable-studio-lights",
        )

        self.assertTrue(result["verified"])
        self.assertEqual(before["category"], result["category"])
        self.assertEqual("Studio Lights for Product Photos", result["seo"]["seo_title"])
        for field, value in before["seo"].items():
            if field != "seo_title":
                self.assertEqual(value, result["seo"][field], field)

    def test_submitted_form_preserves_duplicates_checked_and_unchecked_controls(self):
        siteseo_terms.apply_term_seo(
            self.client, 8010, {"seo_title": "Lighting category SEO"}, execute=True
        )
        values = self._post_values()

        self.assertEqual(["FIXTURE_NONCE"], values["_wpnonce"])
        self.assertEqual(["FIXTURE_NONCE"], values["siteseo_metabox_nonce"])
        self.assertEqual(2, len(values["_wp_http_referer"]))
        self.assertEqual(["on"], values["siteseo_social_use_og_settings"])
        for unchecked in (
            "siteseo_robots_index", "siteseo_robots_follow",
            "siteseo_robots_imageindex", "siteseo_robots_archive",
            "siteseo_robots_snippet", "siteseo_redirections_enabled",
        ):
            self.assertNotIn(unchecked, values)
        self.assertEqual([""], values["siteseo_robots_canonical"])
        self.assertEqual(["both"], values["siteseo_redirections_logged_status"])
        self.assertEqual(["301"], values["siteseo_redirections_type"])
        self.assertEqual([""], values["siteseo_redirections_value"])
        self.assertEqual(["Lights"], values["name"])
        self.assertEqual(["portable-studio-lights"], values["slug"])
        self.assertEqual(["-1"], values["parent"])
        self.assertEqual([
            "Portable studio lights for indoor product photography. Compare brightness, weight, "
            "wattage, dimensions and mounting options before requesting a model-specific "
            "quotation."
        ], values["description"])
        self.assertEqual(["8005"], values["product_cat_thumbnail_id"])
        self.assertEqual([json.dumps(["title-settings"], separators=(",", ":"))], values["analysis_tabs"])

    def test_category_image_sets_both_social_images_and_verified_media_metadata(self):
        result = siteseo_terms.apply_term_seo(
            self.client, 8010, {"use_category_image": True}, execute=True
        )
        values = self._post_values()
        image_url = "https://fake.test/uploads/lights.webp"

        self.assertEqual(image_url, result["seo"]["facebook_image"])
        self.assertEqual(image_url, result["seo"]["x_image"])
        self.assertFalse(self.transport.rendered_use_og_checked)
        self.assertEqual(8005, result["social_media"]["id"])
        self.assertEqual([image_url], values["siteseo_social_fb_img"])
        self.assertEqual([image_url], values["siteseo_social_twitter_img"])
        for prefix in ("siteseo_social_fb_img", "siteseo_social_twitter_img"):
            self.assertEqual(["8005"], values[prefix + "_attachment_id"])
            self.assertEqual(["1200"], values[prefix + "_width"])
            self.assertEqual(["630"], values[prefix + "_height"])

    def test_missing_session_or_nonce_rejects_without_post(self):
        with self.assertRaises(siteseo_terms.TermSEOError) as auth_error:
            siteseo_terms.read_term_seo(self._client(session=False), 8010)
        self.assertEqual("authentication_required", auth_error.exception.code)

        self.transport.form_html = self.transport.form_html.replace(
            b'name="siteseo_metabox_nonce"', b'name="missing_siteseo_nonce"'
        )
        with self.assertRaises(siteseo_terms.TermSEOError) as nonce_error:
            siteseo_terms.apply_term_seo(
                self.client, 8010, {"seo_title": "Should not save"}, execute=True
            )
        self.assertEqual("missing_form_field", nonce_error.exception.code)
        self.assertEqual(0, self._post_count())

    def test_blank_nonce_and_rest_form_core_mismatch_reject_before_post(self):
        blank_nonce = FIXTURE.read_bytes().replace(
            b'name="_wpnonce" value="FIXTURE_NONCE"',
            b'name="_wpnonce" value="   "',
            1,
        )
        blank_transport = FakeTermTransport(blank_nonce)
        blank_client = self._client()
        blank_client._opener = blank_transport
        with self.assertRaises(siteseo_terms.TermSEOError) as nonce_error:
            siteseo_terms.apply_term_seo(
                blank_client, 8010, {"seo_title": "Must not save"}, execute=True
            )
        self.assertEqual("authentication_required", nonce_error.exception.code)
        self.assertFalse(blank_transport.posts)

        mismatch_transport = FakeTermTransport(FIXTURE.read_bytes())
        mismatch_transport.category["name"] = "Different REST category"
        mismatch_client = self._client()
        mismatch_client._opener = mismatch_transport
        with self.assertRaises(siteseo_terms.TermSEOError) as mismatch_error:
            siteseo_terms.apply_term_seo(
                mismatch_client, 8010, {"seo_title": "Must not save"}, execute=True
            )
        self.assertEqual("identity_mismatch", mismatch_error.exception.code)
        self.assertFalse(mismatch_transport.posts)

    def test_browser_successful_controls_handle_missing_values_and_disabled_ancestors(self):
        probes = (
            b'<fieldset disabled><input name="disabled_fieldset_probe" value="bad">'
            b'<select name="disabled_select_probe"><option selected value="bad">Bad</option>'
            b'</select></fieldset>'
            b'<select name="disabled_optgroup_probe"><optgroup disabled>'
            b'<option selected value="bad">Bad</option></optgroup></select>'
        )
        form = FIXTURE.read_bytes().replace(
            b'<input type="hidden" name="action"',
            probes + b'<input type="hidden" name="action"',
            1,
        ).replace(
            b'name="siteseo_robots_canonical" placeholder="" value=""',
            b'name="siteseo_robots_canonical" placeholder=""',
            1,
        )
        transport = FakeTermTransport(form)
        client = self._client()
        client._opener = transport

        result = siteseo_terms.apply_term_seo(
            client, 8010, {"seo_title": "Browser control semantics"}, execute=True
        )
        values = {}
        for key, value in transport.posts[0]:
            values.setdefault(key, []).append(value)
        self.assertTrue(result["verified"])
        self.assertEqual([""], values["siteseo_robots_canonical"])
        self.assertNotIn("disabled_fieldset_probe", values)
        self.assertNotIn("disabled_select_probe", values)
        self.assertNotIn("disabled_optgroup_probe", values)

    def test_unsupported_keyword_score_and_protected_mutations_never_post(self):
        unsupported = (
            {"primary_keyword": "studio lights"},
            {"score": 100},
            {"robots": "noindex"},
            {"canonical": "https://fake.test/category/lights"},
            {"redirect": "https://fake.test/new-category"},
        )
        for data in unsupported:
            with self.subTest(data=data), self.assertRaises(siteseo_terms.TermSEOError) as error:
                siteseo_terms.apply_term_seo(self.client, 8010, data, execute=True)
            self.assertEqual("unsupported_fields", error.exception.code)
        self.assertEqual(0, self._post_count())

    def test_category_identity_and_taxonomy_guards_never_post(self):
        with self.assertRaises(siteseo_terms.TermSEOError) as slug_error:
            siteseo_terms.apply_term_seo(
                self.client,
                8010,
                {"seo_title": "Wrong target"},
                execute=True,
                expected_slug="different-category",
            )
        self.assertEqual("identity_mismatch", slug_error.exception.code)

        self.transport.category["id"] = 99
        with self.assertRaises(siteseo_terms.TermSEOError) as id_error:
            siteseo_terms.apply_term_seo(
                self.client, 8010, {"seo_title": "Wrong category ID"}, execute=True
            )
        self.assertEqual("identity_mismatch", id_error.exception.code)

        with self.assertRaises(siteseo_terms.TermSEOError) as taxonomy_error:
            siteseo_terms.apply_term_seo(
                self.client,
                8010,
                {"seo_title": "Wrong taxonomy"},
                taxonomy="category",
                execute=True,
            )
        self.assertEqual("unsupported_taxonomy", taxonomy_error.exception.code)
        self.assertEqual(0, self._post_count())

    def test_form_identity_mismatch_never_posts(self):
        self.transport.form_html = self.transport.form_html.replace(
            b'name="taxonomy" value="product_cat"',
            b'name="taxonomy" value="post_tag"',
            1,
        )
        with self.assertRaises(siteseo_terms.TermSEOError) as error:
            siteseo_terms.apply_term_seo(
                self.client, 8010, {"seo_title": "Wrong form"}, execute=True
            )
        self.assertEqual("identity_mismatch", error.exception.code)
        self.assertEqual(0, self._post_count())

    def test_unknown_and_cross_origin_redirects_are_rejected_without_following(self):
        for location in (
            "/wp-admin/term.php?taxonomy=product_cat&tag_ID=8010&post_type=product&message=9",
            "https://evil.test/wp-admin/term.php?taxonomy=product_cat&tag_ID=8010&post_type=product&message=3",
        ):
            with self.subTest(location=location):
                transport = FakeTermTransport(FIXTURE.read_bytes())
                transport.redirect_location = location
                client = self._client()
                client._opener = transport
                with self.assertRaises(siteseo_terms.TermSEOError) as error:
                    siteseo_terms.apply_term_seo(
                        client, 8010, {"seo_title": "Redirect test"}, execute=True
                    )
                self.assertEqual("http_error", error.exception.code)
                self.assertEqual(1, len(transport.posts))
                self.assertFalse(any(path.startswith("/wp-admin/term.php") for _m, path, _q in transport.requests[5:]))

    def test_accepted_redirect_requires_matching_readback(self):
        self.transport.post_mode = "ignore"
        with self.assertRaises(siteseo_terms.TermSEOError) as error:
            siteseo_terms.apply_term_seo(
                self.client, 8010, {"seo_title": "Server ignored this"}, execute=True
            )
        self.assertEqual("save_verification_failed", error.exception.code)
        self.assertEqual(["seo_title"], error.exception.details["requested_mismatches"])

    def test_readback_change_to_unrequested_field_prevents_false_success(self):
        self.transport.readback_overrides["siteseo_titles_desc"] = "Unexpected server rewrite"
        with self.assertRaises(siteseo_terms.TermSEOError) as error:
            siteseo_terms.apply_term_seo(
                self.client, 8010, {"seo_title": "Requested title"}, execute=True
            )
        self.assertEqual("save_verification_failed", error.exception.code)
        self.assertEqual(["description"], error.exception.details["unrequested_changes"])

    def test_category_core_change_during_save_prevents_false_success(self):
        self.transport.category_after_post["parent"] = 15
        with self.assertRaises(siteseo_terms.TermSEOError) as error:
            siteseo_terms.apply_term_seo(
                self.client, 8010, {"seo_title": "Requested title"}, execute=True
            )
        self.assertEqual("core_category_changed", error.exception.code)
        self.assertEqual(["parent"], error.exception.details["fields"])

    def test_uncertain_write_is_never_reported_as_success(self):
        self.transport.post_mode = "uncertain"
        with self.assertRaises(siteseo_terms.TermSEOError) as error:
            siteseo_terms.apply_term_seo(
                self.client, 8010, {"seo_title": "Connection-loss title"}, execute=True
            )
        self.assertEqual("uncertain_write", error.exception.code)
        self.assertEqual(8010, error.exception.details["term_id"])
        self.assertEqual("portable-studio-lights", error.exception.details["slug"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

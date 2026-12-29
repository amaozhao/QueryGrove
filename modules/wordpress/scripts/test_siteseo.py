#!/usr/bin/env python3
"""Offline behavior tests for the SiteSEO adapter.

The fake client never opens a socket.  These tests cover the mutation gates and
readback contract without requiring a WordPress installation.
"""

from __future__ import annotations

import html
import json
from pathlib import Path
import tempfile
import unittest
from urllib.parse import parse_qs

import siteseo


class FakeClient:
    def __init__(self, status: str = "draft") -> None:
        self.status = status
        self.ajax_posts = []
        self.protected_files = set()
        self.fields = {
            "siteseo_analysis_target_kw": "old,one,two,three,four",
            "siteseo_titles_title": "Old title",
            "siteseo_titles_desc": "Old description",
            "siteseo_social_fb_title": "Old title",
            "siteseo_social_fb_desc": "Old description",
            "siteseo_social_fb_img": "https://example.test/cover.webp",
            "siteseo_social_twitter_title": "Old title",
            "siteseo_social_twitter_desc": "Old description",
            "siteseo_social_twitter_img": "https://example.test/cover.webp",
        }

    def _metabox_html(self) -> bytes:
        inputs = "".join(
            '<input name="{}" value="{}">'.format(html.escape(key), html.escape(value, quote=True))
            for key, value in self.fields.items()
        )
        return (
            '<form><input name="security" value="save-token">'
            '<input name="siteseo_metabox_nonce" value="metabox-token">'
            f"{inputs}</form>"
            '<script>var siteseoAdminAjax = {"nonce":"analysis-token"};</script>'
        ).encode("utf-8")

    def request(
        self,
        path,
        data=None,
        method=None,
        raw=False,
        session=False,
        headers=None,
    ):
        del method, raw, session, headers
        if path.startswith("/wp-json/wp/v2/posts/7"):
            return {"id": 7, "status": self.status, "featured_media": 8}
        if path.startswith("/wp-json/wp/v2/media/8"):
            return {
                "id": 8,
                "source_url": "https://example.test/cover.webp",
                "media_details": {"width": 1200, "height": 700},
            }
        if path.startswith("/wp-admin/admin.php?page=siteseo-metabox-wizard&post=7"):
            return self._metabox_html()
        if path == siteseo.AJAX_PATH:
            posted = {key: values[-1] for key, values in parse_qs(data.decode("utf-8")).items()}
            self.ajax_posts.append(posted)
            if posted["action"] == "siteseo_save_universal_metabox":
                for key, value in posted.items():
                    if (
                        key.startswith("siteseo_")
                        and key != "siteseo_metabox_nonce"
                        and not key.endswith(("_attachment_id", "_width", "_height"))
                    ):
                        self.fields[key] = value
                return b"0"
            if posted["action"] == "siteseo_refresh_analysis":
                return json.dumps(
                    {
                        "success": True,
                        "data": {
                            "analysis_data": {
                                "total_score": 95,
                                "good_count": 1,
                                "warning_count": 1,
                                "error_count": 0,
                                "checks": [
                                    {"label": "Title", "status": "Good"},
                                    {"label": "Canonical URL", "status": "Warning"},
                                    {"label": "Paragraph length", "words": 400},
                                ],
                            }
                        },
                    }
                ).encode("utf-8")
        raise AssertionError(f"Unexpected fake request: {path}")


class SiteSEOTests(unittest.TestCase):
    def test_api_only_reports_unsupported_before_loading_credentials(self):
        with self.assertRaises(siteseo.SiteSEOError) as error:
            siteseo.make_client({"api_only": True, "auth_file": "/missing/auth.json",
                                 "session_file": "/missing/session.json"})
        self.assertEqual("api_only_unsupported", error.exception.code)

    profile = {"seo": {"related_keyword_count": 4}}
    data = {
        "primary_keyword": "Primary",
        "related_keywords": ["One", "Two", "Three", "Four"],
        "seo_title": "SEO title",
        "description": "SEO description",
    }

    def test_read_is_safe_and_never_posts(self):
        client = FakeClient()
        result = siteseo.read_seo(client, 7, "post")
        self.assertEqual([], client.ajax_posts)
        self.assertEqual("draft", result["content"]["status"])
        self.assertNotIn("_tokens", result)
        self.assertNotIn("nonce", json.dumps(result).lower())

    def test_apply_dry_run_never_posts(self):
        client = FakeClient()
        result = siteseo.apply_seo(client, self.profile, 7, "post", self.data)
        self.assertEqual("plan", result["mode"])
        self.assertEqual([], client.ajax_posts)
        self.assertIsNone(result["min_score"])

    def test_execute_saves_reads_back_and_returns_fresh_score(self):
        client = FakeClient()
        result = siteseo.apply_seo(
            client,
            self.profile,
            7,
            "post",
            self.data,
            execute=True,
            min_score=95,
        )
        self.assertEqual(["siteseo_save_universal_metabox", "siteseo_refresh_analysis"], [
            item["action"] for item in client.ajax_posts
        ])
        self.assertEqual("Primary,One,Two,Three,Four", client.ajax_posts[0]["siteseo_analysis_target_kw"])
        self.assertEqual("Primary,One,Two,Three,Four", client.ajax_posts[1]["target_keywords"])
        analysis = result["analysis_result"]["analysis"]
        self.assertEqual(95.0, analysis["total_score"])
        self.assertTrue(analysis["passes_min_score"])
        self.assertEqual(1, len(analysis["warnings"]))
        self.assertEqual(1, len(analysis["auxiliary_checks"]))
        self.assertNotIn("nonce", json.dumps(result).lower())

    def test_refresh_without_threshold_does_not_claim_pass_or_fail(self):
        client = FakeClient()
        result = siteseo.refresh_analysis(client, 7, "post")
        self.assertIsNone(result["analysis"]["min_score"])
        self.assertIsNone(result["analysis"]["passes_min_score"])

    def test_configured_keyword_count_is_enforced(self):
        bad = dict(self.data)
        bad["related_keywords"] = ["One", "Two", "Three"]
        with self.assertRaisesRegex(siteseo.SiteSEOError, "required count"):
            siteseo.apply_seo(FakeClient(), self.profile, 7, "post", bad)

    def test_terms_and_private_updates_are_rejected(self):
        with self.assertRaises(siteseo.SiteSEOError) as term_error:
            siteseo.read_seo(FakeClient(), 7, "term")
        self.assertEqual("unsupported_object_type", term_error.exception.code)
        with self.assertRaises(siteseo.SiteSEOError) as private_error:
            siteseo.apply_seo(FakeClient(status="private"), self.profile, 7, "post", self.data)
        self.assertEqual("published_update_not_allowed", private_error.exception.code)

    def test_report_cannot_overwrite_protected_profile(self):
        with tempfile.TemporaryDirectory() as directory:
            protected = [Path(directory) / name for name in ("profile.json", "auth.json", "session.json")]
            for path in protected:
                path.write_text("protected", encoding="utf-8")
            for path in protected:
                with self.subTest(path=path.name):
                    with self.assertRaises(siteseo.SiteSEOError) as error:
                        siteseo._write_result({"ok": True}, str(path), protected)
                    self.assertEqual("protected_output_path", error.exception.code)
                    self.assertEqual("protected", path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

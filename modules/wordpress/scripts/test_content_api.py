#!/usr/bin/env python3
"""Behavioral tests for the resumable WordPress/Woo/SiteSEO import flow."""

from __future__ import annotations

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
import siteseo  # noqa: E402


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


class FakeWordPressTransport:
    """In-memory origin that exercises the real Client request/auth protocol."""

    def __init__(self):
        self.next_id = 101
        self.records = {}
        self.media_bytes = {}
        self.requests = []
        self.accept_then_disconnect_once = False
        self.did_disconnect = False
        self.mutate_uploaded_bytes = False
        self.wrong_uploaded_mime = False
        self.seo = {}
        self.rest_nonce_payload = b"abc123def4"
        self.rest_nonce_error_code = None

    def _new_id(self):
        value = self.next_id
        self.next_id += 1
        return value

    def _collection(self, path):
        if path == "/wp-json/wp/v2/media":
            return "media", None
        if path == "/wp-json/wp/v2/posts":
            return "post", None
        if path == "/wp-json/wc/v3/products/categories":
            return "product_category", None
        if path == "/wp-json/wc/v3/products/attributes":
            return "product_attribute", None
        parts = path.strip("/").split("/")
        if len(parts) == 7 and parts[:5] == ["wp-json", "wc", "v3", "products", "attributes"] and parts[5].isdigit() and parts[6] == "terms":
            return "attribute_term", int(parts[5])
        if len(parts) == 6 and parts[:4] == ["wp-json", "wc", "v3", "products"] and parts[4].isdigit() and parts[5] == "variations":
            return "variation", int(parts[4])
        if path == "/wp-json/wc/v3/products":
            return "product", None
        return None, None

    def _split_item(self, path):
        pieces = path.rsplit("/", 1)
        if len(pieces) == 2 and pieces[1].isdigit():
            resource, parent = self._collection(pieces[0])
            if resource:
                return resource, parent, int(pieces[1])
        return None, None, None

    def _rows(self, resource, parent=None):
        return [dict(value) for (kind, owner, _), value in self.records.items()
                if kind == resource and owner == parent]

    def _store_json(self, resource, parent, body, obj_id=None):
        data = json.loads(body.decode("utf-8")) if body else {}
        obj_id = obj_id or self._new_id()
        current = dict(self.records.get((resource, parent, obj_id), {}))
        current.update(data)
        current["id"] = obj_id
        if resource in {"post", "product", "variation"}:
            current.setdefault("status", "draft")
        self.records[(resource, parent, obj_id)] = current
        return dict(current)

    def _upload(self, request, body):
        disposition = request.headers.get("Content-disposition", "")
        filename = urllib.parse.unquote(disposition.split("filename=", 1)[1])
        obj_id = self._new_id()
        source_url = "https://fake.test/uploads/" + filename
        row = {
            "id": obj_id,
            "slug": Path(filename).stem,
            "source_url": source_url,
            "mime_type": "image/png" if self.wrong_uploaded_mime else request.headers.get("Content-type"),
            "media_details": {"width": 1200, "height": 630} if filename.endswith(".webp") else {},
        }
        self.records[("media", None, obj_id)] = row
        self.media_bytes[source_url] = body + b"mutated" if self.mutate_uploaded_bytes else body
        return row

    def _metabox(self, post_id):
        values = self.seo.get(post_id, {})
        inputs = {
            "security": "save-nonce",
            "siteseo_metabox_nonce": "metabox-nonce",
            **{field: values.get(field, "") for field in siteseo.SAFE_FIELD_MAP.values()},
        }
        fields = "".join(
            f'<input name="{name}" value="{value}">' for name, value in inputs.items()
        )
        return (fields + '<script>var siteseoAdminAjax = {"nonce":"analysis-nonce"};</script>').encode()

    def open(self, request, timeout=None):
        del timeout
        parsed = urllib.parse.urlsplit(request.full_url)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        method = request.get_method()
        body = request.data or b""
        self.requests.append({
            "method": method,
            "path": path,
            "query": query,
            "authorization": request.headers.get("Authorization"),
            "cookie": request.headers.get("Cookie"),
            "wp_nonce": request.headers.get("X-wp-nonce"),
        })

        if request.full_url in self.media_bytes:
            return FakeResponse(request.full_url, self.media_bytes[request.full_url])

        if path == "/wp-admin/admin.php":
            return FakeResponse(request.full_url, self._metabox(int(query["post"][0])))
        if path == "/wp-admin/admin-ajax.php":
            form = dict(urllib.parse.parse_qsl(body.decode()))
            if method == "GET" and query.get("action") == ["rest-nonce"]:
                if self.rest_nonce_error_code:
                    raise urllib.error.HTTPError(
                        request.full_url, self.rest_nonce_error_code, "failed", {}, None
                    )
                return FakeResponse(request.full_url, self.rest_nonce_payload)
            if form["action"] == "siteseo_save_universal_metabox":
                post_id = int(form["post_id"])
                self.seo[post_id] = {
                    field: form.get(field, "") for field in siteseo.SAFE_FIELD_MAP.values()
                }
                return FakeResponse(request.full_url, b"0")
            raise AssertionError("unexpected SiteSEO action")

        resource, parent, obj_id = self._split_item(path)
        if resource and method == "GET":
            return FakeResponse(request.full_url, self.records[(resource, parent, obj_id)])
        if resource and method == "POST":
            return FakeResponse(request.full_url, self._store_json(resource, parent, body, obj_id))

        resource, parent = self._collection(path)
        if resource and method == "GET":
            rows = self._rows(resource, parent)
            for field in ("slug", "sku"):
                if field in query:
                    rows = [row for row in rows if str(row.get(field, "")) == query[field][0]]
            if resource == "media" and "search" in query:
                needle = query["search"][0]
                rows = [row for row in rows if needle in row.get("slug", "")]
            return FakeResponse(request.full_url, rows)
        if resource and method == "POST":
            result = self._upload(request, body) if resource == "media" else self._store_json(resource, parent, body)
            if self.accept_then_disconnect_once and not self.did_disconnect:
                self.did_disconnect = True
                raise urllib.error.URLError("connection lost after accept")
            return FakeResponse(request.full_url, result)
        raise AssertionError(f"unhandled fake request: {method} {request.full_url}")


class ContentImportBehaviorTests(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "featured.webp").write_bytes(b"RIFF\x04\x00\x00\x00WEBP")
        (self.root / "datasheet.pdf").write_bytes(b"%PDF-1.7\n%%EOF\n")
        (self.root / "sample.txt").write_text(
            "Chapter 1\nA UTF-8 sample with cultivation terms: 灵气.\n", encoding="utf-8"
        )
        (self.root / "product.html").write_text(
            '<p>Verified RX-7 drive in two supplied voltage variants.</p>', encoding="utf-8"
        )
        self.profile = {
            "base_url": "https://fake.test",
            "username_env": "WP_TEST_USER",
            "password_env": "WP_TEST_PASSWORD",
            "session_file": str(self.root / "session.json"),
            "seo": {"adapter": "siteseo", "related_keyword_count": 4},
            "_profile_dir": str(self.root),
        }
        (self.root / "session.json").write_text(json.dumps({"cookie": "wordpress=fake"}))
        self.old_env = dict(os.environ)
        os.environ["WP_TEST_USER"] = "editor"
        os.environ["WP_TEST_PASSWORD"] = "application-password"
        self.transport = FakeWordPressTransport()
        self.client = content_api.Client(self.profile)
        self.client._opener = self.transport
        self.manifest = self.root / "manifest.json"
        self.ledger = self.root / "ledger.json"
        self.manifest.write_text(json.dumps({"operations": self._operations()}), encoding="utf-8")

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old_env)
        self.temp.cleanup()

    def _operations(self):
        return [
            {"key": "featured", "resource": "media", "action": "ensure", "file": "featured.webp",
             "data": {"alt_text": "RX-7 variable drive front view"}},
            {"key": "datasheet", "resource": "media", "action": "ensure", "file": "datasheet.pdf",
             "data": {"alt_text": "RX-7 product datasheet"}},
            {"key": "drives", "resource": "product_category", "action": "ensure",
             "match": {"slug": "variable-drives", "parent": 0},
             "data": {"name": "Variable Drives", "slug": "variable-drives", "parent": 0}},
            {"key": "voltage", "resource": "product_attribute", "action": "ensure",
             "match": {"slug": "voltage"},
             "data": {"name": "Voltage", "slug": "voltage", "type": "select", "order_by": "menu_order", "has_archives": False}},
            {"key": "v24", "resource": "attribute_term", "action": "ensure",
             "attribute_id": {"$ref": "voltage.id"}, "match": {"slug": "24-v"},
             "data": {"name": "24 V", "slug": "24-v"}},
            {"key": "v48", "resource": "attribute_term", "action": "ensure",
             "attribute_id": {"$ref": "voltage.id"}, "match": {"slug": "48-v"},
             "data": {"name": "48 V", "slug": "48-v"}},
            {"key": "product", "resource": "product", "action": "create",
             "match": {"sku": "RX-7"}, "content_file": "product.html",
             "data": {"name": "RX-7 Variable Drive", "slug": "rx-7-variable-drive", "sku": "RX-7",
                      "type": "variable", "status": "draft",
                      "categories": [{"id": {"$ref": "drives.id"}}],
                      "images": [{"id": {"$ref": "featured.id"}}],
                      "attributes": [{"id": {"$ref": "voltage.id"}, "visible": True, "variation": True,
                                      "options": ["24 V", "48 V"]}],
                      "downloads": [{"name": "RX-7 datasheet", "file": {"$ref": "datasheet.source_url"}}]}},
            {"key": "variation24", "resource": "variation", "action": "create",
             "product_id": {"$ref": "product.id"}, "match": {"sku": "RX-7-24V"},
             "data": {"sku": "RX-7-24V", "status": "draft", "attributes": [{"id": {"$ref": "voltage.id"}, "option": "24 V"}]}},
            {"key": "variation48", "resource": "variation", "action": "create",
             "product_id": {"$ref": "product.id"}, "match": {"sku": "RX-7-48V"},
             "data": {"sku": "RX-7-48V", "status": "draft", "attributes": [{"id": {"$ref": "voltage.id"}, "option": "48 V"}]}},
            {"key": "post", "resource": "post", "action": "create", "match": {"slug": "rx-7-guide"},
             "data": {"slug": "rx-7-guide", "status": "draft", "title": "RX-7 setup guide",
                      "featured_media": {"$ref": "featured.id"},
                      "content": {"$html_template": '<h2>RX-7 setup</h2><img src="{{featured.source_url}}" alt="RX-7 drive">'}}},
        ]

    def _seo_data(self, name):
        return {
            "primary_keyword": f"{name} guide",
            "related_keywords": [f"{name} specs", f"{name} setup", f"{name} datasheet", f"{name} voltage"],
            "seo_title": f"{name} Variable Drive Guide",
            "description": f"Verified details for the {name} variable drive and its two supplied voltage variants.",
        }

    def _assert_media_integrity_failure_blocks_dependents(self, failure_mode):
        if failure_mode == "bytes":
            self.transport.mutate_uploaded_bytes = True
        elif failure_mode == "mime":
            self.transport.wrong_uploaded_mime = True
        else:
            self.fail(f"unknown failure mode: {failure_mode}")
        operations = [
            {"key": "featured", "resource": "media", "action": "ensure", "file": "featured.webp",
             "data": {"alt_text": "RX-7 variable drive front view"}},
            {"key": "product", "resource": "product", "action": "create",
             "match": {"sku": "RX-7"},
             "data": {"name": "RX-7 Variable Drive", "slug": "rx-7-variable-drive", "sku": "RX-7",
                      "type": "variable", "status": "draft", "images": [{"id": {"$ref": "featured.id"}}]}},
            {"key": "post", "resource": "post", "action": "create", "match": {"slug": "rx-7-guide"},
             "data": {"slug": "rx-7-guide", "status": "draft", "title": "RX-7 setup guide",
                      "featured_media": {"$ref": "featured.id"}}},
        ]
        self.manifest.write_text(json.dumps({"operations": operations}), encoding="utf-8")
        result = None
        try:
            result = content_api.apply_manifest(self.client, self.manifest, self.ledger, execute=True)
        except content_api.ContentAPIError:
            pass

        ledger = json.loads(self.ledger.read_text())["operations"]
        media = ledger["featured"]
        self.assertEqual("mismatch", media["state"])
        self.assertEqual(101, media["id"])
        self.assertTrue(media["mismatches"])
        self.assertNotIn("product", ledger)
        self.assertNotIn("post", ledger)
        dependent_paths = {"/wp-json/wc/v3/products", "/wp-json/wp/v2/posts"}
        self.assertFalse(any(
            request["method"] == "POST" and request["path"] in dependent_paths
            for request in self.transport.requests
        ))
        if result is not None:
            media_result = next(item for item in result["operations"] if item["key"] == "featured")
            self.assertNotEqual("verified", media_result["state"])

        media_count = len(self.transport._rows("media"))
        media_uploads = sum(
            request["method"] == "POST" and request["path"] == "/wp-json/wp/v2/media"
            for request in self.transport.requests
        )
        try:
            content_api.apply_manifest(self.client, self.manifest, self.ledger, execute=True)
        except content_api.ContentAPIError:
            pass
        replayed = json.loads(self.ledger.read_text())["operations"]["featured"]
        self.assertEqual("mismatch", replayed["state"])
        self.assertEqual(101, replayed["id"])
        self.assertTrue(replayed["mismatches"])
        self.assertEqual(media_count, len(self.transport._rows("media")))
        self.assertEqual(media_uploads, sum(
            request["method"] == "POST" and request["path"] == "/wp-json/wp/v2/media"
            for request in self.transport.requests
        ))

    def test_mutated_uploaded_media_bytes_block_dependent_content(self):
        self._assert_media_integrity_failure_blocks_dependents("bytes")

    def test_wrong_uploaded_media_mime_blocks_dependent_content(self):
        self._assert_media_integrity_failure_blocks_dependents("mime")

    def test_utf8_text_media_upload_is_verified_as_text_plain(self):
        operation = {
            "key": "sample", "resource": "media", "action": "ensure",
            "file": "sample.txt", "data": {"alt_text": "Free novel sample"},
        }
        self.manifest.write_text(json.dumps({"operations": [operation]}), encoding="utf-8")
        result = content_api.apply_manifest(
            self.client, self.manifest, self.ledger, execute=True
        )
        self.assertEqual(1, result["verified"])
        media = self.transport._rows("media")
        self.assertEqual(1, len(media))
        self.assertEqual("text/plain", media[0]["mime_type"])
        self.assertEqual("Free novel sample", media[0]["alt_text"])
        self.assertEqual(
            (self.root / "sample.txt").read_bytes(),
            self.transport.media_bytes[media[0]["source_url"]],
        )

    def test_text_media_rejects_non_utf8_and_nul_before_http(self):
        invalid_files = {
            "invalid-utf8.txt": b"chapter\xff",
            "nul.txt": b"chapter\x00hidden",
        }
        for filename, content in invalid_files.items():
            with self.subTest(filename=filename):
                (self.root / filename).write_bytes(content)
                operation = {
                    "key": "sample", "resource": "media", "action": "ensure",
                    "file": filename, "data": {"alt_text": "Invalid sample"},
                }
                self.manifest.write_text(
                    json.dumps({"operations": [operation]}), encoding="utf-8"
                )
                self.transport.requests.clear()
                with self.assertRaises(content_api.ContentAPIError):
                    content_api.apply_manifest(
                        self.client, self.manifest, self.ledger, execute=True
                    )
                self.assertEqual([], self.transport.requests)

    def test_metadata_only_media_update_targets_existing_id_without_upload(self):
        self.transport.records[("media", None, 8006)] = {
            "id": 8006,
            "slug": "sketchbook-practice-inline",
            "source_url": "https://fake.test/uploads/sketchbook-practice-inline.webp",
            "mime_type": "image/webp",
            "media_details": {"width": 1200, "height": 630},
            "alt_text": "Old alt text",
        }
        operation = {
            "key": "inline-alt", "resource": "media", "action": "update",
            "id": 8006, "match": {"slug": "sketchbook-practice-inline"},
            "data": {"alt_text": "Pencil sketch of a mountain"},
        }
        self.manifest.write_text(json.dumps({"operations": [operation]}), encoding="utf-8")

        result = content_api.apply_manifest(
            self.client, self.manifest, self.ledger, execute=True
        )

        self.assertEqual(1, result["verified"])
        saved = self.transport.records[("media", None, 8006)]
        self.assertEqual(operation["data"]["alt_text"], saved["alt_text"])
        self.assertEqual(
            "https://fake.test/uploads/sketchbook-practice-inline.webp",
            saved["source_url"],
        )
        media_requests = [req for req in self.transport.requests
                          if req["path"].startswith("/wp-json/wp/v2/media")]
        self.assertEqual(
            {"/wp-json/wp/v2/media/8006"},
            {req["path"] for req in media_requests},
        )
        self.assertEqual(1, sum(req["method"] == "POST" for req in media_requests))
        self.assertEqual(2, sum(req["method"] == "GET" for req in media_requests))
        self.assertEqual(1, len(self.transport._rows("media")))
        self.assertFalse(any(req["path"].startswith("/uploads/")
                             for req in self.transport.requests))

    def test_metadata_only_media_update_rejects_wrong_slug_before_write(self):
        self.transport.records[("media", None, 8006)] = {
            "id": 8006,
            "slug": "actual-inline-slug",
            "source_url": "https://fake.test/uploads/actual-inline.webp",
            "alt_text": "Old alt text",
        }
        operation = {
            "key": "inline-alt", "resource": "media", "action": "update",
            "id": 8006, "match": {"slug": "wrong-inline-slug"},
            "data": {"alt_text": "New alt text"},
        }
        self.manifest.write_text(json.dumps({"operations": [operation]}), encoding="utf-8")

        with self.assertRaises(content_api.ContentAPIError):
            content_api.apply_manifest(self.client, self.manifest, self.ledger, execute=True)

        media_requests = [req for req in self.transport.requests
                          if req["path"].startswith("/wp-json/wp/v2/media")]
        self.assertEqual(1, len(media_requests))
        self.assertEqual("GET", media_requests[0]["method"])
        self.assertEqual("/wp-json/wp/v2/media/8006", media_requests[0]["path"])
        self.assertEqual("Old alt text", self.transport.records[("media", None, 8006)]["alt_text"])

    def test_media_without_file_rejects_create_ensure_and_binary_fields(self):
        invalid_operations = (
            {"key": "create", "resource": "media", "action": "create",
             "id": 8006, "match": {"slug": "inline"},
             "data": {"alt_text": "Alt"}},
            {"key": "ensure", "resource": "media", "action": "ensure",
             "id": 8006, "match": {"slug": "inline"},
             "data": {"alt_text": "Alt"}},
            {"key": "source", "resource": "media", "action": "update",
             "id": 8006, "match": {"slug": "inline"},
             "data": {"source_url": "https://fake.test/changed.webp"}},
        )
        for operation in invalid_operations:
            with self.subTest(key=operation["key"]):
                self.transport.requests.clear()
                self.manifest.write_text(
                    json.dumps({"operations": [operation]}), encoding="utf-8"
                )
                with self.assertRaises(content_api.ContentAPIError):
                    content_api.apply_manifest(
                        self.client, self.manifest, self.ledger, execute=True
                    )
                self.assertEqual([], self.transport.requests)

    def test_file_backed_media_operation_rejects_explicit_id(self):
        operation = {
            "key": "featured", "resource": "media", "action": "update",
            "id": 999, "file": "featured.webp", "data": {"alt_text": "Alt"},
        }
        self.manifest.write_text(json.dumps({"operations": [operation]}), encoding="utf-8")
        with self.assertRaises(content_api.ContentAPIError):
            content_api.apply_manifest(self.client, self.manifest, self.ledger, execute=True)
        self.assertEqual([], self.transport.requests)

    def test_dry_run_plans_full_dependency_graph_without_writes(self):
        dry = content_api.apply_manifest(self.client, self.manifest, self.ledger, execute=False)
        self.assertEqual(10, dry["planned"])
        self.assertFalse(any(req["method"] == "POST" for req in self.transport.requests))

    def test_interrupted_resume_replay_and_siteseo_readback(self):
        self.transport.accept_then_disconnect_once = True
        with self.assertRaises(content_api.UncertainWriteError):
            content_api.apply_manifest(self.client, self.manifest, self.ledger, execute=True)
        interrupted = json.loads(self.ledger.read_text())
        self.assertEqual("uncertain", interrupted["operations"]["featured"]["state"])
        self.assertEqual(1, len(self.transport._rows("media")))

        resumed = content_api.apply_manifest(self.client, self.manifest, self.ledger, execute=True)
        self.assertEqual(10, resumed["verified"])
        self.assertEqual(0, resumed["mismatched"])
        saved = json.loads(self.ledger.read_text())["operations"]
        product_id, post_id = saved["product"]["id"], saved["post"]["id"]

        for object_id, object_type, label in ((product_id, "product", "RX-7"), (post_id, "post", "RX-7")):
            result = siteseo.apply_seo(
                self.client, self.profile, object_id, object_type, self._seo_data(label),
                execute=True, refresh=False,
            )
            self.assertTrue(result["verified"])
            readback = siteseo.read_seo(self.client, object_id, object_type)
            self.assertEqual(5, len(readback["seo"]["target_keywords"]))
            self.assertEqual("draft", readback["content"]["status"])

        writes_before_replay = sum(req["method"] == "POST" for req in self.transport.requests)
        replay = content_api.apply_manifest(self.client, self.manifest, self.ledger, execute=True)
        writes_after_replay = sum(req["method"] == "POST" for req in self.transport.requests)
        self.assertEqual(10, replay["verified"])
        self.assertEqual(0, replay["mismatched"])
        self.assertEqual(writes_before_replay, writes_after_replay)
        self.assertEqual(2, len(self.transport._rows("media")))
        self.assertEqual(1, len(self.transport._rows("product")))
        self.assertEqual(2, len(self.transport._rows("variation", product_id)))
        self.assertEqual(1, len(self.transport._rows("post")))

        product = content_api.read_object(self.client, "product", product_id)
        post = content_api.read_object(self.client, "post", post_id)
        self.assertEqual("draft", product["status"])
        self.assertEqual("draft", post["status"])
        self.assertIn("https://fake.test/uploads/featured.webp", post["content"])
        self.assertEqual("https://fake.test/uploads/datasheet.pdf", product["downloads"][0]["file"])

    def test_real_client_uses_rest_basic_auth_and_metabox_session_get(self):
        self.transport.records[("post", None, 77)] = {
            "id": 77, "slug": "draft-post", "status": "draft", "featured_media": 0,
        }
        self.transport.seo[77] = {"siteseo_titles_title": "Draft post SEO title"}
        result = siteseo.read_seo(self.client, 77, "post")
        self.assertEqual("Draft post SEO title", result["seo"]["seo_title"])
        rest = [req for req in self.transport.requests if req["path"] == "/wp-json/wp/v2/posts/77"]
        metabox = [req for req in self.transport.requests if req["path"] == "/wp-admin/admin.php"]
        self.assertEqual(2, len(rest))
        self.assertTrue(all(req["authorization"].startswith("Basic ") and req["cookie"] is None for req in rest))
        self.assertEqual(1, len(metabox))
        self.assertIsNone(metabox[0]["authorization"])
        self.assertEqual("wordpress=fake", metabox[0]["cookie"])

    def _cookie_rest_client(self, session=None):
        session_path = self.root / "cookie-rest-session.json"
        session_path.write_text(json.dumps(session or {
            "base_url": "https://fake.test", "cookie": "wordpress=cookie-rest",
        }))
        profile = {
            "base_url": "https://fake.test",
            "rest_auth": "cookie",
            "session_file": str(session_path),
            "_profile_dir": str(self.root),
        }
        client = content_api.Client(profile)
        client._opener = self.transport
        return client

    def test_api_only_ignores_session_file_for_rest_reads_and_writes(self):
        profile = dict(self.profile, api_only=True,
                       session_file=str(self.root / "unavailable-session.json"))
        client = content_api.Client(profile)
        client._opener = self.transport
        self.transport.records[("post", None, 77)] = {
            "id": 77, "slug": "draft-post", "status": "draft",
        }
        client.request("/wp-json/wp/v2/posts/77")
        client.request("/wp-json/wp/v2/posts/77", method="POST", data={"title": "Updated"})
        self.assertEqual(2, len(self.transport.requests))
        self.assertTrue(all(r["authorization"].startswith("Basic ")
                            and r["cookie"] is None and r["wp_nonce"] is None
                            for r in self.transport.requests))
        self.assertEqual("", client.cookie)
        self.assertIn(Path(profile["session_file"]).resolve(), client.protected_files)

    def test_api_only_rejects_cookie_paths_before_network(self):
        client = content_api.Client(dict(self.profile, api_only=True))
        client._opener = self.transport
        with self.assertRaisesRegex(content_api.ContentAPIError, "API-only"):
            client.request("/wp-admin/admin.php?page=siteseo-metabox-wizard&post=77",
                           raw=True, session=True)
        self.assertEqual([], self.transport.requests)
        with self.assertRaisesRegex(content_api.ContentAPIError, "API-only"):
            content_api.Client(dict(self.profile, api_only=True, rest_auth="cookie"))

    def test_api_only_flag_must_be_boolean(self):
        for value in ("false", "true", 1, None):
            with self.subTest(value=value), self.assertRaises(content_api.ContentAPIError):
                content_api.Client(dict(self.profile, api_only=value))

    def test_cookie_rest_fetches_nonce_once_and_sends_no_basic_auth(self):
        self.transport.records[("post", None, 77)] = {
            "id": 77, "slug": "draft-post", "status": "draft",
        }
        client = self._cookie_rest_client()
        first = client.request("/wp-json/wp/v2/posts/77")
        second = client.request("/wp-json/wp/v2/posts/77")
        self.assertEqual(77, first["id"])
        self.assertEqual(77, second["id"])
        nonce_requests = [req for req in self.transport.requests
                          if req["path"] == "/wp-admin/admin-ajax.php"]
        rest_requests = [req for req in self.transport.requests
                         if req["path"] == "/wp-json/wp/v2/posts/77"]
        self.assertEqual(1, len(nonce_requests))
        self.assertEqual("wordpress=cookie-rest", nonce_requests[0]["cookie"])
        self.assertIsNone(nonce_requests[0]["authorization"])
        self.assertEqual(2, len(rest_requests))
        self.assertTrue(all(req["cookie"] == "wordpress=cookie-rest"
                            for req in rest_requests))
        self.assertTrue(all(req["wp_nonce"] == "abc123def4"
                            for req in rest_requests))
        self.assertTrue(all(req["authorization"] is None for req in rest_requests))

    def test_cookie_rest_requires_same_origin_session_binding(self):
        for session in (
            {"cookie": "wordpress=fake"},
            {"base_url": "https://other.test", "cookie": "wordpress=fake"},
        ):
            with self.subTest(session=session), self.assertRaises(content_api.ContentAPIError):
                self._cookie_rest_client(session)
        with self.assertRaises(content_api.ContentAPIError):
            content_api.Client({
                "base_url": "https://fake.test", "rest_auth": "cookie",
                "_profile_dir": str(self.root),
            })

    def test_cookie_rest_rejects_failed_or_invalid_nonce_response(self):
        for payload in (b"0", b"not a nonce!", b'{"success":true}'):
            with self.subTest(payload=payload):
                self.transport.requests.clear()
                self.transport.rest_nonce_payload = payload
                client = self._cookie_rest_client()
                with self.assertRaises(content_api.ContentAPIError):
                    client.request("/wp-json/wp/v2/posts/77")
                self.assertFalse(any(req["path"] == "/wp-json/wp/v2/posts/77"
                                     for req in self.transport.requests))
        self.transport.requests.clear()
        self.transport.rest_nonce_error_code = 401
        client = self._cookie_rest_client()
        with self.assertRaises(content_api.ContentAPIError):
            client.request("/wp-json/wp/v2/posts/77")
        self.assertFalse(any(req["path"] == "/wp-json/wp/v2/posts/77"
                             for req in self.transport.requests))

    def test_cookie_rest_write_is_not_replayed_after_disconnect(self):
        client = self._cookie_rest_client()
        self.transport.accept_then_disconnect_once = True
        with self.assertRaises(content_api.UncertainWriteError):
            client.request(
                "/wp-json/wp/v2/posts", data={"slug": "one-write", "status": "draft"},
            )
        writes = [req for req in self.transport.requests
                  if req["method"] == "POST" and req["path"] == "/wp-json/wp/v2/posts"]
        self.assertEqual(1, len(writes))
        self.assertEqual("abc123def4", writes[0]["wp_nonce"])
        self.assertIsNone(writes[0]["authorization"])

    def test_callers_cannot_supply_rest_authentication_headers(self):
        client = self._cookie_rest_client()
        for header in ("Authorization", "Cookie", "Host", "X-WP-Nonce"):
            with self.subTest(header=header), self.assertRaises(content_api.ContentAPIError):
                client.request("/wp-json/wp/v2/posts/77", headers={header: "forbidden"})

    def test_rest_nonce_ajax_allows_only_exact_raw_get_query(self):
        client = self._cookie_rest_client()
        invalid_calls = (
            ("/wp-admin/admin-ajax.php?action=rest-nonce&extra=1", "GET", None, True),
            ("/wp-admin/admin-ajax.php?action=other", "GET", None, True),
            ("/wp-admin/admin-ajax.php?action=rest-nonce", "POST", b"", True),
            ("/wp-admin/admin-ajax.php?action=rest-nonce", "GET", None, False),
        )
        for path, method, data, raw in invalid_calls:
            with self.subTest(path=path, method=method, raw=raw), self.assertRaises(
                    content_api.ContentAPIError):
                client.request(
                    path, data=data, method=method, raw=raw, session=True,
                )

    def test_content_client_rejects_noncontent_routes(self):
        for path in (
            "/wp-json/wp/v2/pages", "/wp-json/wp/v2/users", "/wp-json/wp/v2/settings",
            "/wp-json/wc/v3/orders", "/wp-admin/themes.php",
        ):
            with self.subTest(path=path), self.assertRaises(content_api.ContentAPIError):
                self.client.request(path)

    def test_content_client_allows_only_narrow_siteseo_ability_routes(self):
        allowed = (
            "/wp-json/wp-abilities/v1/abilities",
            "/wp-json/wp-abilities/v1/abilities/siteseo-posts/seo-data-get",
            "/wp-json/wp-abilities/v1/abilities/siteseo-posts/seo-data-get/run",
            "/wp-json/wp-abilities/v1/abilities/siteseo-posts/seo-data-update",
            "/wp-json/wp-abilities/v1/abilities/siteseo-posts/seo-data-update/run",
            "/wp-json/wp/v2/product/8001",
            "/wp-json/wp/v2/book-author",
            "/wp-json/wp/v2/book-author/23",
        )
        for path in allowed:
            with self.subTest(path=path):
                self.assertEqual("https://fake.test" + path, self.client._url(path))
        forbidden = (
            "/wp-json/wp-abilities/v1/categories",
            "/wp-json/wp-abilities/v1/abilities/siteseo-settings/get",
            "/wp-json/wp-abilities/v1/abilities/siteseo-audit/site-get/run",
            "/wp-json/wp-abilities/v1/abilities/siteseo-posts/list-score/run",
            "/wp-json/wp/v2/product",
            "/wp-json/wp/v2/product/8001/revisions",
            "/wp-json/wp/v2/book-authors",
        )
        for path in forbidden:
            with self.subTest(path=path), self.assertRaises(content_api.ContentAPIError):
                self.client._url(path)

    def test_discover_reports_siteseo_abilities_adapter_available(self):
        class DiscoveryClient:
            def request(self, path):
                if path != "/wp-json/":
                    raise AssertionError(f"unexpected discovery path: {path}")
                return {
                    "name": "Fake WordPress",
                    "namespaces": ["wp/v2", "wp-abilities/v1"],
                    "routes": {"/wp/v2/posts": {}, "/wp-abilities/v1/abilities": {}},
                }

        result = content_api._discover(
            DiscoveryClient(), {"adapters": ["siteseo_abilities"]}
        )
        self.assertEqual(
            [{"name": "siteseo_abilities", "available": True, "loaded": False}],
            result["adapters"],
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)

"""Offline regression tests for scope, action filtering, and sampling."""
from contextlib import redirect_stdout
import io
from email.message import Message
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import crawl

ORIGIN = "https://example.test"
OFFSITE = "https://other.test"
HEADERS = {"Content-Type": "text/html"}
ROBOTS = f"User-agent: *\nDisallow: /private/\nDisallow: /paused*\nSitemap: {ORIGIN}/sitemap.xml"
INDEX = f"""<sitemapindex>
<sitemap><loc>{ORIGIN}/products.xml</loc></sitemap>
<sitemap><loc>{OFFSITE}/sitemap.xml</loc></sitemap>
<sitemap><loc>{ORIGIN}/checkout/</loc></sitemap>
<sitemap><loc>{ORIGIN}/files/private.epub</loc></sitemap>
</sitemapindex>"""
URLS = f"""<urlset>
<url><loc>{ORIGIN}/books/</loc></url>
<url><loc>{ORIGIN}/unselected/</loc></url>
<url><loc>{ORIGIN}/?add-to-cart=1</loc></url>
<url><loc>{ORIGIN}/download/file/</loc></url>
</urlset>"""
PAGE = b"""<title>Example</title><h1>Example</h1>
<a href="/unselected/">Unselected</a>
<a href="/?add-to-cart=1">Cart</a>
<a href="/cart/">Cart</a>
<a href="/risky/">Redirect</a>"""


class CrawlTest(unittest.TestCase):
    def run_crawl(self, responses, options=None, url_list=None, start=ORIGIN):
        with TemporaryDirectory() as directory:
            calls = []

            def fake_fetch(url, **kwargs):
                calls.append(url)
                if url not in responses:
                    self.fail(f"Unexpected request {url}")
                status, headers, body = responses[url]
                return status, headers, body, 20, None

            args = ["crawl.py", start, "--out", directory, *(options or [])]
            if url_list is not None:
                url_list_path = Path(directory) / "urls.txt"
                url_list_path.write_text(url_list, encoding="utf-8")
                args += ["--url-list", str(url_list_path)]
            with patch.object(sys, "argv", args), patch.object(crawl, "fetch", fake_fetch):
                with redirect_stdout(io.StringIO()), patch.object(crawl.time, "sleep"):
                    crawl.main()
            path = Path(directory)
            summary = json.loads((path / "summary.json").read_text())
            pages = [json.loads(line) for line in (path / "pages.jsonl").read_text().splitlines()]
            return calls, summary, {row["url"]: row for row in pages}

    def test_invalid_sample_makes_no_requests(self):
        with patch.object(crawl, "fetch") as fetch, patch.object(sys, "stderr", io.StringIO()):
            with TemporaryDirectory() as directory:
                source = Path(directory) / "urls.txt"
                source.write_text(OFFSITE + "/foo\n/checkout/\nnot-a-root-path")
                with patch.object(sys, "argv", ["crawl.py", ORIGIN, "--out", directory, "--url-list", str(source)]):
                    with self.assertRaises(SystemExit):
                        crawl.main()
            fetch.assert_not_called()

    def test_no_overwrite_or_requests_on_rerun(self):
        with TemporaryDirectory() as directory:
            target = Path(directory) / "pages.jsonl"
            target.write_text("baseline")
            with patch.object(crawl, "fetch") as fetch, patch.object(sys, "stderr", io.StringIO()):
                with patch.object(sys, "argv", ["crawl.py", ORIGIN, "--out", directory]):
                    with self.assertRaises(SystemExit):
                        crawl.main()
                fetch.assert_not_called()
            self.assertEqual(target.read_text(), "baseline")

    def test_orphan_cluster_is_unreachable_even_with_inlinks(self):
        _, summary, _ = self.run_crawl({
            ORIGIN + "/robots.txt": (200, {}, ROBOTS.encode()),
            ORIGIN + "/sitemap.xml": (200, {}, self.sitemap("/x/", "/y/")),
            ORIGIN + "/": (200, HEADERS, b"<title>home</title>"),
            ORIGIN + "/x/": (200, HEADERS, b'<a href="/y/">Y</a>'),
            ORIGIN + "/y/": (200, HEADERS, b'<a href="/x/">X</a>'),
        })
        self.assertEqual(summary["problems"]["unreachable_in_sitemap"], [ORIGIN + "/x/", ORIGIN + "/y/"])
        self.assertEqual(summary["problems"]["orphans_in_sitemap"], [])

    def test_sampling_uses_only_allowlisted_pages_and_same_origin_sitemaps(self):
        responses = {
            ORIGIN + "/robots.txt": (200, {}, ROBOTS.encode()),
            ORIGIN + "/sitemap.xml": (200, {}, INDEX.encode()),
            ORIGIN + "/products.xml": (200, {}, URLS.encode()),
            ORIGIN + "/books/": (200, HEADERS, PAGE),
            ORIGIN + "/risky/": (302, {"Location": OFFSITE + "/foreign/"}, b""),
            ORIGIN + "/internal-redirect/": (302, {"Location": "/checkout/"}, b""),
            ORIGIN + "/good-redirect/": (301, {"Location": "/books/"}, b""),
            ORIGIN + "/query-redirect/": (302, {"Location": "/books/?%2561ction=logout"}, b""),
        }
        calls, summary, pages = self.run_crawl(
            responses,
            url_list=f"""
# Public samples
/books/?utm_source=ref
/risky/
/internal-redirect/
/good-redirect/
/query-redirect/
/private/a/
/paused-page/
{OFFSITE}/anything/
{ORIGIN}/?%61dd-to-cart=1
{ORIGIN}/?utm_source=ref&%2561ction=logout
{ORIGIN}/%2563heckout/
/wp-json/foo/
/foo.epub
""",
        )
        self.assertEqual(calls, [
            ORIGIN + "/robots.txt",
            ORIGIN + "/sitemap.xml",
            ORIGIN + "/products.xml",
            ORIGIN + "/books/",
            ORIGIN + "/risky/",
            ORIGIN + "/internal-redirect/",
            ORIGIN + "/good-redirect/",
            ORIGIN + "/books/",
            ORIGIN + "/query-redirect/",
        ])
        self.assertEqual(summary["mode"], "sample")
        self.assertEqual(summary["problems"]["orphans_in_sitemap"], [])
        self.assertEqual(summary["problems"]["deep_pages"], [])
        self.assertEqual(summary["problems"]["non_200_in_sitemap"], [])
        self.assertTrue(pages[ORIGIN + "/books/"]["in_sitemap"])
        self.assertEqual(pages[ORIGIN + "/risky/"]["status"], 302)
        self.assertEqual(pages[ORIGIN + "/risky/"]["error"], "redirect_out_of_scope")
        self.assertEqual(pages[ORIGIN + "/internal-redirect/"]["error"], "redirect_out_of_scope")
        self.assertEqual(pages[ORIGIN + "/good-redirect/"]["final_url"], ORIGIN + "/books/")
        self.assertEqual(pages[ORIGIN + "/query-redirect/"]["error"], "redirect_out_of_scope")
        self.assertEqual(pages[ORIGIN + "/private/a/"]["skipped"], "robots")
        self.assertEqual(pages[ORIGIN + "/paused-page/"]["skipped"], "robots")

    def test_sitemap_redirect_does_not_count_as_an_indexable_page(self):
        markup = b"<title>Same content</title><h1>Title</h1>"
        _, summary, pages = self.run_crawl({
            ORIGIN + "/robots.txt": (200, {}, ROBOTS.encode()),
            ORIGIN + "/sitemap.xml": (200, {}, self.sitemap("/old/", "/live/")),
            ORIGIN + "/": (200, HEADERS, b'<a href="/old/">Old</a>'),
            ORIGIN + "/old/": (301, {"Location": "/live/"}, b""),
            ORIGIN + "/live/": (200, HEADERS, markup),
        })
        alias = pages[ORIGIN + "/old/"]
        self.assertEqual((alias["initial_status"], alias["status"]), (301, 200))
        self.assertTrue(alias["html_checked"])
        self.assertEqual(
            [(hop["url"], hop["status"]) for hop in alias["redirect_chain"]],
            [(ORIGIN + "/old/", 301), (ORIGIN + "/live/", 200)],
        )
        self.assertEqual(summary["html_200"], 2)
        self.assertEqual(summary["indexable"], 2)
        self.assertEqual(summary["problems"]["duplicate_titles"], [])
        self.assertEqual(summary["problems"]["non_200_in_sitemap"], [])
        self.assertEqual(summary["problems"]["sitemap_redirects"], [{
            "url": ORIGIN + "/old/", "status": 301, "final_status": 200,
            "to": ORIGIN + "/live/", "error": None,
        }])
        self.assertEqual(pages[ORIGIN + "/live/"]["depth"], 1)

    def test_final_directives_are_not_a_sitemap_finding_for_redirect_source(self):
        target_url = ORIGIN + "/live/"
        markup = b'<meta name="robots" content="none"><link rel="canonical" href="/elsewhere/">'
        _, summary, pages = self.run_crawl({
            ORIGIN + "/robots.txt": (200, {}, ROBOTS.encode()),
            ORIGIN + "/sitemap.xml": (200, {}, self.sitemap("/old/", "/live/")),
            ORIGIN + "/old/": (301, {"Location": "/live/"}, b""),
            target_url: (200, HEADERS, markup),
        }, url_list="/old/\n/live/")
        self.assertTrue(pages[target_url]["noindex"])
        self.assertEqual(summary["problems"]["noindex_in_sitemap"], [target_url])
        self.assertEqual(summary["problems"]["canonicalised_in_sitemap"], [
            {"url": target_url, "canonical": ORIGIN + "/elsewhere/"},
        ])

    def test_robots_header_scope_and_repeated_fields(self):
        cases = [
            (["otherbot: noindex, nofollow"], b"", False),
            (["otherbot: noindex", "googlebot: NOINDEX"], b"", True),
            (["max-snippet: 0, none"], b"", True),
            (["otherbot: noindex, googlebot: max-image-preview:large"], b"", False),
            (["index, x-noindex"], b'<meta name="googlebot" content="none">', True),
            (["index, x-noindex"], b'<meta name="robots" content="x-noindex">', False),
        ]
        for values, markup, expected in cases:
            with self.subTest(values=values, markup=markup):
                headers = Message()
                headers["Content-Type"] = "text/html"
                for value in values:
                    headers["X-Robots-Tag"] = value
                _, _, pages = self.run_crawl({
                    ORIGIN + "/robots.txt": (200, {}, ROBOTS.encode()),
                    ORIGIN + "/sitemap.xml": (200, {}, b"<urlset/>"),
                    ORIGIN + "/book/": (200, headers, b"<title>A</title>" + markup),
                }, url_list="/book/")
                actual = pages[ORIGIN + "/book/"]
                self.assertEqual(actual["noindex"], expected)
                self.assertEqual(actual["x_robots_tag"], ", ".join(values))

    def test_first_relative_base_and_empty_canonical(self):
        markup = (b'<base href="../catalog/"><base href="/not-used/">'
                  b'<link rel="canonical" href=" "><link rel="canonical" href="book/">'
                  b'<a href="book/">Book</a>')
        calls, summary, pages = self.run_crawl({
            ORIGIN + "/robots.txt": (200, {}, ROBOTS.encode()),
            ORIGIN + "/sitemap.xml": (200, {}, b"<urlset/>"),
            ORIGIN + "/store/home/": (200, HEADERS, markup),
            ORIGIN + "/store/catalog/book/": (200, HEADERS, b"<title>Book</title>"),
        }, start=ORIGIN + "/store/home/")
        self.assertIn(ORIGIN + "/store/catalog/book/", calls)
        row = pages[ORIGIN + "/store/home/"]
        self.assertEqual(row["canonical"], ORIGIN + "/store/catalog/book/")
        self.assertEqual(row["canonical_count"], 2)
        self.assertEqual(row["canonical_invalid_count"], 1)

    def test_unavailable_html_reduces_discovery_coverage(self):
        for headers, body, reason in [
            ({"Content-Type": "application/json"}, b"", "non_html_200"),
            (HEADERS, b"  ", "empty_html_200"),
        ]:
            with self.subTest(reason=reason):
                _, summary, pages = self.run_crawl({
                    ORIGIN + "/robots.txt": (200, {}, ROBOTS.encode()),
                    ORIGIN + "/sitemap.xml": (200, {}, self.sitemap("/book/")),
                    ORIGIN + "/": (200, headers, body),
                    ORIGIN + "/book/": (200, HEADERS, b"<title>Example</title>"),
                })
                self.assertTrue(summary["partial"])
                self.assertEqual(summary["problems"]["orphans_in_sitemap"], [])
                self.assertEqual(pages[ORIGIN + "/"]["html_unavailable"], reason)
                self.assertFalse(pages[ORIGIN + "/"]["html_checked"])

    def test_depth_after_sitemap_seed_and_self_link_is_not_an_inlink(self):
        _, summary, pages = self.run_crawl({
            ORIGIN + "/robots.txt": (200, {}, ROBOTS.encode()),
            ORIGIN + "/sitemap.xml": (200, {}, self.sitemap("/a/", "/self/")),
            ORIGIN + "/": (200, HEADERS, b'<a href="/z/">Z</a>'),
            ORIGIN + "/a/": (200, HEADERS, b'<a href="/leaf/">Leaf</a>'),
            ORIGIN + "/z/": (200, HEADERS, b'<a href="/a/">A</a>'),
            ORIGIN + "/leaf/": (200, HEADERS, b"<title>Leaf</title>"),
            ORIGIN + "/self/": (200, HEADERS, b'<a href="/self/">This page</a>'),
        })
        self.assertFalse(summary["partial"])
        self.assertEqual(pages[ORIGIN + "/leaf/"]["depth"], 3)
        self.assertEqual(pages[ORIGIN + "/self/"]["inlinks"], 0)
        self.assertEqual(summary["problems"]["orphans_in_sitemap"], [ORIGIN + "/self/"])

    def test_short_pages_use_relative_template_signals(self):
        slugs = ["/book/" + letter for letter in "abcde"]
        responses = {
            ORIGIN + "/robots.txt": (200, {}, ROBOTS.encode()),
            ORIGIN + "/sitemap.xml": (200, {}, self.sitemap(*slugs)),
            ORIGIN + "/": (200, HEADERS, b"<title>Home</title>"),
        }
        for slug in slugs[:-1]:
            responses[ORIGIN + slug] = (200, HEADERS, "<p>这是一本电子书 内容介绍 作者和章节 试读与下载</p>".encode())
        responses[ORIGIN + slugs[-1]] = (200, HEADERS, b"<p></p>")
        _, summary, _ = self.run_crawl(responses)
        self.assertEqual([p["url"] for p in summary["problems"]["thin_vs_template"]], [
            ORIGIN + slugs[-1],
        ])

    @staticmethod
    def sitemap(*urls):
        return ("<urlset>" + "".join(f"<url><loc>{ORIGIN}{u}</loc></url>" for u in urls)
                + "</urlset>").encode()

    def test_stops_after_rate_limit(self):
        responses = {
            ORIGIN + "/robots.txt": (200, {}, ROBOTS.encode()),
            ORIGIN + "/sitemap.xml": (200, {}, b"<urlset/>"),
            ORIGIN + "/books/": (429, {"Retry-After": "120"}, b""),
        }
        calls, summary, pages = self.run_crawl(responses, url_list="/books/\n/elsewhere/")
        self.assertEqual(len(calls), 3)
        self.assertEqual(summary["stop_reason"], "HTTP 429")
        self.assertEqual(pages[ORIGIN + "/books/"]["status"], 429)
        self.assertEqual(pages[ORIGIN + "/elsewhere/"]["skipped"], "HTTP 429")
        self.assertEqual(summary["problems"]["broken_internal_links"], [])

    def test_stops_when_robots_unavailable(self):
        calls, summary, pages = self.run_crawl({
            ORIGIN + "/robots.txt": (503, {}, b""),
        }, url_list="/books/")
        self.assertEqual(calls, [ORIGIN + "/robots.txt"])
        self.assertEqual(summary["stop_reason"], "HTTP 503")
        self.assertEqual(pages[ORIGIN + "/books/"]["skipped"], "HTTP 503")

    def test_robots_attachment_and_html_fallback_stop_discovery(self):
        for headers, body in [
            ({"Content-Type": "text/html"}, b""),
            ({"Content-Type": "text/plain", "Content-Disposition": "attachment"}, b""),
            ({}, b"<!doctype html><title>Missing</title>"),
        ]:
            with self.subTest(headers=headers, body=body):
                calls, summary, _ = self.run_crawl({
                    ORIGIN + "/robots.txt": (200, headers, body),
                }, url_list="/book/")
                self.assertEqual(calls, [ORIGIN + "/robots.txt"])
                self.assertEqual(summary["stop_reason"], "robots_unavailable")

    def test_request_layer_rejects_unsafe_initial_url(self):
        client = crawl.CrawlRequests(ORIGIN, 1, 10, 20)
        with patch.object(crawl, "fetch") as fetch:
            for url in (OFFSITE, ORIGIN + "/checkout/", "file:///tmp/example"):
                with self.subTest(url=url):
                    chain, _, _ = client.follow(url)
                    self.assertEqual(chain[0]["error"], "url_out_of_scope")
            fetch.assert_not_called()
        self.assertEqual(client.count, 0)

    def test_unexpected_status_makes_discovery_partial(self):
        _, summary, pages = self.run_crawl({
            ORIGIN + "/robots.txt": (200, {}, ROBOTS.encode()),
            ORIGIN + "/sitemap.xml": (200, {}, self.sitemap("/error/")),
            ORIGIN + "/": (200, HEADERS, b"<title>Home</title>"),
            ORIGIN + "/error/": (500, {}, b""),
        })
        self.assertTrue(summary["partial"])
        self.assertEqual(pages[ORIGIN + "/error/"]["initial_status"], 500)
        self.assertEqual(summary["problems"]["non_200_in_sitemap"], [
            {"url": ORIGIN + "/error/", "status": 500},
        ])

    def test_html_challenge_is_not_a_page_or_indexing_failure(self):
        calls, summary, pages = self.run_crawl({
            ORIGIN + "/robots.txt": (200, {}, ROBOTS.encode()),
            ORIGIN + "/sitemap.xml": (200, {}, URLS.encode()),
            ORIGIN + "/books/": (200, {**HEADERS, "cf-mitigated": "challenge"}, PAGE),
        }, url_list="/books/\n/unselected/")
        self.assertEqual(len(calls), 3)
        self.assertEqual(summary["stop_reason"], "challenge")
        self.assertEqual(summary["html_200"], 0)
        self.assertEqual(summary["problems"]["non_200_in_sitemap"], [])
        self.assertEqual(pages[ORIGIN + "/unselected/"]["skipped"], "challenge")

    def test_challenge_title_even_without_special_header(self):
        calls, summary, pages = self.run_crawl({
            ORIGIN + "/robots.txt": (200, {}, ROBOTS.encode()),
            ORIGIN + "/sitemap.xml": (200, {}, URLS.encode()),
            ORIGIN + "/books/": (200, HEADERS, b"<title>Verify you are human</title>"),
            ORIGIN + "/unselected/": (200, HEADERS, PAGE),
        }, url_list="/books/\n/unselected/")
        self.assertEqual(summary["stop_reason"], "challenge")
        self.assertEqual(len(calls), 3)
        self.assertNotIn("title", pages[ORIGIN + "/books/"])

    def test_robots_uses_longest_matching_rules_and_wildcards(self):
        rules = crawl.Robots("""
User-agent: *
Disallow: /books/
Allow: /books/example$
Disallow: /downloads/%2A-end
Disallow: /*.epub$
Disallow: /?filter=red$
User-agent: Googlebot
Disallow: /
""")
        self.assertTrue(rules.can_fetch(crawl.USER_AGENT, ORIGIN + "/books/example"))
        self.assertFalse(rules.can_fetch(crawl.USER_AGENT, ORIGIN + "/books/example2"))
        self.assertFalse(rules.can_fetch(crawl.USER_AGENT, ORIGIN + "/book.epub"))
        self.assertTrue(rules.can_fetch(crawl.USER_AGENT, ORIGIN + "/book.epub/help"))
        self.assertFalse(rules.can_fetch("Googlebot", ORIGIN + "/books/example"))
        self.assertTrue(rules.can_fetch(crawl.USER_AGENT, ORIGIN + "/downloads/extra-end"))
        self.assertFalse(rules.can_fetch(crawl.USER_AGENT, ORIGIN + "/downloads/%2A-end"))
        self.assertFalse(rules.can_fetch(crawl.USER_AGENT, ORIGIN + "?filter=red"))
        self.assertTrue(rules.can_fetch(crawl.USER_AGENT, ORIGIN + "/?filter=blue"))

    def test_request_budget_includes_sitemaps_and_redirects(self):
        calls, summary, pages = self.run_crawl({
            ORIGIN + "/robots.txt": (200, {}, ROBOTS.encode()),
            ORIGIN + "/sitemap.xml": (200, {}, b"<urlset/>"),
            ORIGIN + "/books/": (301, {"Location": "/next/"}, b""),
        }, url_list="/books/\n/elsewhere/", options=["--max-requests", "3"])
        self.assertEqual(len(calls), 3)
        self.assertEqual(summary["stop_reason"], "request_budget")
        self.assertEqual(pages[ORIGIN + "/books/"]["status"], 301)
        self.assertEqual(pages[ORIGIN + "/elsewhere/"]["skipped"], "request_budget")

    def test_unsafe_start_urls_make_no_requests(self):
        for url in (ORIGIN + "/%2563heckout/", ORIGIN + "/?action=logout",
                    ORIGIN + "/%77p-admin/", ORIGIN + "/foo.epub", ORIGIN + "/logout.php",
                    ORIGIN + "/wp-cron.php",
                    "https://username:password@example.test/", "file:///tmp/data"):
            with self.subTest(url=url), patch.object(sys, "argv", [
                "crawl.py", url, "--out", "no-output",
            ]), patch.object(crawl, "fetch") as fetch, redirect_stdout(io.StringIO()):
                with self.assertRaises(SystemExit) as exc, patch.object(sys, "stderr", io.StringIO()):
                    crawl.main()
                self.assertEqual(exc.exception.code, 2)
                fetch.assert_not_called()

    def test_discovery_follows_public_links_without_global_claims_when_capped(self):
        calls, summary, pages = self.run_crawl({
            ORIGIN + "/robots.txt": (200, {}, ROBOTS.encode()),
            ORIGIN + "/sitemap.xml": (200, {}, URLS.encode()),
            ORIGIN + "/": (200, HEADERS, PAGE),
            ORIGIN + "/books/": (200, HEADERS, PAGE),
            ORIGIN + "/unselected/": (200, HEADERS, PAGE),
        }, options=["--max", "3"])
        self.assertEqual(len(calls), 5)
        self.assertTrue(summary["limit_reached"])
        self.assertEqual(summary["problems"]["orphans_in_sitemap"], [])
        self.assertIn(ORIGIN + "/unselected/", pages)


if __name__ == "__main__":
    unittest.main()

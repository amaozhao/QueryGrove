"""Offline regressions for multilingual URL joins and evidence-only page checks."""
import unittest

import build_workbook as workbook
import crawl


class ReportTests(unittest.TestCase):
    def test_same_chinese_slug(self):
        base = "https://example.test"
        origin = crawl.url_origin(base)
        urls = [base + "/blog/" + path + "/" for path in ("书", "%e4%b9%a6", "%E4%B9%A6")]
        self.assertEqual(len({crawl.public_url(u, origin) for u in urls}), 1)
        self.assertEqual(len({workbook.norm_url(u) for u in urls}), 1)
        self.assertNotEqual(workbook.norm_url(base+"/a%2Fb"), workbook.norm_url(base+"/a/b"))

    def test_missing_canonical_slow_or_short_are_signals(self):
        page = dict(status=200, content_type="text/html", url="https://example.test/book/a/",
                    ms=2000, words=5, inlinks=0, in_sitemap=True, title="笔记",description="试读",h1_count=1)
        checks = workbook.page_checks(page, True, "example.test")
        for key in ("Canonical to itself", "Enough text", "Fast HTML", "Linked from the site"):
            self.assertEqual(checks[key][0], "info", key)

    def test_blocked_pages_not_scored(self):
        for page in ({"skipped":"robots"}, {"status":429}, {"status":200, "error":"challenge"}):
            checks = workbook.page_checks(page, False, "example.test")
            self.assertFalse(any(state=="fail" for state,note in checks.values()))
        self.assertEqual(workbook.page_checks({"status":404},False,"example.test")["Returns 200"][0], "fail")

    def test_repeated_title(self):
        page = crawl.Page()
        page.feed("<head><title>A</title><title>B</title></head>")
        self.assertEqual((page.title,page.title_count),("A",2))


if __name__ == "__main__":
    unittest.main()

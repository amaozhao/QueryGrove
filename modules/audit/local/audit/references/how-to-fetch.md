# How to fetch the site without fooling yourself

## 1. Choose evidence for this task

For public site checks use the [local audit guide](../guide.md) and the same-origin collector below. For offline work inspect supplied exports, headers, source and screenshots only. A text extraction may remove head tags or JSON-LD. Do not issue unbounded follow-up requests to fill gaps. For direct evidence use authorized captures with sensitive parameters and cookies removed. Header inspection includes X-Robots-Tag, HTTP Link, Content-Type, status and each redirect. Preserve the first response separately from the destination.

### Render pass

Render one or two pages per template in a headless browser at a phone size (412 × 915), wait for the network to settle, and read the same fields from the DOM. Compare with the raw fetch:

- words of main content (raw ÷ rendered),
- title, canonical and meta robots (did JavaScript change them?),
- number of internal links,
- JSON-LD blocks,
- H1 text.

If you can't render, say "rendering not checked" and use clues instead: an empty `<div id="root">`, `<div id="__next">` with no text, or a body that is mostly `<script>` tags means content is built in the browser.

## 2. Scope and sampling on this installation

Run from the private output directory, with A and PY as defined in the audit guide. One request at a time, default delay 0.5 s, prefer 1 s on live stores. The default limits are 300 pages and 450 requests, including robots.txt, sitemaps and redirects. Respect robots.txt. Stop on rate limiting or a challenge, record the gap and do not attempt to get around it. Use a separate approved origin for each host.

```sh
"$PY" -B "$A/scripts/crawl.py" https://example.com/ --out crawl/ --delay 1 --max-requests 32 --url-list urls.txt
"$PY" -B "$A/scripts/crawl.py" https://example.com/ --out crawl-full/ --delay 1
```

Use the first mode for testing, one public same-origin URL or absolute path per line. The second discovers pages for a site audit. Check `summary.json` for mode, partial coverage, requests, stop reason, sitemap gaps, skipped URLs and limits. Cross-check `pages.jsonl` before reporting. Do not infer orphans, reach, thin content or depth from a sample. Inspect the rendered mobile and desktop versions of key templates. Do not submit forms, follow action links or fetch paid files. Use original exports for bot-specific evidence.

## 3. Evidence boundaries

Use requested URLs for joins. Match scheme, port, hostname and path. Normalize UTF-8 escapes consistently and preserve encoded delimiters, case and [trailing slashes](https://developers.google.com/search/blog/2010/04/to-slash-or-not-to-slash). Record aliases separately when a redirect or canonical establishes the relationship. Missing rows are unknown. Never add both sides of one redirect together as separate gains.

## 4. Crawler access

Compare the applicable robots groups offline. Look for dated, first-party records of verified crawlers in permitted logs, webmaster exports or URL Inspection. A response to this script only proves what this client received. A borrowed user agent cannot establish how a verified crawler is served. Do not change identity, origin or tools to get around a refusal. Separate policy, actual access, indexation and observed citations.

## 5. Bot walls and broken fetches: never report them as page problems

Before you record any finding on a page, check the response is the real page:

- status 403, 429 or 503; a `cf-mitigated` header; a title like "Just a moment...", "Attention Required", "Access denied" or "Verify you are human";
- a body under about 2 KB on a page that should have content;
- a cookie wall or region gate that hides the page;
- the same tiny response on every URL.

If so, record **"blocked, couldn't check"** for that URL, stop on denial, challenge or rate limiting and mark the checks "Not checked". Do not retry under another identity.

## 6. Hosts to check only when explicitly in scope

- Every protocol and host variant: `http://`, `https://`, with and without `www`. Each should redirect in one hop to the one version that's canonical.
- Subdomains linked from the site: `blog.`, `docs.`, `help.`, `shop.`, `app.`. Each has its own robots.txt.
- Staging and preview copies: `staging.`, `dev.`, `test.`, `*.vercel.app`, `*.netlify.app`, `*.pages.dev`, `*.webflow.io`, `*.framer.website`, `*.myshopify.com`, `*.wixsite.com`. Find them in links, canonicals, sitemaps, `og:url` and the page source. A public, indexable copy is a finding.

## 7. Recognise the platform

The platform tells you which known problems to check first (see `platforms.md`).

| Platform | Signs in headers or HTML |
|---|---|
| Shopify | `cdn.shopify.com`, `x-shopid` or `x-shopify-stage` headers, `/collections/` and `/products/` paths |
| WordPress | `/wp-content/`, `/wp-json/`, `<meta name="generator" content="WordPress`, `?p=` links |
| WooCommerce | WordPress plus `woocommerce` classes, `/product/` and `/product-category/` |
| Wix | `static.wixstatic.com`, `x-wix-request-id`, `wix-` meta tags |
| Squarespace | `static1.squarespace.com`, `squarespace` in the generator or scripts |
| Webflow | `data-wf-site`, `data-wf-page`, `assets.website-files.com` or `cdn.prod.website-files.com` |
| Framer | `framerusercontent.com`, `data-framer-` attributes |
| Next.js | `/_next/static/`, `__NEXT_DATA__` or `self.__next_f`, `x-powered-by: Next.js` |
| Nuxt | `/_nuxt/`, `__NUXT__` |
| Gatsby | `___gatsby`, `/page-data/` |
| React or Vite app | an empty `<div id="root">` or `<div id="app">` and module scripts |
| Ghost | `ghost` in the generator, `/ghost/` |
| HubSpot CMS | `hs-scripts.com`, `hubspot` in scripts |
| Hosting and CDN | Vercel `x-vercel-id`; Netlify `x-nf-request-id`; Cloudflare `cf-ray`; Fastly `x-served-by`; CloudFront `x-amz-cf-id` |

## 8. Record the evidence as you go

Keep the URL, time, client identity, status, redirect path, relevant non-sensitive headers and a short excerpt for each finding. Remove credentials, tokens, personal data and signed URLs. Every finding in the report quotes this. A finding you can't back with a line of evidence goes to "Not verified", not into the score.

Count with a tool, not by eye: word counts, link counts, duplicate groups, percentages and scores come from a command, a script or a spreadsheet formula when one is available. Write the numbers into the report from that output.

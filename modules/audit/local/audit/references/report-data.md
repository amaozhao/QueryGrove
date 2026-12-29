# The audit report: what goes in, in what order

Use [the local workflow](full-report.md) for valid evidence, allowed scores, job associations and delivery. [Component fields](report-components.md) describe the slides. The upstream example illustrates individual components with abbreviated fictional data and cannot be used as a checked report.

## Story and scope

Write in the user's language. Lead with the main finding and its observed scope. Include the requested URLs, sample size, relevant templates, dates and missing evidence. Separate the live page, index record and field experience. State the business impact only where supported. Group by cause and give a useful next action. Keep titles and evidence legible on a phone. Use a screenshot only if available and accurately captioned. Do not impose an English word count on Chinese text.

Use only sections that have evidence. The hero is required for a bundle. The builder generates the URL explorer from the actual crawl. It rejects site scores on known partial crawls. Independently assess coverage, including rendering, before scoring a discovery crawl. Do not create a finding to fill an empty section.

## Slide order

| # | Section (type) | Content | Skip when |
|---|---|---|---|
| 1 | Verdict (`hero`) | Title = the main finding in one sentence, with the site name. When measured, show SEO health and AI readiness separately. Cap banner if a gate applied. Coverage lines: URLs crawled, URLs Google inspected (or "Indexing: not checked"), checks run, sources not connected | Required |
| 2 | Fix first (`actions`) | The top 3 (up to 5) fixes from the fix order, each linked to its finding slide (`#iss-<id>`) | Nothing to fix |
| 3 | What we read (`stats`) | 3 or 4 numbers: URLs crawled, URLs Google inspected, clicks in the period, checks run | Optional if not measured |
| 4 | Chapter 1 (`chapter`) then its findings | One `issues` section per chapter with `"summary": false`, one slide per finding, each with its visual. Put a `browser` slide of the real page before the finding it explains | Optional if not measured |
| 5 | Chapters 2 to 5 | Same pattern. Speed, markup and search-result findings usually form one chapter about how the site shows in results | Optional if not measured |
| 6 | AI chapter (`chapter`, `matrix`) | Title from what you found ("AI search can read the site; it can't tell who runs it"). The per-engine access matrix, then any AI-readiness findings | Optional if not measured |
| 7 | Couldn't check (`locked`) | Every check skipped for missing data, grouped by source (Search Console, GA4, Bing, real-user speed, crawler logs), each with what it would have shown. No offer panel | Every source was connected |
| 8 | Plan (`quadrant`) | Impact vs effort for every finding | Under 4 findings |
| 9 | Every page (`explorer`) | All crawled URLs, issues first | Optional if not measured |
| 10 | Every check (`checks`) | All checks, grouped by area | Optional if not measured |
| 11 | What's working (`checklist`) | 4 to 6 things to protect, each with its fact | Optional when the story already shows them |
| 12 | Since last time (`delta`) | Fixed, new, still open and regressed | First run |
| 13 | Fine print (`notes`) | Data used and dates, not scored on purpose, not checked | Optional if not measured |


`scorecard`, `funnel`, `gauges`, `serp`, `compare` and `roadmap` are still available; use them as the visual of a finding or when the site needs them, not as fixed slides.

Give every section a short `nav` label: it's the label on the slide and in the grid.

## Local report defaults

Set `"cta": false` and `"miniCta": false` on the root object. In each `locked` section set `"offer": false`, retain the missing checks and explain what data would answer them. Omit doc offers and external logos.

## Writing each part

- **Hero title**: the single most important thing, with the site name: "Google can reach example.com, but your feature pages are hidden from it". If nothing serious is wrong, say that: "example.com is in good shape; three small fixes would help".
- **Verdict**: put it in the hero title: what's wrong and what it affects. Slides show no subtitles unless `"ledes": true`. No score talk; the rings show the score.
- **Cap banner**: the gate in plain words, and the score after the fix ("Remove the header and it can rise to 70").
- **Actions**: the `title` is the fix as an instruction ("Remove the noindex header from feature pages"); `why` says what it costs; `fix` says exactly where.
- **Issue slides**: `title` states the problem ("Feature pages send a noindex header"); `summary` adds the scale; `evidence` quotes what you saw, never a paraphrase; `verify` is a check the reader can run (a curl command, a Search Console report, a re-crawl).
- **Platform tabs** (`fixes`): only for the platforms that fit this site (the detected one first, then the server or CDN). Don't add tabs for platforms the site doesn't use.
- **Severity words** are fixed: Critical, High, Medium, Low, Tip.
- **Owners**: Developer, Content, Marketing, You.
- **Not checked**: name each check family you couldn't run and what would let you ("Search Console's AI setting: needs access").

## Also save the findings

Next to the HTML, save the same JSON as `seo-audit-<domain>.json`. On the next run, read it first and fill the `delta` section: fixed (old failure retested and now passing with comparable coverage), new (not in the old file), still open, and regressed (severity went up). Match check ID, URL and template. Unchecked previous findings stay unverified.

## Chat summary

Link actual files and give the top evidence-backed actions, strengths worth preserving and limitations. Show scores only when coverage supports them. If file creation is unavailable, present findings in Markdown and describe the missing deliverable.

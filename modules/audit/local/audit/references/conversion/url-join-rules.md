# Joining Search Console and GA4 by URL

Search Console reports full canonical URLs (`https://www.example.com/pricing/`). GA4 reports the landing page path, often with a query string (`/pricing/?utm_source=newsletter`). Join on a normalised key.

## Normalise both sides

Apply in this order:

1. Lowercase the host. Match the actual GA4 host to the intended GSC property and keep different hosts, protocols and path case distinct until verified equivalent.
2. Drop fragments and known tracking parameters only. Preserve meaningful query strings, pagination and regional paths.
3. Normalize escaped UTF-8 hex case for Chinese URLs and compare like for like. Do not decode reserved delimiters such as `%2F` into a path separator.
4. Collapse trailing slash or index file variants only for verified redirects or the same canonical. Keep unmatched URLs separate.

The result is the join key. Sum GA4 rows that share a key (several query-string variants become one page).

## Things that break the join

| Symptom | Cause | Fix |
|---|---|---|
| GA4 page has sessions, no Search Console row | Search Console assigns clicks to the canonical URL; GA4 records the URL visited | Map the visited URL to its canonical (read the page's canonical tag) |
| Search Console page has clicks, no GA4 row | The page redirects, so GA4 records the target; or the page doesn't fire the GA4 tag | Map redirects; check the tag on that template |
| GA4 landing page is `(not set)` | Sessions that started without a page view (timeouts, server-side events, consent changes) | Report its sessions as unmatched |
| Two hosts (www and non-www, or a blog subdomain) | GA4 strips the host, so `/about` on two hosts merges | Add the host back for subdomains: key = host + path |
| Different languages share paths | `/fr/pricing` vs `/pricing` | Keep the language folder in the key |
| AMP or mobile URLs | `/amp/` or `m.` versions | Map only using a verified relationship |
| Very long URLs cut off | Some exports and tools truncate long URLs | Leave unmatched until a full URL or an unambiguous identifier is available |

## Report what didn't match

After joining, count:

- Search Console pages with no GA4 row, and their clicks.
- GA4 landing pages with no Search Console row, and their sessions.
- The share of organic sessions unmatched.

If more than about 10% of organic sessions are unmatched, show the top 10 unmatched URLs from each side and fix the mapping before building the lists.

## Pooling by template

When pages are too small to judge, group by the first folder (`/blog/`, `/services/`, `/integrations/`) or by a pattern from `seo-context.md`. Sum sessions and key events per group, then compute the group's rate. Report pooled rows with "(template)" after the name.

## Key events checklist

Before trusting a conversion rate, confirm:

- [ ] Which events are marked as key in GA4 (Admin, Data display, Key events), and since when.
- [ ] Each counts something the business values. Remove scroll, file_download and view_item unless the user says they matter.
- [ ] No event fires twice per action (a thank-you page view and a form event both marked as key double-counts leads).
- [ ] Cross-domain tracking is set up if signup, booking or checkout happens on another domain.
- [ ] The value per conversion comes from the user, with the date it was given.

# On-Page SEO Audit - Bulk SEO Checker

On-page SEO audit and SEO checker in bulk: give it a list of URLs (or let it crawl a few pages of the same site) and every page comes back with a 0-100 score, an indexability verdict and a list of issues, each with a severity and a plain-English fix hint. It uses fast HTTP checks with no browser and no API key, so it costs **$2.00 per 1,000 pages audited**, with no start fee, and pages that fail are free.

## What it does

For each page it downloads the HTML once and checks:

- **Title**: missing, too long (over 60 characters) or too short (under 30).
- **Meta description**: missing, too long (over 160) or too short (under 70).
- **Headings**: missing or multiple `<h1>`, plus counts of `h1` to `h6`.
- **Canonical**: missing, more than one, or pointing to another URL.
- **Indexability**: `noindex` in meta robots or the `X-Robots-Tag` header, and whether the site's `robots.txt` lets Googlebot fetch the URL.
- **HTTPS and mixed content**: plain HTTP pages and HTTP resources on HTTPS pages.
- **Mobile and basics**: meta viewport, `lang` attribute, character encoding, favicon.
- **Social previews**: Open Graph title, description and image, Twitter card.
- **Structured data**: schema.org types found in JSON-LD (including `@graph`) and microdata.
- **Content and media**: visible word count (thin pages under 200 words), images without `alt`.
- **Links**: internal, external and `nofollow` link counts, `hreflang` alternates.
- **Speed hints**: redirect chains and slow HTML downloads (over 1.5 s).

## Use cases

- Check a list of landing pages before a launch or a migration.
- Find pages accidentally set to `noindex` or blocked by `robots.txt`.
- Audit titles and meta descriptions across a blog or documentation site.
- Feed SEO checks into a spreadsheet, a dashboard or a scheduled monitoring run.
- Compare the on-page basics of your pages with a competitor's pages, side by side.
- Re-run the same list after a fix and sort by `score` to confirm what changed.

## How to use it

1. Paste page URLs or bare domains into **startUrls**, one per line.
2. Optionally turn on **crawl** and set **maxPagesPerSite** to also audit internal pages of the same site.
3. Click **Start**. Each dataset row is one page with its `score`, indexability verdict and issues. Sort by `score`, export as JSON, CSV or Excel, or read it through the Apify API.

## Input

| Field | Default | Description |
| --- | --- | --- |
| `startUrls` | — | Page URLs or bare domains, one per line. |
| `maxResults` | 100 | Maximum pages audited in the run. |
| `crawl` | false | Also follow internal links found on each page (same domain, `www` included). |
| `maxPagesPerSite` | 25 | Page limit per starting website when crawling. |
| `respectRobotsTxt` | true | When crawling, skip links that `robots.txt` disallows. |
| `maxConcurrency` | 5 | Pages downloaded in parallel. |
| `requestTimeoutSecs` | 20 | Pages slower than this fail, free of charge. |

Example:

```json
{
  "startUrls": ["https://www.python.org", "pypi.org"],
  "crawl": true,
  "maxPagesPerSite": 10,
  "maxResults": 50
}
```

## Output

One dataset item per page. Shortened real result for https://pypi.org/organizations/ (15/12/2026):

```json
{
  "url": "https://pypi.org/organizations/",
  "finalUrl": "https://pypi.org/organizations/",
  "statusCode": 200,
  "score": 98,
  "indexable": true,
  "errorCount": 0,
  "warningCount": 0,
  "noticeCount": 2,
  "issueCodes": ["title_too_short", "structured_data_missing"],
  "issues": [{"code": "title_too_short", "severity": "notice",
              "message": "Title has 20 characters; 30-60 usually describes the page better."}],
  "title": "Organizations · PyPI",
  "titleLength": 20,
  "metaDescriptionLength": 96,
  "h1": ["PyPI Organizations"],
  "headingCounts": {"h1": 1, "h2": 7, "h3": 0, "h4": 0, "h5": 0, "h6": 0},
  "canonical": "https://pypi.org/organizations/",
  "canonicalIsSelf": true,
  "robotsTxtAllowsGooglebot": true,
  "language": "en",
  "twitterCard": "summary_large_image",
  "structuredDataTypes": [],
  "wordCount": 456,
  "images": {"total": 15, "missingAlt": 0, "emptyAlt": 14},
  "links": {"internal": 15, "external": 41, "nofollow": 0},
  "responseTimeMs": 237,
  "site": "pypi.org",
  "depth": 0
}
```

The score starts at 100 and loses 15 points per error, 5 per warning and 1 per notice, with a floor of 0. Errors are things that stop a page from ranking (no title, `noindex`, blocked by `robots.txt`); warnings hurt it; notices are improvements. Failed pages appear with `url`, `statusCode` and `error`. You can export everything as JSON, CSV or Excel.

## Pricing

Pay per event: **$0.002 per page audited** ($2.00 per 1,000). No start fee. Pages that time out, do not resolve, answer HTTP 4xx/5xx or are not HTML are listed with the error and **not charged**. Set a maximum charge per run in Apify and the run stops when it is reached.

Cost examples at this price: 100 pages cost $0.20; crawling 4 sites with `maxPagesPerSite` 25 costs at most $0.20; 1,000 pages cost $2.00. Pages that fail are not counted.

## Data source and legal

The Actor reads only the public HTML, response headers and `robots.txt` of the pages you give it, the same content a browser or search engine downloads. It does not log in, does not use proxies, does not bypass blocking and does not collect emails, phone numbers or other personal data. When crawling it respects `robots.txt` by default and identifies itself with the `OnPageSEOAudit` user agent. Make sure you are allowed to audit the sites you list.

## Limits

- No JavaScript rendering: pages built entirely in the browser show what the server sends.
- No Lighthouse, Core Web Vitals or broken-link status checks; `responseTimeMs` is the HTML download time only.
- Sites that block bots or require cookies may fail (free of charge).
- HTML is read up to 3 MB per page.

## FAQ

**Is this the same score Google uses?** No. The score is a transparent checklist so you can sort and compare pages; Google does not publish a score.

**Does it crawl the whole site?** Only when `crawl` is on, and only up to `maxPagesPerSite` per starting URL and `maxResults` in total.

**Why is a page marked not indexable?** Because of `noindex`, a `robots.txt` block, a canonical pointing elsewhere or a non-200 status. The `issues` list says which.

# Sitemap URL Extractor

Sitemap scraper and URL list extractor: get every URL a website publishes in its XML sitemaps, as clean rows you can export to CSV, Excel or JSON, or pull through the API. Give it a home page and it finds the sitemaps for you: it reads `robots.txt`, checks the standard sitemap locations, follows sitemap indexes and unpacks `.xml.gz` files. Turn on monitoring mode and schedule it to get only the pages that are new since the last run.

## What it does

- **Auto-discovers sitemaps** from `robots.txt` and the usual paths (`/sitemap.xml`, `/sitemap_index.xml`, `/wp-sitemap.xml`), or reads the sitemap URLs you provide.
- **Follows sitemap indexes** of any depth and decompresses gzip sitemaps.
- **Handles real-world sitemaps**: plain-text sitemaps (one URL per line), relative `<loc>` paths, byte-order marks, `lastmod` dates with time zones, and HTML "not found" pages served in place of a sitemap.
- **Returns metadata** for each URL: `lastmod`, `changefreq`, `priority`, hreflang alternates and the number of images listed.
- **Filters** with include and exclude regular expressions and by last-modified date.
- **Monitoring mode** (`onlyNew`) remembers what it returned before and gives you only new URLs on the next run. Schedule it daily to track new blog posts, products or competitor pages.
- **Bulk**: put many websites in one run. Each row says which site and which sitemap file it came from.
- **Safe and light**: plain HTTP requests, no browser, no proxies, no login, so runs are short and cheap.

## Use cases

- **SEO audits and migrations**: the full list of pages a site declares, with `lastmod`, for redirect maps and coverage checks.
- **Crawler and RAG seeds**: start a crawl or an AI knowledge base from a known URL list.
- **Competitor content tracking**: monitoring mode returns only URLs that are new since the last run.
- **Sitemap health**: check that sitemaps are complete and up to date.
- **AI agents**: give an agent a site's page inventory in one call.

## How to use it

1. Put a website address (for example `https://www.example.com`) or a sitemap URL in **startUrls**.
2. Optionally add filters such as `/blog/` or a `modifiedAfter` date, and set `maxResults`.
3. Click **Start** and export the dataset, or schedule the run with `onlyNew` turned on to receive only new pages.

## Input

| Field | What it does |
| --- | --- |
| `startUrls` | Website home pages or direct sitemap URLs. Required. |
| `maxResults` | Maximum URLs to return across all sites (default 1,000). You pay only for URLs returned. |
| `includePatterns` | Keep only URLs matching at least one regex, e.g. `/blog/`. |
| `excludePatterns` | Drop URLs matching any regex, e.g. `/tag/` or `\.pdf$`. |
| `modifiedAfter` | Keep only URLs with `lastmod` on or after this date (YYYY-MM-DD). |
| `onlyNew` | Monitoring mode: return only URLs not returned in earlier runs for the same websites. |
| `maxSitemaps` | Safety cap on sitemap files read per website (default 200). |

Example:

```json
{
  "startUrls": [{ "url": "https://www.example.com" }],
  "includePatterns": ["/blog/"],
  "modifiedAfter": "2026-01-01",
  "maxResults": 5000
}
```

## Output

One row per URL:

```json
{
  "site": "www.example.com",
  "sitemapUrl": "https://www.example.com/post-sitemap.xml",
  "url": "https://www.example.com/blog/launch",
  "lastmod": "2026-11-28T10:00:00+00:00",
  "changefreq": "weekly",
  "priority": 0.8,
  "alternates": [{ "hreflang": "de", "url": "https://www.example.com/de/blog/launch" }],
  "imageCount": 2
}
```

If a website has no sitemap, you get one row with `"error": "no_sitemap_found"` for that site, and it is not charged.

## Pricing

Pay per result: **$0.40 per 1,000 URLs** ($0.0004 per URL). No start fee, no charge for sites without a sitemap, and `maxResults` caps what a run can cost. You can also set a maximum cost per run in Apify Console; the Actor stops cleanly when it is reached.

| URLs returned | You pay |
| --- | --- |
| 100 | $0.04 |
| 1,000 | $0.40 |
| 10,000 | $4.00 |

In monitoring mode you pay only for the new URLs each run returns, so a daily check of a site that adds a few pages costs a fraction of a cent.

## Data source and legal

The Actor reads only XML sitemaps and `robots.txt`, files that website owners publish precisely so that automated tools can discover their pages. It does not open the pages themselves, log in, bypass access controls or collect personal data. You are responsible for how you use the URLs you collect and for respecting each website's terms.

## Limits

- Reads standard XML sitemaps (sitemaps.org protocol), including image and hreflang extensions. Plain-text and RSS sitemaps are not parsed yet.
- Each sitemap file is limited to 50 MB uncompressed, as in the sitemap protocol.
- If a site's server blocks automated requests or a sitemap is malformed, that file is skipped and logged; the rest of the run continues.
- Monitoring mode remembers URLs per set of start URLs; changing the list starts a fresh history.

## FAQ

**Does it crawl the website?** No. It only reads the sitemaps, so it is fast, cheap and light on the target site. If you need page content, pass the URLs to a crawler.

**How do I get only new pages every day?** Set `onlyNew` to true and create a schedule in Apify Console. Each run returns only URLs that were not in earlier runs.

**Why did I get fewer URLs than the site has?** Sitemaps list what the owner chose to publish. Also check `maxResults`, `maxSitemaps` and your filters.

**Can I use it from an AI agent?** Yes, through the Apify API or MCP server; the output is flat JSON designed for tools and agents.

**Found a bug or need a feature?** Open an issue on the Actor's Issues tab and it will be answered there.

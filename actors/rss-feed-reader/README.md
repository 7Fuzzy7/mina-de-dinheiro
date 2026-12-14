# RSS Feed Reader & Monitor

RSS feed reader and news monitor: turn any RSS or Atom feed into clean, structured rows (JSON, CSV, Excel). Paste feed URLs, or just website addresses and let the Actor find their feeds. Filter by keyword and date, and switch on monitoring mode to receive only items you have not seen before: a simple, schedulable news and content alert feed for people, spreadsheets and AI agents.

## What it does

- **Reads RSS 2.0, RSS 1.0 and Atom** feeds, including podcast feeds with audio enclosures.
- **Auto-discovers feeds** from a website page through `<link rel="alternate">` tags, then common paths such as `/feed`, `/rss.xml` and `/atom.xml`.
- **Cleans the content**: HTML stripped from titles and summaries, entities decoded, dates normalized to ISO 8601 UTC.
- **Filters** by keywords (title, summary or categories) and by publication date.
- **Monitoring mode** (`onlyNew`) remembers item IDs between runs and returns only new items. Schedule it hourly or daily for alerts.
- **Bulk**: many feeds in one run, each row tagged with its source and feed.
- **Light and cheap**: no browser, no proxies, no login.

## Use cases

- **News and competitor monitoring**: run on a schedule in monitoring mode and get only new items.
- **Content curation**: collect articles from many sources for a digest or newsletter.
- **AI and RAG pipelines**: send new articles to an LLM for summaries or to a vector database.
- **Podcast catalogs**: episode titles, dates and audio enclosure links.
- **Alerts**: push new items to Slack, Google Sheets or email through Apify integrations.

## How to use it

1. Add feed URLs or plain website addresses to **startUrls**.
2. Optionally add `keywords` and a `publishedAfter` date.
3. Click **Start**. For alerts, turn on `onlyNew` and create a schedule; each run then returns only items you have not received yet.

## Input

| Field | What it does |
| --- | --- |
| `startUrls` | Feed URLs or website pages to auto-discover feeds from. Required. |
| `maxResults` | Maximum items returned across all feeds (default 500). You pay only for items returned. |
| `keywords` | Keep only items mentioning at least one of these words. |
| `publishedAfter` | Keep only items published on or after this date (YYYY-MM-DD). |
| `onlyNew` | Monitoring mode: return only items not returned in earlier runs for the same feeds. |
| `maxItemsPerFeed` | Safety cap per feed (default 1,000). |

```json
{
  "startUrls": [{ "url": "https://www.theverge.com" }, { "url": "https://hnrss.org/frontpage" }],
  "keywords": ["AI", "robotics"],
  "onlyNew": true
}
```

## Output

```json
{
  "source": "https://hnrss.org/frontpage",
  "feedTitle": "Hacker News: Front Page",
  "feedUrl": "https://hnrss.org/frontpage",
  "siteUrl": "https://news.ycombinator.com/",
  "title": "Show HN: An example project",
  "url": "https://example.com/project",
  "id": "https://news.ycombinator.com/item?id=1",
  "published": "2026-12-09T14:02:00+00:00",
  "author": "someone",
  "summary": "Plain-text summary of the item",
  "categories": ["tech"],
  "enclosures": []
}
```

Sources without a feed produce one row with `"error": "no_feed_found"`, which is not charged.

## Pricing

Pay per result: **$1.00 per 1,000 items** ($0.001 per item). No start fee, no charge for error rows, and `maxResults` caps the cost of every run. You can also set a maximum cost per run in Apify Console.

| Items returned | You pay |
| --- | --- |
| 20 (one typical feed) | $0.02 |
| 100 | $0.10 |
| 1,000 | $1.00 |

With `onlyNew` on a schedule you pay only for new items, not for the whole feed every time.

## Data source and legal

Feeds are published by website owners specifically for syndication by feed readers and other software. The Actor reads only those feeds and the page head needed to find them. It does not log in, bypass access controls or collect personal data beyond what publishers put in their own feeds (such as an author byline). Respect each publisher's copyright and terms when you reuse the content.

## Limits

- Summaries are trimmed to 2,000 characters; full article text is not downloaded.
- Feeds larger than 20 MB are truncated.
- JSON Feed is detected but parsing depends on the publisher's format; RSS and Atom are fully supported.
- Monitoring history is kept per set of start URLs; changing the list starts a fresh history.

## FAQ

**Can it find the feed if I only know the website?** Usually yes, through the page's feed links or common feed paths. If not, you get a `no_feed_found` row and pay nothing.

**How do I get alerts?** Turn on `onlyNew`, create a schedule in Apify Console, and connect an integration (Slack, email, Google Sheets, webhook).

**Does it work with AI agents?** Yes. Call it through the Apify API or MCP server; the output is flat JSON.

**Need another field or format?** Open an issue on the Actor's Issues tab.

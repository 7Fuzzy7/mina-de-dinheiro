# Tech Stack Detector - Bulk Website Technology Lookup

Website technology lookup in bulk, a pay-per-use alternative to BuiltWith and Wappalyzer lookups: paste a list of domains and get the CMS, JavaScript framework, analytics and ad pixels, CDN, hosting, web server, payment provider and 150+ other technologies behind each site, with versions when the site exposes them and the evidence for every detection. One fast HTTP request per site, no browser, and you pay only for sites analyzed successfully.

## What it does

- **Detects 150+ technologies in 39 categories**: CMS (WordPress, Drupal, Ghost, Webflow, Wix, Squarespace), JavaScript frameworks (Next.js, Nuxt, React, Vue, Angular, Svelte, Astro), analytics (Google Analytics, Plausible, Matomo, Hotjar, Mixpanel, PostHog), ad pixels (Google Ads, Meta, LinkedIn, TikTok), CDN and hosting (Cloudflare, Fastly, CloudFront, Vercel, Netlify, AWS, Google Cloud), web servers (Nginx, Apache, LiteSpeed, IIS), backends (PHP, ASP.NET, Laravel, Django, Rails, Express), payments (Stripe, PayPal, Paddle), live chat, cookie consent, captcha, fonts, video, maps, search and error monitoring.
- **Versions** when the site exposes them (for example `WordPress 6.4.2`, `nginx 1.25.3`, `jQuery 3.6.0`).
- **Evidence you can check**: each technology comes with the header, cookie name, meta tag, script URL or HTML snippet that matched, and a confidence level (`high`, `medium` or `implied`, e.g. Next.js implies React).
- **Bulk**: paste a long list of domains; five sites are fetched in parallel by default (up to 20), with no headless browser, so runs stay light and cheap.
- **Category filter**: ask only for what you need, e.g. just `CMS` and `Hosting`.
- **Fair billing**: sites that time out, do not resolve, return HTTP 4xx/5xx or are not HTML pages are listed with the error and never charged.

## Use cases

- **B2B lead qualification**: segment companies by the CMS, e-commerce or analytics software they run.
- **Market sizing**: count how many sites in a list use a platform before building a plugin or integration.
- **Competitor and agency research**: see what stack a site is built on.
- **Migration planning**: find which sites still run an old framework, e.g. AngularJS.
- **Security and hygiene audits**: spot outdated libraries such as old jQuery versions, or a missing HSTS header.
- **AI agents**: a quick technical fingerprint of a site.

## How to use it

1. Paste websites or bare domains into **startUrls**, one per line (`example.com` works; `https://` is added for you).
2. Optionally pick **categories** to keep, and turn off **includeEvidence** for a smaller dataset.
3. Click **Start**. Each dataset row is one site, with `technologyNames` for a quick read and `technologies` for the full detail.

## Input

| Field | What it does |
| --- | --- |
| `startUrls` | Websites or domains to analyze. Required. Duplicates are removed. |
| `maxResults` | Maximum number of sites in the run (default 100). |
| `categories` | Keep only these categories, e.g. `["CMS", "Analytics"]`. Empty = everything. |
| `includeEvidence` | Add the matching evidence to each technology (default on). |
| `maxConcurrency` | Sites fetched in parallel, 1–20 (default 5). |
| `requestTimeoutSecs` | Time limit per site, 5–120 seconds (default 20). |

```json
{
  "startUrls": ["wordpress.org", "https://vercel.com"],
  "categories": [],
  "includeEvidence": true,
  "maxResults": 100
}
```

## Output

One row per site. Example (shortened):

```json
{
  "url": "https://example-blog.com",
  "finalUrl": "https://www.example-blog.com/",
  "domain": "www.example-blog.com",
  "statusCode": 200,
  "title": "Example Blog",
  "language": "en-US",
  "technologyCount": 9,
  "technologyNames": ["WordPress", "Elementor", "Yoast SEO", "PHP", "MySQL", "Nginx", "Cloudflare", "Google Analytics", "jQuery"],
  "technologiesByCategory": { "CMS": ["WordPress"], "Web server": ["Nginx"], "CDN": ["Cloudflare"] },
  "technologies": [
    {
      "name": "WordPress",
      "category": "CMS",
      "version": "6.4.2",
      "confidence": "high",
      "website": "https://wordpress.org",
      "evidence": ["meta generator=\"WordPress 6.4.2\"", "link https://www.example-blog.com/wp-content/themes/astra/style.css"]
    }
  ],
  "checkedAt": "2026-12-13T10:15:00+00:00"
}
```

Sites that fail have `url`, `statusCode` (when there was a response) and `error`, and are free. Export the dataset as JSON, CSV or Excel, or read it through the Apify API.

## Pricing

Pay per event: **$1.50 per 1,000 sites analyzed** ($0.0015 per site), with no start fee. Failed sites cost nothing. Platform usage is small because there is no browser and no proxy, and the Actor runs on 256 MB of memory by default.

| Sites | Price for results |
| --- | --- |
| 100 | $0.15 |
| 1,000 | $1.50 |
| 10,000 | $15.00 |

You can set a maximum charge per run in Apify; the Actor stops cleanly when it is reached.

## Data source and legal

The Actor makes one ordinary HTTP GET request to the public page you provide, the same request a web browser makes, and reads only what that page openly sends: response headers, cookie names (never cookie values), meta tags, script and stylesheet URLs, and the HTML. It does not log in, does not use proxies or any technique to get around blocking, does not crawl beyond the page you give, and does not collect emails, phone numbers or any other personal data. The technology signatures were written for this Actor and are not copied from third-party databases. You are responsible for using the results in line with the law and the terms of the sites you analyze.

## Limits

- Only the page you provide is analyzed (usually the home page). Technologies loaded only on inner pages, after login or by JavaScript after the page loads may not appear; add those inner URLs if they matter.
- Sites behind strict bot protection may answer HTTP 403 or 429; they are reported with the error and not charged. No retries through proxies are attempted.
- Versions appear only when the site exposes them; many sites hide version numbers on purpose.
- Detection is based on public fingerprints, so `medium` and `implied` results are best-effort; the evidence field lets you verify them.

## FAQ

**How is this different from BuiltWith or Wappalyzer?** It is a pay-per-use lookup with no subscription and transparent evidence for each match. It reads the live page at run time, so results reflect the site today rather than a historical index; it does not give historical data or spending estimates.

**Can I monitor sites over time?** Yes: schedule the Actor in Apify with your list of domains and compare datasets between runs, for example to catch a competitor moving from Webflow to Next.js.

**Is a redirect followed?** Yes, up to 10 redirects; `finalUrl` shows where the page ended up.

**Why was a site not charged?** Because it failed: timeout, DNS error, HTTP 4xx/5xx, or a non-HTML response such as a PDF. The `error` field explains it.

**Can you add a technology?** Open an issue on the Actor page with the technology name and an example site; each request is reviewed and added when the technology leaves a reliable public fingerprint.

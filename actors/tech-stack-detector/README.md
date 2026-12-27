# Tech Stack Detector - Bulk Website Technology Lookup

Website technology lookup in bulk, a pay-per-use alternative to BuiltWith and Wappalyzer lookups: paste a list of domains and get the CMS, JavaScript framework, analytics and ad pixels, CDN, hosting, web server, payment provider, email provider and 180+ other technologies behind each site, with versions when the site exposes them and the evidence for every detection. One fast HTTP request per site, no browser, and you pay only for sites analyzed successfully.

## What it does

- **Detects 180+ technologies in 42 categories**: CMS (WordPress, Drupal, Ghost, Webflow, Wix, Squarespace), JavaScript frameworks (Next.js, Nuxt, React, Vue, Angular, Svelte, Astro), analytics (Google Analytics, Plausible, Matomo, Hotjar, Mixpanel, PostHog), ad pixels (Google Ads, Meta, LinkedIn, TikTok), CDN and hosting (Cloudflare, Fastly, CloudFront, Vercel, Netlify, AWS, Google Cloud), web servers (Nginx, Apache, LiteSpeed, IIS), backends (PHP, ASP.NET, Laravel, Django, Rails, Express), payments (Stripe, PayPal, Paddle), live chat, cookie consent, captcha, fonts, video, maps, search and error monitoring.
- **Email provider from DNS**: reads the domain's public MX and SPF records to report who hosts its mailboxes (Google Workspace, Microsoft 365, Zoho Mail, Proton Mail, Fastmail, GoDaddy, IONOS, OVHcloud and more), email security gateways in front of them (Mimecast, Proofpoint, Barracuda, Cisco) and the services allowed to send its email (SendGrid, Amazon SES, Mailgun, Postmark, Mailchimp, HubSpot, Salesforce, Zendesk and more). Even when a Mimecast or Proofpoint gateway hides the mailbox provider, the SPF record usually reveals it. Same price, two DNS queries per site.
- **Versions** when the site exposes them (for example `WordPress 6.4.2`, `nginx 1.25.3`, `jQuery 3.6.0`).
- **Evidence you can check**: each technology comes with the header, cookie name, meta tag, script URL or HTML snippet that matched, and a confidence level (`high`, `medium` or `implied`, e.g. Next.js implies React).
- **Bulk**: paste a long list of domains; five sites are fetched in parallel by default (up to 20), with no headless browser, so runs stay light and cheap.
- **Category filter**: ask only for what you need, e.g. just `CMS` and `Hosting`.
- **Fair billing**: sites that time out, do not resolve, return HTTP 4xx/5xx or are not HTML pages are listed with the error and never charged.

## Use cases

- **B2B lead qualification**: segment companies by the CMS, e-commerce or analytics software they run, or by email platform (Google Workspace vs Microsoft 365).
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
| `checkEmailDns` | Look up the domain's MX and SPF records to detect the email provider and sending services (default on). |
| `maxConcurrency` | Sites fetched in parallel, 1–20 (default 5). |
| `requestTimeoutSecs` | Time limit per site, 5–120 seconds (default 20). |

```json
{
  "startUrls": ["wordpress.org", "https://vercel.com"],
  "categories": [],
  "includeEvidence": true,
  "checkEmailDns": true,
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
  "technologyCount": 11,
  "technologyNames": ["WordPress", "Elementor", "Yoast SEO", "PHP", "MySQL", "Nginx", "Cloudflare", "Google Analytics", "jQuery", "Google Workspace", "SendGrid"],
  "technologiesByCategory": {
    "CMS": ["WordPress"], "Page builder": ["Elementor"], "SEO": ["Yoast SEO"],
    "Programming language": ["PHP"], "Database": ["MySQL"], "Web server": ["Nginx"], "CDN": ["Cloudflare"],
    "Analytics": ["Google Analytics"], "JavaScript library": ["jQuery"],
    "Email hosting": ["Google Workspace"], "Email delivery": ["SendGrid"]
  },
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
  "emailProvider": "Google Workspace",
  "email": {
    "domain": "example-blog.com",
    "checked": true,
    "provider": "Google Workspace",
    "providerSource": "mx",
    "security": null,
    "mxRecords": ["aspmx.l.google.com", "alt1.aspmx.l.google.com"],
    "spfIncludes": ["_spf.google.com", "sendgrid.net"]
  },
  "checkedAt": "2026-12-13T10:15:00+00:00"
}
```

`emailProvider` is the mailbox provider found in the MX records or, when the MX points to a security gateway or an unknown server, in the SPF record (`providerSource` says which). It is `null` when neither matches a known provider, and `email.error` explains a DNS failure, which never fails the site. `www.` is removed before the lookup, so `www.example.com` is checked as `example.com`.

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

The Actor makes one ordinary HTTP GET request to the public page you provide, the same request a web browser makes, and reads only what that page openly sends: response headers, cookie names (never cookie values), meta tags, script and stylesheet URLs, and the HTML. With `checkEmailDns` on, it also reads two public DNS records of the domain (MX and TXT), the same records every mail server reads before delivering a message; only server names are returned, never mailbox addresses. It does not log in, does not use proxies or any technique to get around blocking, does not crawl beyond the page you give, and does not collect emails, phone numbers or any other personal data. The technology signatures were written for this Actor and are not copied from third-party databases. You are responsible for using the results in line with the law and the terms of the sites you analyze.

## Limits

- Only the page you provide is analyzed (usually the home page). Technologies loaded only on inner pages, after login or by JavaScript after the page loads may not appear; add those inner URLs if they matter.
- Sites behind strict bot protection may answer HTTP 403 or 429; they are reported with the error and not charged. No retries through proxies are attempted.
- The email provider is read from the domain of the page (without `www.`); subdomains with their own mail setup are checked as given. Self-hosted or unknown mail servers show `emailProvider: null` with the raw `mxRecords`, so you can still see them.
- Versions appear only when the site exposes them; many sites hide version numbers on purpose.
- Detection is based on public fingerprints, so `medium` and `implied` results are best-effort; the evidence field lets you verify them.

## FAQ

**How is this different from BuiltWith or Wappalyzer?** It is a pay-per-use lookup with no subscription and transparent evidence for each match. It reads the live page at run time, so results reflect the site today rather than a historical index; it does not give historical data or spending estimates.

**Can I monitor sites over time?** Yes: schedule the Actor in Apify with your list of domains and compare datasets between runs, for example to catch a competitor moving from Webflow to Next.js.

**Does the email lookup cost extra?** No. It is two DNS queries per site, included in the same $0.0015. Turn `checkEmailDns` off if you do not need it.

**Is a redirect followed?** Yes, up to 10 redirects; `finalUrl` shows where the page ended up.

**Why was a site not charged?** Because it failed: timeout, DNS error, HTTP 4xx/5xx, or a non-HTML response such as a PDF. The `error` field explains it.

**Can you add a technology?** Open an issue on the Actor page with the technology name and an example site; each request is reviewed and added when the technology leaves a reliable public fingerprint.

# Website Screenshot API - Bulk URLs to PNG, JPEG & PDF

Website Screenshot API for bulk captures: turn any list of URLs into full-page PNG or JPEG screenshots or printable PDFs, from desktop, laptop, tablet or mobile viewports or any custom width, of the whole page or of a single element, in light or dark mode. Hide cookie banners with a CSS selector, wait for slow pages, and get a public link to every file plus page metadata. You pay $0.0025 per successful screenshot plus $0.003 per run; pages that fail are free.

## What it does

- **Full-page or viewport** screenshots of any public URL, in **PNG, JPEG or PDF**.
- **Device presets**: desktop 1440×900, laptop 1280×800, tablet 820×1180 (2× pixels) and mobile 390×844 (3× pixels, touch), or any custom width from 320 to 3840 px (e.g. 1920 for Full HD).
- **Clean captures**: hide cookie banners, chat widgets or ads with CSS selectors; scroll through the page first so lazy-loaded images and sections appear in full-page captures; add an extra delay for animations; choose when a page counts as loaded.
- **Element and dark mode**: capture only one element (a pricing table, a chart, a hero section) with a CSS selector, and emulate dark mode to see a site's dark theme.
- **Bulk**: paste a long list of URLs; two pages are captured in parallel and each file is stored with a direct public link.
- **Metadata** per page: final URL after redirects, HTTP status, page title, file size and timestamp.
- **Fair billing**: pages that fail to load are recorded with the error and are never charged; turn on `skipHttpErrors` to also skip 404 and 5xx pages for free.

## Use cases

- **Visual monitoring and archiving**: capture pages on a schedule and keep a dated record.
- **Website audits and client reports**: full-page captures of every page in a list.
- **Design and competitor reviews**: compare landing pages side by side.
- **QA across devices**: desktop, laptop, tablet and mobile presets (one preset per run).
- **Component snapshots**: one element per page, e.g. the pricing table of every competitor, or a site's dark theme.
- **Directory thumbnails**: previews for link lists and catalogs.
- **AI agents**: a visual snapshot of a page for multimodal models.

## How to use it

1. Paste one or more page URLs into **urls**.
2. Pick a device and format (desktop PNG is the default), and add `hideSelectors` if the site shows a cookie banner.
3. Click **Start**. Each dataset row has a `screenshotUrl` you can open, download or pass to another tool.

## Input

| Field | What it does |
| --- | --- |
| `urls` | Pages to capture. Required. Each item can carry a `userData` object, copied unchanged to its result row. |
| `device` | `desktop` (default), `laptop`, `tablet` or `mobile`. |
| `viewportWidth` | Optional custom width in px (320–3840); keeps the preset's height and pixel density. |
| `format` | `png` (default), `jpeg` or `pdf`. |
| `fullPage` | Whole scrollable page (default) or only the visible viewport. |
| `scrollToBottom` | Scroll to the end before capturing (default off) so lazy-loaded content is rendered. |
| `waitUntil` | `load` (default), `domcontentloaded` or `networkidle`. |
| `waitForSelector` | Optional CSS selector to wait for (visible) before capturing, e.g. `#main`; if it never appears the page fails and is not charged. |
| `elementSelector` | Optional CSS selector, e.g. `#pricing`: captures only the first visible matching element (PNG or JPEG; ignored for PDF). If it never appears, the page fails and is not charged. |
| `colorScheme` | `no-preference` (default, the site's own choice), `light` or `dark`. |
| `skipHttpErrors` | Skip pages that answer HTTP 4xx or 5xx, free of charge (default off: error pages are captured like any page). |
| `delayMs` | Extra wait after loading, up to 30 seconds. |
| `hideSelectors` | CSS selectors to hide, e.g. `#onetrust-banner-sdk`. |
| `jpegQuality` | 1–100 when the format is JPEG. |
| `pageTimeoutSecs` | Per-page time limit (default 45). |
| `maxResults` | Maximum screenshots in the run (default 100). |

```json
{
  "urls": [
    { "url": "https://www.example.com", "userData": { "rowId": 42 } },
    { "url": "https://www.example.org/pricing" }
  ],
  "device": "mobile",
  "format": "jpeg",
  "hideSelectors": ["#cookie-banner"]
}
```

## Output

Each screenshot is saved in the run's key-value store, and one dataset row describes it:

```json
{
  "url": "https://www.example.com",
  "finalUrl": "https://www.example.com/",
  "httpStatus": 200,
  "title": "Example Domain",
  "device": "mobile",
  "viewportWidth": 390,
  "format": "jpeg",
  "fullPage": true,
  "elementSelector": null,
  "colorScheme": "no-preference",
  "bytes": 184233,
  "takenAt": "2026-12-10T17:31:08+00:00",
  "screenshotKey": "www-example-com-1b2df4ff0f.jpeg",
  "screenshotUrl": "https://api.apify.com/v2/key-value-stores/.../records/www-example-com-1b2df4ff0f.jpeg",
  "userData": { "rowId": 42 }
}
```

Pages that fail produce a row with `error` (`capture_failed`, or `http_error_skipped` when `skipHttpErrors` skipped a 4xx/5xx page) and `errorMessage` (and the URL's `userData`, if any) and are not charged. `userData` appears only for URLs that had it. When `elementSelector` is used, the row shows `fullPage: false` and the selector.

## Pricing

Pay per event: **$2.50 per 1,000 screenshots** ($0.0025 each) plus **$0.003 per run** to start the browser. The price is the same for PNG, JPEG and PDF and for every device. Failed pages are never charged. `maxResults` and the maximum cost per run you can set in Apify Console both cap what a run can spend.

| Screenshots in one run | You pay |
| --- | --- |
| 1 | $0.0055 |
| 10 | $0.028 |
| 100 | $0.253 |
| 1,000 | $2.503 |

Put many URLs in one run rather than one URL per run: the $0.003 start fee is paid once per run.

## Data source and legal

The Actor opens the public URLs you provide in a standard headless Chromium browser, exactly as a visitor would, and saves what it sees. It does not log in, solve CAPTCHAs, bypass paywalls or access controls, or extract personal data. You are responsible for having the right to capture and use the pages you submit and for respecting each website's terms and copyright.

## Limits

- Pages that require a login, sit behind a paywall or block automated browsers may fail or show a blocked page; such failures are not charged.
- Full-page captures are limited to 20,000 px in height; taller pages fall back to the viewport.
- PDF output uses A4 paper size with backgrounds.
- Screenshots stay in the run's storage for your Apify plan's data retention period; download them if you need them longer.

## FAQ

**Can I remove cookie banners?** Yes. Add their CSS selectors to `hideSelectors`. Common ones are `#onetrust-banner-sdk`, `#CybotCookiebotDialog` and `.cc-window`.

**Why is my screenshot blank or missing images?** If images further down the page are empty, turn on `scrollToBottom`: the page is scrolled to the end and back before capturing, so lazy-loaded content is rendered. For single-page apps and dashboards that render after load, set `waitForSelector` to an element that appears when the content is ready (e.g. `#main`); otherwise try `waitUntil: networkidle` or a `delayMs` of 2,000–5,000.

**Can I capture just one part of the page?** Yes. Set `elementSelector` to a CSS selector such as `#pricing` or `.chart`; the image is cropped to the first visible matching element (hidden matches are skipped).

**Can I capture dark mode?** Set `colorScheme` to `dark`. Sites that support `prefers-color-scheme` render their dark theme.

**Am I charged for 404 pages?** Only if you want them: by default error pages are captured (some show useful content), and with `skipHttpErrors` they are skipped and free.

**Can an AI agent use it?** Yes, through the Apify API or MCP server; each row includes a direct image link.

**How do I match screenshots to my spreadsheet or Clay rows?** Give each URL a `userData` object, such as `{"rowId": 42}`. It comes back unchanged in that URL's result row, also when the page fails.

**Need another screen width?** Set `viewportWidth`, e.g. 1920 for Full HD or 375 for a small phone layout.

**Need another device size or format?** Open an issue on the Actor's Issues tab.

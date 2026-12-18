# Bulk File & Image Downloader - URLs or Dataset to ZIP

Bulk file downloader and bulk image downloader for Apify: paste a list of file URLs, or point it at the dataset of another Actor (a product, real estate or news scraper), and every image, PDF, document, spreadsheet, audio, video or archive is saved to Apify storage with a public download link, its size, type and SHA-256 hash, plus an optional ZIP of everything. It costs **US$ 1.50 per 1,000 files** (the first 5 MB of each file included), with no start fee, and broken links, repeated URLs, web pages and filtered or oversized files are free.

## What it does

- **Any file type**: images (JPG, PNG, WebP, GIF, TIFF, SVG, AVIF), PDF, Word, Excel, CSV, PowerPoint, text and JSON, audio, video and archives. The type is detected from the `Content-Type` header and the extension.
- **From a URL list or a dataset**: download straight links, or read the output of another Actor run and pick the URL fields, including nested and list fields such as `images`, `images[*].url` or `media[*].src`.
- **Your file names**: name files after a dataset field such as `sku` or `id` (`SKU123_1.jpg`, `SKU123_2.jpg`), or keep the name from the URL or the server's `Content-Disposition`. Keys are always unique and valid, so nothing is overwritten.
- **Public links and hashes**: each file gets a row with a direct download link, size in bytes, content type, file type and SHA-256, plus the original URL and the dataset row it came from.
- **One ZIP, free**: turn on `createZip` to also get `files.zip` with every file and a `manifest.json`.
- **Only what you want**: keep only images, only PDFs or any mix of types; skip files over a size limit; skip repeated URLs.
- **Web pages are not files**: if a link answers with an HTML page (a login wall, an error page, a landing page), it is skipped for free instead of being saved and charged.
- **Reliable**: parallel downloads, retries on network errors and HTTP 408, 425, 429 and 5xx with backoff and `Retry-After`, follows redirects.
- **Safe by default**: links to private, loopback, link-local and cloud metadata addresses are refused, including after redirects.

### Use cases

- Download all product images found by a scraper, named by SKU, as one ZIP for a catalog or a marketplace upload.
- Archive PDFs (reports, invoices you are entitled to, public filings) from a list of links, with SHA-256 to prove what was saved and when.
- Build an image dataset for machine learning from the image URLs in a dataset, keeping the row index to join labels back.
- Back up the media of your own website or CDN from a URL list.
- Turn short-lived links (signed URLs from an export) into stable files in Apify storage before they expire.
- Feed downloaded files into the next Actor in a pipeline, such as an OCR or PDF text extractor, using the public links.

## Input

| Field | Default | Description |
| --- | --- | --- |
| `urls` | — | File URLs, one per line. Via API also `{"url": "...", "fileName": "..."}` objects. |
| `datasetId` | — | Dataset of another Actor run to read file URLs from. |
| `urlFields` | `url` | Paths of the URL fields in each dataset row, e.g. `image`, `images`, `images[*].url`. |
| `fileNameField` | — | Dataset field used as the file name, e.g. `sku`. |
| `maxDatasetItems` | 1000 | Rows read from the dataset. |
| `fileTypes` | all | Keep only: image, pdf, document, spreadsheet, presentation, text, audio, video, archive, other. |
| `maxFileSizeMb` | 50 | Larger files are skipped for free (up to 100). |
| `allowHtml` | false | Save web pages as `.html` instead of skipping them. |
| `dedupe` | true | Download each URL once per run. |
| `createZip` | false | Also create `files.zip` with a manifest. |
| `zipMaxMb` | 100 | Files beyond this ZIP size stay only as separate files. |
| `keyPrefix` | — | Prefix for storage keys. |
| `maxResults` | 1000 | Maximum URLs processed in the run. |
| `maxConcurrency` | 5 | Parallel downloads (1 to 20). |
| `requestTimeoutSecs` | 120 | Time limit per attempt. |
| `maxRetries` | 2 | Extra attempts on network errors, 408, 425, 429 and 5xx. |

Example with a URL list:

```json
{
  "urls": [
    "https://raw.githubusercontent.com/py-pdf/pypdf/main/resources/crazyones.pdf",
    "https://raw.githubusercontent.com/tesseract-ocr/test/main/testing/phototest.tif"
  ],
  "createZip": true
}
```

Example with the dataset of a product scraper, keeping only images and naming them by SKU:

```json
{
  "datasetId": "YOUR_DATASET_ID",
  "urlFields": ["images[*].url", "thumbnail"],
  "fileNameField": "sku",
  "fileTypes": ["image"],
  "createZip": true
}
```

## Output

One dataset row per URL. Downloaded files look like this (from a local test run of this Actor on 18 Dec 2026; on Apify the `fileUrl` is an `https://api.apify.com/v2/key-value-stores/...` link):

```json
{
  "index": 0,
  "url": "https://raw.githubusercontent.com/py-pdf/pypdf/main/resources/crazyones.pdf",
  "sourceItem": null,
  "status": "downloaded",
  "fileName": "crazyones.pdf",
  "key": "crazyones.pdf",
  "fileUrl": "https://api.apify.com/v2/key-value-stores/<store-id>/records/crazyones.pdf",
  "contentType": "application/pdf",
  "fileType": "pdf",
  "sizeBytes": 11448,
  "sha256": "9c59fa59b3e5…",
  "finalUrl": "https://raw.githubusercontent.com/py-pdf/pypdf/main/resources/crazyones.pdf",
  "httpStatus": 200,
  "attempts": 1,
  "error": null,
  "downloadedAt": "2026-12-18T11:20:05+00:00"
}
```

Rows that were not downloaded have `status` set to `duplicate`, `invalid`, `rejected` (HTTP error, web page, empty or oversized file), `filtered`, `blocked` or `failed` (network error or timeout), an `error` that says why, and are not charged. The files themselves are in the run's default key-value store, `files.zip` too when requested, and `RUN_SUMMARY` holds the totals. Results arrive as downloads finish; sort by `index` to get your input order.

## Pricing

Pay per event, with no start fee:

| Event | Price | When |
| --- | --- | --- |
| File downloaded | US$ 0.0015 | A file was downloaded and stored. Includes its first 5 MB. |
| Extra 5 MB | US$ 0.0015 | Each started 5 MB of a file beyond its first 5 MB. |

Examples: 1,000 product images under 5 MB cost **US$ 1.50**; a 12 MB PDF costs US$ 0.0045 (file + 2 extra blocks); 100 PDFs of 1 MB cost US$ 0.15. Duplicates, broken links, HTTP errors, web pages, filtered types, oversized files, blocked addresses and timeouts cost nothing, and the ZIP is free. Apify platform usage is included. You can set a maximum charge per run in Apify; the run stops cleanly when it is reached.

## Data source and legal

The Actor sends one plain HTTP GET per URL you provide, from Apify's servers, without logging in, without proxies or browsers, and without trying to get around blocks, paywalls or rate limits. It downloads only what you point it to. You are responsible for having the right to download and store those files and for following the terms of the sites that host them. Do not use it for content you are not allowed to copy. Files stay in your own Apify storage under your account's data retention.

## Limits

- Files up to 100 MB each (`maxFileSizeMb`, default 50). For very large files, use a dedicated tool.
- No crawling: the Actor downloads the URLs you give it; it does not look for images inside web pages.
- No login, cookies or custom headers, so files behind a login or a paywall cannot be downloaded.
- Sites that block data-center traffic may answer 403; those rows are free.
- Memory: up to `maxConcurrency` files are held in memory at once, and the ZIP is built on disk and uploaded at the end. Raise the run memory above 512 MB for big ZIPs or many large files in parallel.

## FAQ

**Am I charged for links that fail?** No. Only files that were downloaded and stored are charged. Every other row is free and says why it was skipped.

**What happens when a link opens a web page instead of a file?** It is skipped for free, because a page is usually a login wall or an error. Turn on `allowHtml` if you really want to save pages as `.html` files.

**How do I download the images found by another scraper?** Put its run's dataset ID in `datasetId` and the field that holds the image URLs in `urlFields`, for example `images` or `images[*].url`. Use `fileNameField` to name the files by SKU or ID.

**How do I get everything at once?** Turn on `createZip` and open `files.zip` from the key-value store of the run, or use the `fileUrl` of each row.

**Are the links public?** Each `fileUrl` points to the run's key-value store on Apify and works for anyone who has the link, according to your storage access settings. Keep it private if the files are.

**Can I use it from Make, n8n, Zapier or the API?** Yes. Start the Actor with the Apify connector or API, then read the dataset rows or download `files.zip`.

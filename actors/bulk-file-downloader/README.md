# Bulk Image & File Downloader - Dataset or URLs to ZIP

Bulk image downloader and bulk file downloader for Apify: paste a list of file URLs, link a CSV or Google Sheet, give it web pages to collect images from, or point it at the dataset of another Actor (a product, real estate or news scraper), and every image, PDF, document, spreadsheet, audio, video or archive is saved to Apify storage with a public download link, its size, type and SHA-256 hash, plus an optional ZIP of everything. It costs **$1.50 per 1,000 files** (the first 5 MB of each file included), with no start fee, and broken links, repeated URLs, web pages and filtered or oversized files are free.

## What it does

- **Any file type**: images (JPG, PNG, WebP, GIF, TIFF, SVG, AVIF), PDF, Word, Excel, CSV, PowerPoint, text and JSON, audio, video and archives. The type is detected from the `Content-Type` header and the extension.
- **From a URL list or a dataset**: download straight links, or read the output of another Actor run and pick the URL fields, including nested and list fields such as `images`, `images[*].url` or `media[*].src`.
- **From a CSV or Google Sheet**: link a public CSV, TSV or TXT file or a Google Sheet shared as "Anyone with the link can view" (edit, share and "Publish to web" links all work). Every cell with a URL is downloaded, or only the columns you name, and a column such as `SKU` can name the files. Reading the sheet is free.
- **All images of a web page**: give it page URLs and it downloads the images (largest `srcset` size, lazy-load attributes such as `data-src`, `og:image`), video and audio, and links to PDF, ZIP, DOCX, XLSX and other files on the page. Reading the page is free.
- **Your file names**: name files after a dataset field such as `sku` or `id` (`SKU123_1.jpg`, `SKU123_2.jpg`), or keep the name from the URL or the server's `Content-Disposition`. Keys are always unique and valid, so nothing is overwritten.
- **Public links and hashes**: each file gets a row with a direct download link, size in bytes, content type, file type and SHA-256, plus the original URL and the dataset row it came from.
- **One ZIP, free**: turn on `createZip` to also get `files.zip` with every file and a `manifest.json`.
- **Only what you want**: keep only images, only PDFs or any mix of types; skip files over a size limit; skip repeated URLs.
- **Web pages are not files**: if a link answers with an HTML page (a login wall, an error page, a landing page), it is skipped for free instead of being saved and charged.
- **Reliable**: parallel downloads, retries on network errors and HTTP 408, 425, 429 and 5xx with backoff and `Retry-After`, follows redirects.
- **Safe by default**: links to private, loopback, link-local and cloud metadata addresses are refused, including after redirects.

## Use cases

- Download all product images found by a scraper, named by SKU, as one ZIP for a catalog or a marketplace upload.
- Turn a Google Sheet or CSV export with image links (from a PIM, a CMS or a supplier) into files named by the SKU column.
- Save every image and PDF linked from a public page, such as a press kit, a documentation page or a gallery.
- Archive PDFs (reports, invoices you are entitled to, public filings) from a list of links, with SHA-256 to prove what was saved and when.
- Build an image dataset for machine learning from the image URLs in a dataset, keeping the row index to join labels back.
- Back up the media of your own website or CDN from a URL list.
- Turn short-lived links (signed URLs from an export) into stable files in Apify storage before they expire.
- Feed downloaded files into the next Actor in a pipeline, such as an OCR or PDF text extractor, using the public links.

## How to use it

1. Choose where the file links come from: paste direct links into **urls**, link a public CSV or Google Sheet in **listUrls**, add web pages to **pageUrls**, or give the **datasetId** of another Actor run and the **urlFields** to read.
2. Optionally keep only some **fileTypes**, name files after a column or field (**listFileNameColumn**, **fileNameField**) and turn on **createZip**.
3. Click **Start**. Each dataset row is one file with its public download link; the files and the optional `files.zip` are in the run's key-value store. Export the rows as JSON, CSV or Excel, or read them through the Apify API.

## Input

| Field | Default | Description |
| --- | --- | --- |
| `urls` | — | File URLs, one per line. Via API also `{"url": "...", "fileName": "..."}` objects. |
| `listUrls` | — | Links to public CSV, TSV, TXT files or Google Sheets with file URLs. |
| `listUrlColumns` | all URL cells | Header names of the columns with the file URLs, e.g. `Image`. |
| `listFileNameColumn` | — | Column used as the file name, e.g. `SKU`. |
| `pageUrls` | — | Web pages whose images and file links are downloaded. |
| `pageLinkedFiles` | true | Also download files linked from the page (PDF, ZIP, DOCX...). |
| `maxFilesPerPage` | 200 | File URLs used from each page (up to 5,000). |
| `datasetId` | — | Dataset of another Actor run to read file URLs from. |
| `urlFields` | `url` | Paths of the URL fields in each dataset row, e.g. `image`, `images`, `images[*].url`. |
| `fileNameField` | — | Dataset field used as the file name, e.g. `sku`. |
| `maxDatasetItems` | 1000 | Rows read from the dataset and from each list. |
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

Example with a Google Sheet that has `SKU` and `Image URL` columns:

```json
{
  "listUrls": ["https://docs.google.com/spreadsheets/d/YOUR_SHEET_ID/edit#gid=0"],
  "listUrlColumns": ["Image URL"],
  "listFileNameColumn": "SKU",
  "createZip": true
}
```

Example with web pages, keeping only images and PDFs:

```json
{
  "pageUrls": ["https://pypi.org/project/pypdf/"],
  "fileTypes": ["image", "pdf"],
  "maxFilesPerPage": 50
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
  "sourceUrl": null,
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

`sourceItem` is the dataset or list row the URL came from, and `sourceUrl` the list or page it was found on. Rows that were not downloaded have `status` set to `duplicate`, `invalid`, `rejected` (HTTP error, web page, empty or oversized file), `filtered`, `blocked` or `failed` (network error or timeout) or `source-failed` (a list or page that could not be read, such as a Google Sheet that is not shared publicly), an `error` that says why, and are not charged. The files themselves are in the run's default key-value store, `files.zip` too when requested, and `RUN_SUMMARY` holds the totals. Results arrive as downloads finish; sort by `index` to get your input order.

## Pricing

Pay per event, with no start fee:

| Event | Price | When |
| --- | --- | --- |
| File downloaded | $0.0015 | A file was downloaded and stored. Includes its first 5 MB. |
| Extra 5 MB | $0.0015 | Each started 5 MB of a file beyond its first 5 MB. |

Examples: 1,000 product images under 5 MB cost **$1.50**; a 12 MB PDF costs $0.0045 (file + 2 extra blocks); 100 PDFs of 1 MB cost $0.15. Reading lists, Google Sheets and pages is free. Duplicates, broken links, HTTP errors, web pages, filtered types, oversized files, blocked addresses and timeouts cost nothing, and the ZIP is free. Apify platform usage is included. You can set a maximum charge per run in Apify; the run stops cleanly when it is reached.

## Data source and legal

The Actor sends one plain HTTP GET per URL, list and page you provide, from Apify's servers, without logging in, without proxies or browsers, and without trying to get around blocks, paywalls or rate limits. It downloads only what you point it to. You are responsible for having the right to download and store those files and for following the terms of the sites that host them. Do not use it for content you are not allowed to copy. Files stay in your own Apify storage under your account's data retention.

## Limits

- Files up to 100 MB each (`maxFileSizeMb`, default 50). For very large files, use a dedicated tool.
- No crawling: from each page in `pageUrls` it reads only that page, without following links to other pages. Pages that build their content with JavaScript, or need a login, may return no files (the row says so, for free).
- Lists and pages are read up to 10 MB each; Google Sheets must be shared as "Anyone with the link can view" or published to the web.
- No login, cookies or custom headers, so files behind a login or a paywall cannot be downloaded.
- Sites that block data-center traffic may answer 403; those rows are free.
- Memory: up to `maxConcurrency` files are held in memory at once, and the ZIP is built on disk and uploaded at the end. Raise the run memory above 512 MB for big ZIPs or many large files in parallel.

## FAQ

**Am I charged for links that fail?** No. Only files that were downloaded and stored are charged. Every other row is free and says why it was skipped.

**What happens when a link opens a web page instead of a file?** It is skipped for free, because a page is usually a login wall or an error. Turn on `allowHtml` if you really want to save pages as `.html` files.

**How do I download the images found by another scraper?** Put its run's dataset ID in `datasetId` and the field that holds the image URLs in `urlFields`, for example `images` or `images[*].url`. Use `fileNameField` to name the files by SKU or ID.

**Can I use a Google Sheet?** Yes. Share it as "Anyone with the link can view" and paste its link in `listUrls`. Name the column with the URLs in `listUrlColumns` (or leave it empty to use every cell with a URL) and, optionally, a column such as `SKU` in `listFileNameColumn`.

**How do I download all images from a web page?** Put the page in `pageUrls` and choose `fileTypes: ["image"]`. Each image is downloaded once, in its largest `srcset` size.

**How do I get everything at once?** Turn on `createZip` and open `files.zip` from the key-value store of the run, or use the `fileUrl` of each row.

**Are the links public?** Each `fileUrl` points to the run's key-value store on Apify and works for anyone who has the link, according to your storage access settings. Keep it private if the files are.

**Can I use it from Make, n8n, Zapier or the API?** Yes. Start the Actor with the Apify connector or API, then read the dataset rows or download `files.zip`.

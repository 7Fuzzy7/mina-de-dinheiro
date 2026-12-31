# Bulk PDF Text Extractor

PDF to text in bulk: paste a list of PDF URLs and get clean, searchable text for each document, the text of every page separately, and the document metadata (title, subject, producer, creation and modification dates). It downloads each file once with a plain HTTP request, with no browser, and you pay one flat price only for PDFs where text was actually extracted, with no per-page fee, however long the document. Scanned, password-protected, broken or oversized files are listed with the reason and cost nothing.

## What it does

- **Full text and text per page**: one `text` field for the whole document plus a `pages` list with the page number, text and character count of each page, ready for search indexes, citations, or chunking for AI, LLM and RAG pipelines.
- **Clean output**: words split by a hyphen at the end of a line are joined again, ligatures such as "ﬁ" become normal letters, soft hyphens and null characters are removed, and runs of blank lines and spaces are collapsed. Nothing is paraphrased or summarized; the text is what the PDF contains.
- **Page ranges**: extract only what you need, e.g. `1-3` for the first pages of long reports, or `1, 10-` to skip a table of contents. A per-document page cap keeps huge files under control, and the `truncated` field tells you when a document had more pages.
- **Metadata**: title, subject, keywords, creator, producer, creation date and modification date, with PDF dates converted to ISO 8601 (`2024-01-02T03:04:05Z`). The author field is deliberately never returned.
- **File facts**: final URL after redirects, file name (from the `Content-Disposition` header or the URL), size in bytes, page count, word count and a SHA-256 hash, so you can detect when a document changes or remove duplicates.
- **Fair billing**: links that are not PDFs, password-protected files, scanned PDFs with no text layer, files above your size limit, HTTP errors and timeouts are listed with an `error` message and never charged.

## Use cases

- **AI and RAG pipelines**: feed reports, papers, manuals and filings into an AI assistant or vector database, with page numbers kept for citations.
- **Searchable archives**: build a full-text archive of public documents.
- **Term checks**: find which PDFs in a list mention a term.
- **Research**: extract the first pages (abstract, summary) of many papers with `pageRange`.
- **Change monitoring**: schedule the same URLs and compare the `sha256` hash between runs.

## How to use it

1. Paste direct links to PDF files into **startUrls**, one per line. Links that redirect to a PDF are followed.
2. Optionally set a **pageRange** (for example `1-5`) and turn off **includePages** or **includeText** if you need only one of them.
3. Click **Start**. Each dataset row is one PDF. Export it as JSON, CSV or Excel, or read it through the Apify API.

## Input

| Field | What it does |
| --- | --- |
| `startUrls` | PDF URLs. Required. Duplicates are removed. |
| `maxResults` | Maximum number of PDFs in the run (default 100). |
| `pageRange` | Pages to extract, e.g. `1-3, 5, 10-`. Empty = all pages. |
| `maxPagesPerPdf` | Page cap per document, 1–5,000 (default 500). |
| `includeText` | Whole-document text in `text` (default on). |
| `includePages` | Per-page text in `pages` (default on). |
| `includeMetadata` | Document metadata in `metadata` (default on). |
| `maxFileSizeMb` | Skip larger files, 1–200 MB (default 50). |
| `maxConcurrency` | PDFs processed in parallel, 1–10 (default 3). |
| `requestTimeoutSecs` | Download time limit per file, 5–300 seconds (default 60). |

```json
{
  "startUrls": ["https://example.org/reports/annual-report-2025.pdf"],
  "pageRange": "1-10",
  "includePages": true,
  "maxResults": 100
}
```

## Output

One row per PDF. Example (shortened):

```json
{
  "url": "https://example.org/reports/annual-report-2025.pdf",
  "finalUrl": "https://cdn.example.org/files/annual-report-2025.pdf",
  "fileName": "annual-report-2025.pdf",
  "fileSizeBytes": 1834221,
  "sha256": "9f2c…",
  "pageCount": 64,
  "pagesExtracted": 10,
  "pagesWithoutText": 1,
  "charCount": 28411,
  "wordCount": 4630,
  "truncated": true,
  "text": "Annual Report 2025\n\nLetter to shareholders …",
  "pages": [
    { "page": 1, "text": "Annual Report 2025", "charCount": 18 },
    { "page": 2, "text": "Letter to shareholders …", "charCount": 3120 }
  ],
  "metadata": {
    "title": "Annual Report 2025",
    "subject": null,
    "keywords": null,
    "creator": "Microsoft Word",
    "producer": "Adobe PDF Library 17.0",
    "creationDate": "2026-03-02T09:14:00+01:00",
    "modificationDate": "2026-03-02T09:20:11+01:00"
  },
  "error": null,
  "extractedAt": "2026-12-14T10:15:00+00:00"
}
```

A failed PDF keeps `url`, `finalUrl` when there was a response, and `error`, for example `"No text layer found (scanned or image-only PDF). OCR is not supported."`, and is free.

## Pricing

Pay per event: **$2.00 per 1,000 PDFs with extracted text** ($0.002 per PDF), with no start fee and no charge per page, so a run of 10 PDFs costs $0.02 in results, and a 300-page report costs the same $0.002 as a 3-page memo. Failed PDFs cost nothing. Platform usage is small because there is no browser, no proxy and no OCR engine; the Actor runs on 512 MB of memory by default.

| PDFs extracted | Price for results |
| --- | --- |
| 100 | $0.20 |
| 1,000 | $2.00 |
| 10,000 | $20.00 |

You can set a maximum charge per run in Apify; the Actor stops cleanly when it is reached.

## Data source and legal

The Actor downloads only the files at the URLs you provide, with one ordinary HTTP GET request per file, the same request a browser makes. It does not log in, does not use proxies or any technique to get around blocking, does not crawl other pages, and does not break PDF passwords: protected files are skipped. Text extraction uses the open-source pypdf library. The PDF author field is never returned. You are responsible for having the right to process the documents you submit and for using the text in line with copyright and the terms of the sites that host them.

## Limits

- **No OCR**: scanned PDFs and pages that are only images have no text layer, so they come back with an error (free). Pages with little or no text inside a normal PDF are counted in `pagesWithoutText`.
- **Layout**: text follows the order stored in the PDF. Multi-column layouts, tables and footnotes may come out in reading order that differs from the visual page; tables are returned as text, not as rows and columns.
- **Characters**: some PDFs use fonts without a proper character map; their text can miss characters such as apostrophes or come out garbled. This depends on how the PDF was produced.
- **Links behind a login, a cookie wall or a viewer page** (HTML that embeds a PDF) are not PDFs; use the direct file link.
- Files larger than `maxFileSizeMb` are skipped. For very large documents, raise the run memory and lower `maxConcurrency`.

## FAQ

**Does it work with PDF links that do not end in .pdf?** Yes. The Actor checks the file content itself, not the extension, and follows up to 10 redirects.

**Why was a PDF not charged?** Because no text was delivered: it was not a PDF, was password-protected, was scanned without a text layer, was too large, or the download failed. The `error` field explains which.

**Is the output good for RAG and LLMs?** Yes. Use `pages` to keep page numbers for citations, or `text` for one block per document; both are cleaned of broken hyphenation and extra whitespace.

**Can I extract text from PDFs I have on my computer?** Upload them to any place that gives a direct link (for example an Apify key-value store or cloud storage) and paste the links.

**Can I track changes in a document?** Yes: schedule the Actor with the same URLs and compare the `sha256` field between runs.

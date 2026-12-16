# Bulk OCR - Image to Text & Scanned PDF OCR

Image to text and screenshot to text OCR in bulk: paste a list of image or scanned PDF URLs and get the recognized text of every page, with a confidence score and, if you want, every line and word with its position on the page. It works with PNG, JPEG, WebP, GIF, BMP, multi-page TIFF and scanned PDFs, in 20 languages, with no browser and no API key. You pay only for pages where text was recognized; blank pages, broken links and unsupported files are listed with the reason and cost nothing.

## What it does

- **OCR for images and scanned PDFs**: screenshots, photos of documents, receipts, labels, faxes and scanned PDFs. Each image is one page; PDFs and multi-page TIFFs give one dataset row per page, with the page number.
- **20 languages, mixed if needed**: English, Portuguese, Spanish, French, German, Italian, Dutch, Polish, Turkish, Russian, Ukrainian, Indonesian, Vietnamese, Arabic, Hindi, Chinese (simplified and traditional), Japanese, Korean and Thai. Combine up to 4 per run, for example `eng` + `deu` + `fra` for European documents.
- **Text with reading order**: lines are kept in order and paragraphs are separated by a blank line, ready for search, AI, LLM and RAG pipelines.
- **Confidence and positions**: a mean confidence (0-100) for each page, and optionally every line or word with its own confidence and pixel box (`left`, `top`, `width`, `height`) for forms, receipts, redaction or highlighting.
- **Image clean-up**: fixes phone camera rotation (EXIF), converts to grayscale, stretches contrast and enlarges small images before OCR. You can turn it off for clean scans.
- **Fair billing**: pages with no recognizable text, files that are not images or PDFs, password-protected PDFs, files above your size limit, HTTP errors and timeouts are listed with an `error` message and never charged.

## Use cases

- **Digitize scanned documents**: turn scanned PDFs and faxes into searchable text, page by page.
- **Screenshots to text**: extract text from app or web screenshots for QA, support tickets or documentation.
- **Receipts, invoices and labels**: get the raw text and line positions as input for your own parsing rules or an AI model.
- **AI and RAG preparation**: feed image-only documents into a vector database, with page numbers kept for citations.
- **Mixed PDF archives**: use this Actor for the scanned files and the Bulk PDF Text Extractor for PDFs that already contain text (it is faster and cheaper for those).

## How to use it

1. Paste direct links to images or PDFs into **startUrls**, one per line. Links that redirect to the file are followed.
2. Set the **languages** of the text (default English). Pick **Layout detail** = lines or words if you need positions.
3. Click **Start**. Each dataset row is one page. Export it as JSON, CSV or Excel, or read it through the Apify API.

## Input

| Field | What it does |
| --- | --- |
| `startUrls` | Image or PDF URLs. Required. Duplicates are removed. |
| `languages` | Up to 4 languages, e.g. `["eng", "por"]` (default `eng`). Forms like `en`, `pt`, `English`, `zh-CN` and `eng+spa` also work. |
| `maxResults` | The run stops after this many pages with text (default 100). |
| `outputDetail` | `text` (default), `lines` (adds lines with boxes) or `words` (adds lines and words). |
| `segmentation` | Page layout: `auto` (default), `single_column`, `single_block` (receipts), `sparse_text` (photos, signs), `single_line`. |
| `preprocess` | Rotation fix, grayscale, contrast and upscaling of small images (default on). |
| `maxPagesPerFile` | Pages read from each PDF or TIFF, 1–500 (default 20). |
| `pdfDpi` | Resolution for PDF pages, 72–400 (default 200; use 300 for tiny print). |
| `maxFileSizeMb` | Skip larger files, 1–100 MB (default 20). |
| `maxConcurrency` | Files processed in parallel, 1–8 (default 2). |
| `requestTimeoutSecs` | Download time limit per file, 5–300 seconds (default 60). |

```json
{
  "startUrls": ["https://example.org/scans/contract-2019.pdf", "https://example.org/img/receipt.jpg"],
  "languages": ["eng", "spa"],
  "outputDetail": "lines",
  "maxResults": 100
}
```

## Output

One row per page. Example (shortened, `outputDetail` = `lines`):

```json
{
  "url": "https://example.org/img/receipt.jpg",
  "finalUrl": "https://cdn.example.org/img/receipt.jpg",
  "fileName": "receipt.jpg",
  "fileType": "jpeg",
  "fileSizeBytes": 412880,
  "sha256": "5be1…",
  "page": 1,
  "pageCount": 1,
  "languages": "eng+spa",
  "text": "CORNER CAFE\nCappuccino 3.50\nCroissant 2.20\n\nTOTAL 5.70",
  "charCount": 54,
  "wordCount": 8,
  "meanConfidence": 91.7,
  "width": 1200,
  "height": 1600,
  "ocrWidth": 1200,
  "ocrHeight": 1600,
  "lines": [
    { "text": "CORNER CAFE", "confidence": 95.2, "bbox": { "left": 402, "top": 88, "width": 390, "height": 52 } }
  ],
  "words": null,
  "truncated": false,
  "error": null,
  "processedAt": "2026-12-16T10:15:00+00:00"
}
```

Boxes are in pixels of the image the OCR engine read (`ocrWidth` × `ocrHeight`). That is the original size unless the image was enlarged (small images) or reduced (sides over 6,000 px), so scale by `width / ocrWidth` to map boxes onto the original. A failed page or file keeps `url`, `error` and whatever was known, for example `"No text recognized on this page."`, and is free.

## Pricing

Pay per event: **$3.00 per 1,000 pages with recognized text** ($0.003 per page), with no start fee. One image is one page. A run of 100 screenshots costs $0.30 in results. Blank pages and failures cost nothing. There is no browser, no proxy and no paid OCR API behind it; the Actor runs on 1 GB of memory by default.

| Pages with text | Price for results |
| --- | --- |
| 100 | $0.30 |
| 1,000 | $3.00 |
| 10,000 | $30.00 |

You can set a maximum charge per run in Apify; the Actor stops cleanly when it is reached.

## Data source and legal

The Actor downloads only the files at the URLs you provide, with one ordinary HTTP GET request per file, the same request a browser makes. It does not log in, does not use proxies or any technique to get around blocking, does not crawl other pages and does not break PDF passwords. OCR runs inside the Actor with the open-source Tesseract engine (Apache 2.0); files are not sent to any third-party service. You are responsible for having the right to process the files you submit, including any personal data they may contain, and for using the text in line with copyright and the terms of the sites that host them.

## Limits

- **Accuracy depends on the image**: clean scans at 200–300 DPI give the best results. Blurry phone photos, handwriting, decorative fonts, very small text and text over busy backgrounds give lower confidence or no text. Handwriting is not supported.
- **Layout**: text is returned in reading order line by line; tables come back as lines of text, not as rows and cells.
- **One frame of animated GIFs** is read. Multi-page TIFFs and PDFs are read up to `maxPagesPerFile`; `truncated` tells you when there were more pages.
- **PDFs that already contain text** are rendered and read with OCR like scans, which is slower and less exact than reading their text layer. Use a PDF text extractor for those.
- Images over 40 megapixels are rejected; sides over 6,000 px are reduced before OCR. Files larger than `maxFileSizeMb` are skipped.
- **Speed**: OCR uses CPU. Expect a few seconds per page at 1 GB; more memory gives the run more CPU.

## FAQ

**Do I need a Google, AWS or OpenAI key?** No. The OCR engine runs inside the Actor, so there is nothing to sign up for and no extra API cost.

**What exactly am I charged for?** Only one event: a page where text was recognized, $0.003 each. There is no start fee and no separate charge for downloading or checking an image, so a blank or unreadable page costs nothing at all.

**Why was a page not charged?** Because no text was delivered: the page was blank or unreadable, the file was not an image or PDF, was protected, too large, or the download failed. The `error` field explains which.

**Which languages should I choose?** Only the ones in your files. Each extra language makes OCR slower and can lower accuracy. For a mix of English and Portuguese use `["eng", "por"]`.

**Does it work with links that do not end in .png or .pdf?** Yes. The Actor checks the file content itself, not the extension, and follows up to 10 redirects.

**Can I process files from my computer?** Upload them to any place that gives a direct link (for example an Apify key-value store or cloud storage) and paste the links.

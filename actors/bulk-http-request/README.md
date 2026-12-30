# Bulk HTTP Request & API Caller

Send HTTP requests to any REST API in bulk, or one API call at a time from Clay, n8n, Make or Zapier: GET, POST, PUT, PATCH, DELETE, HEAD or OPTIONS, each with its own headers, query parameters and JSON, form or text body. Every request comes back as one row with the status code, response headers and the answer, with JSON already parsed. One run can send one request or thousands, so you do not need one run per API call. It costs **$2.00 per 1,000 requests answered**, with no start fee, and requests that never got an answer (DNS errors, timeouts, refused connections) are free.

## What it does

- **Any method, any API**: send GET, POST, PUT, PATCH, DELETE, HEAD and OPTIONS requests to public HTTP or HTTPS endpoints.
- **Per-request or shared settings**: set a default method, headers, query parameters and JSON body once, and override them per request.
- **Bodies**: JSON (`json`), form fields (`form`, sent as `application/x-www-form-urlencoded`) or raw text such as XML or GraphQL (`body`).
- **Secret API key field**: the `authorization` input is stored encrypted by Apify, is never written to the output and is removed automatically when a redirect goes to another host.
- **Parsed answers**: JSON answers land in the `json` field as real objects; other text goes to `body`; images, PDFs and other binary answers come back as base64.
- **Retries and rate limits**: retries network errors and HTTP 429, 502, 503 and 504 with backoff, honoring `Retry-After`; control parallel requests and add a pause after each request.
- **Order kept**: results come back in the same order as your input, with your own `label` (or `lookupKey`) copied to each row so you can join them back to a spreadsheet or CRM.
- **Results to your webhook**: set `callbackUrl` and every row is also POSTed to it as JSON as soon as its request finishes, the way Clay, n8n and Make receive results. Free, with an optional secret `callbackAuthorization` header.
- **Safe by default**: requests to private, loopback, link-local and cloud metadata addresses are refused, including after redirects.

## Use cases

- Call an API from a no-code tool such as Clay, n8n, Make or Zapier when it has no native integration, using the Apify connector.
- Enrich a list of rows by calling an API once per row and matching the answer back by `label`.
- Push records to a webhook or an internal API in bulk (POST or PATCH), with retries.
- Check that a list of API endpoints or webhooks answers, and how fast (`statusCode`, `elapsedMs`).
- Page through an API by listing the page URLs or `params` and collecting all answers in one dataset.
- Schedule a recurring API call on Apify and keep the history of answers in datasets.

## How to use it

1. Put one object per call in **requests** (`url`, plus `method`, `headers`, `params`, `json` and `label` as needed), or paste plain URLs into **urls**.
2. Set what every call shares once: **method**, **headers**, **queryParams**, **jsonBody**, and your API key in the encrypted **authorization** field.
3. Click **Start**, or call the Actor from Clay, n8n, Make, Zapier or the Apify API. Each dataset row is one request with its status code and answer, in input order.

## Input

| Field | Default | Description |
| --- | --- | --- |
| `requests` | — | List of request objects: `url` (required), `method`, `headers`, `params`, one of `json` / `form` / `body`, and `label`. |
| `urls` | — | Shortcut: plain URLs, each sent with the defaults below. |
| `method` | GET | Default method. |
| `headers` | {} | Default headers for every request. |
| `authorization` | — | Secret value for the `Authorization` header, e.g. `Bearer ...`. |
| `queryParams` | {} | Default query string parameters. |
| `jsonBody` | {} | Default JSON body for POST, PUT, PATCH and DELETE. |
| `maxResults` | 1000 | Maximum requests sent in the run. |
| `maxConcurrency` | 5 | Requests in flight at the same time (1 to 50). |
| `delayBetweenRequestsMs` | 0 | Pause after each request in every parallel slot. |
| `maxRetries` | 1 | Extra attempts on network errors and 429/502/503/504. |
| `requestTimeoutSecs` | 30 | Time limit per attempt. |
| `followRedirects` | true | Follow up to 10 redirects. |
| `parseJson` | true | Parse JSON answers into the `json` field. |
| `maxResponseKb` | 1024 | Answers above this size are cut and flagged. |
| `includeResponseHeaders` | true | Return the response headers. |
| `callbackUrl` | — | Optional webhook: each row is also POSTed here as JSON (free). |
| `callbackAuthorization` | — | Secret `Authorization` header for the callback. |

Example (the exact input of our test run on Apify, 17 Dec 2026):

```json
{
  "requests": [
    {"url": "https://jsonplaceholder.typicode.com/todos/1", "label": "read-one"},
    {"url": "https://jsonplaceholder.typicode.com/posts", "method": "POST",
     "json": {"title": "Hello", "userId": 1}, "label": "create-one"}
  ],
  "maxResults": 2
}
```

## Output

One dataset item per request, in input order. This is the second item of the run above, copied from the real dataset; only the response headers were shortened (the real item has 23 of them):

```json
{
  "index": 1,
  "label": "create-one",
  "method": "POST",
  "url": "https://jsonplaceholder.typicode.com/posts",
  "finalUrl": "https://jsonplaceholder.typicode.com/posts",
  "statusCode": 201,
  "ok": true,
  "contentType": "application/json; charset=utf-8",
  "elapsedMs": 65,
  "attempts": 1,
  "redirects": [],
  "bodyBytes": 50,
  "bodyTruncated": false,
  "json": {"title": "Hello", "userId": 1, "id": 101},
  "body": null,
  "bodyBase64": null,
  "responseHeaders": {
    "content-type": "application/json; charset=utf-8",
    "location": "https://jsonplaceholder.typicode.com/posts/101",
    "x-ratelimit-remaining": "3599999"
  },
  "sentHeaderNames": ["User-Agent"],
  "error": null,
  "requestedAt": "2026-12-17T10:58:32+00:00"
}
```

The whole run (2 requests, both answered) took 2.7 seconds. At the listed price those 2 answered requests cost $0.004.

`ok` is true for 2xx answers. A 404 or 500 answer is still a real answer: it has `statusCode` and the error body from the API, and `error` stays empty. Requests that got no answer have `statusCode: null` and a readable `error`. Header values you sent are never returned, only their names. With `callbackUrl` set, each row also gets `callbackStatus` (the HTTP status your webhook answered) and `callbackError` (empty when the webhook answered 2xx); the row POSTed to the webhook is the same item without these two fields. Export as JSON, CSV or Excel, or read the dataset through the Apify API.

## Pricing

Pay per event: **$0.002 per request answered** ($2.00 per 1,000). No start fee. A request counts as answered when the server sent back any HTTP status, including 4xx and 5xx, and it is charged once even if it was retried. DNS failures, timeouts, refused connections, blocked private addresses and invalid rows are listed with the error and **not charged**. Set a maximum charge per run in Apify and the run stops when it is reached.

Cost examples at this price: 1 request costs $0.002; 500 rows enriched through an API cost $1.00; 10,000 webhook calls cost $20.00.

## Data source and legal

The Actor only sends the requests you describe to the URLs you give it and returns what those servers answer. It does not log in anywhere on its own, does not use proxies, does not bypass blocking or CAPTCHAs and does not collect personal data by itself. You are responsible for having the right to call each API, for respecting its terms and rate limits, and for any personal data your own requests send or receive. API keys belong in the encrypted `authorization` field, not in the URL.

## Limits

- Public internet addresses only: `localhost`, private networks, link-local and cloud metadata addresses are refused.
- No proxies and no IP rotation: APIs that block cloud data-center IPs will answer with their block page or error.
- No JavaScript, cookie jar or browser session: this is a plain HTTP client, not a scraper.
- Answers are kept up to 8 MB each (1 MB by default); larger ones are cut and flagged with `bodyTruncated`.
- No file upload (multipart) in this version.
- The callback is tried twice at most (once more after a network error, a timeout, a 429 or a 5xx answer), does not follow redirects and only goes to public addresses; a webhook that fails never changes the row or its price.

## FAQ

**Am I charged for a 404 or 500 answer?** Yes, because the API was reached and answered; you get its status and error body. You are not charged when there was no answer at all.

**How do I keep my API key safe?** Put it in the `authorization` field. Apify stores it encrypted, the Actor never writes it to the dataset, and it is not forwarded to a different host after a redirect.

**Can I call it once per row from Clay, n8n or Make?** Yes. Send one request per run with a `label`, or batch many rows in one run to save start-up time; the price per request is the same.

**Can it send the results straight to my n8n, Make or Clay webhook?** Yes. Put the webhook address in `callbackUrl`; each row is POSTed there as JSON when its request finishes, at no extra cost, and `label` or `lookupKey` tells you which of your rows it belongs to.

**Does it follow pagination by itself?** No. List the page URLs or `params` you need; each one is a request.

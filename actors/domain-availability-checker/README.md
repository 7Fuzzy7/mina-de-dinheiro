# Bulk Domain Availability Checker - RDAP & DNS

Check if domains are available or already registered, in bulk: paste a list of domains, or a few names to try across endings such as .com, .io and .ai. Every answer comes straight from the official registry through RDAP, the protocol that replaced WHOIS, so a registered domain also comes back with its registrar, creation date, expiry date, days to expiry, status codes and nameservers. Endings without an RDAP server are checked through DNS. It costs **$0.40 per 1,000 domains answered**, with no start fee, and domains the registry did not answer, plus invalid lines, are free.

## What it does

- **Bulk availability check**: one row per domain with `availability` set to `available`, `registered`, `likely_available`, `unknown` or `invalid`, plus a simple `available` true/false.
- **Names × endings**: give names such as `acme` and endings such as `com, io, ai, co.uk` and every combination is checked; with no endings it tries com, net, org, io, ai, co, app and dev.
- **Official registry data**: the RDAP server of each ending is taken from the IANA list, so answers come from the registry itself, not from a reseller's cache or a search page.
- **Details for registered domains**: registrar name and IANA ID, created, updated and expiry dates, `daysToExpiry`, EPP status codes (for example `client transfer prohibited`), nameservers and DNSSEC.
- **DNS for the rest**: for endings whose registry has no RDAP server, a domain with no DNS records is reported as `likely_available` and one with nameservers as `registered`.
- **Clean input**: URLs, `www.`, subdomains, upper case, paths and duplicates are cleaned up; names with accents are converted to punycode (`café.com` → `xn--caf-dma.com`); invalid lines are listed with the reason instead of stopping the run.
- **Gentle with registries**: at most 4 lookups at a time per registry, and retries on rate limits (HTTP 429) and server errors honoring `Retry-After`.
- **No personal data**: registrant, administrative and technical contacts are never saved, even when a registry publishes them.

## Use cases

- Brainstorm a brand or product name and check it across 10 or 20 endings at once.
- Clean a list of domains before outreach or enrichment and drop the ones that are not registered.
- Watch domains you want to buy: schedule a run and filter rows where `available` is true.
- Track expiry dates of your own domains or a portfolio with `daysToExpiry`.
- Feed a no-code flow (Clay, n8n, Make, Zapier) with one domain per call through the Apify connector.
- Give an AI agent a cheap, reliable tool to answer "is this domain free?".

## How to use it

1. Paste domains into **Domains**, or names into **Names to try across endings** and the endings into **Endings (TLDs)**.
2. Optional: turn on **Only save available domains** to keep only the free ones (registered ones are skipped and not charged).
3. Click **Start**, or call the Actor from the Apify API or a no-code tool. Each dataset row is one domain, in input order.

## Input

| Field | Default | Description |
| --- | --- | --- |
| `domains` | — | Domains to check, one per line. URLs and `www.` are cleaned up. |
| `names` | [] | Names without an ending, checked with every ending in `tlds`. |
| `tlds` | com, net, org, io, ai, co, app, dev | Endings for `names`, without the dot. |
| `onlyAvailable` | false | Save and pay only for available or likely available domains. |
| `dnsFallback` | true | Use DNS for endings without RDAP; off marks them `unknown` (free). |
| `maxResults` | 1000 | Maximum domains checked in the run (up to 100,000). |
| `maxConcurrency` | 5 | Parallel lookups (1 to 20; at most 4 per registry). |
| `requestTimeoutSecs` | 15 | Time limit per registry answer. |

Example:

```json
{
  "domains": ["google.com", "https://www.example.org/page"],
  "names": ["mybrandidea"],
  "tlds": ["com", "io", "ai"]
}
```

## Output

```json
{
  "domain": "google.com",
  "input": "google.com",
  "tld": "com",
  "availability": "registered",
  "available": false,
  "source": "rdap",
  "registrar": "MarkMonitor Inc.",
  "registrarIanaId": "292",
  "createdAt": "1997-09-15T04:00:00Z",
  "updatedAt": "2019-09-09T15:39:04Z",
  "expiresAt": "2028-09-14T04:00:00Z",
  "daysToExpiry": 628,
  "status": ["client delete prohibited", "client transfer prohibited"],
  "nameservers": ["ns1.google.com", "ns2.google.com"],
  "dnssec": false,
  "rdapUrl": "https://rdap.verisign.com/com/v1/domain/google.com",
  "note": null,
  "error": null,
  "checkedAt": "2026-12-26T10:00:00Z"
}
```

An available domain comes back with `"availability": "available"`, `"available": true` and empty details. A row with `"availability": "unknown"` carries the reason in `error` (for example `HTTP 429` after all retries) and is not charged.

## Pricing

Pay per event, no start fee:

| What | Price |
| --- | --- |
| Domain answered (available, registered or likely available) | $0.0004 ($0.40 per 1,000) |
| Unknown (registry did not answer) or invalid line | free |
| Registered domain skipped by `onlyAvailable` | free |

Checking 10,000 domains costs $4.00 at most. Set a maximum charge per run in the Apify Console if you want a hard cap; the run stops when it is reached.

## Data source and legal

Answers come from the public RDAP servers of each domain registry, found through the IANA RDAP bootstrap list (RFC 9224). RDAP is the standard that ICANN requires registries to run for public registration data, and automated queries are its intended use. DNS lookups use the public DNS. The Actor needs no login or API key, does not use proxies and does not try to get around rate limits. It saves only the registrar (a company), dates, status codes and nameservers; registrant and contact data are dropped. You are responsible for how you use the results.

## Limits

- "Available" means the registry has no record of the domain. Premium, reserved or blocked names can still be refused or priced higher by a registrar, so confirm at checkout before you rely on it.
- `likely_available` comes from DNS only (no RDAP server for that ending): a domain can be registered without DNS records. Treat it as a strong hint, not a guarantee.
- Some registries limit how fast they answer. Very large lists on a single ending can take longer, and lookups that still fail after retries end as `unknown` (free).
- Subdomains are reduced to the domain you would register (`shop.example.com` → `example.com`, `blog.acme.co.uk` → `acme.co.uk`); the original line stays in `input`. Rare endings with their own second level that is not in the built-in list may be cut one level too short, so give those as the exact domain.
- No WHOIS text parsing and no historical data: this is a live status check.

## FAQ

**Is this the same as WHOIS?** RDAP is the newer, structured replacement for WHOIS, run by the same registries. For most endings, including .com, .net, .org, .io and .ai, it is the official source.

**Why is a domain I know is taken marked available?** That should only happen with registries that answer "not found" for reserved names. Open the `rdapUrl` to see the registry's own answer.

**Do you store or sell my list?** No. Results go only to your own Apify dataset.

**Can I check hundreds of names on one ending?** Yes. Raise `maxResults`; the Actor keeps at most 4 lookups at a time per registry, so big lists on one ending simply take a bit longer.

**Can I try it cheaply?** Yes. Start with a handful of domains: each costs $0.0004 and unknown answers are free.

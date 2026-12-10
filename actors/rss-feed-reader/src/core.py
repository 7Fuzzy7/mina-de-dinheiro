"""Núcleo do RSS & Atom Feed Reader (testável offline)."""
import datetime as dt
import html
import re
from html.parser import HTMLParser
from typing import Any, AsyncIterator, Iterable, Optional
from urllib.parse import urljoin, urlparse

import feedparser

MAX_FEED_BYTES = 20 * 1024 * 1024
FEED_TYPES = ("application/rss+xml", "application/atom+xml", "application/feed+json", "application/xml", "text/xml")
COMMON_PATHS = ("/feed", "/rss", "/rss.xml", "/feed.xml", "/atom.xml", "/index.xml")
TAG_RE = re.compile(r"<[^>]+>")


class InputError(ValueError):
    pass


def validate_input(raw: dict) -> dict:
    urls = [u.get("url") if isinstance(u, dict) else u for u in (raw.get("startUrls") or [])]
    urls = [u.strip() for u in urls if u and u.strip()]
    if not urls:
        raise InputError("Informe ao menos uma URL em startUrls (feed ou site).")
    urls = [u if "://" in u else "https://" + u for u in urls]
    for u in urls:
        if urlparse(u).scheme not in ("http", "https"):
            raise InputError(f"URL inválida: {u}")
    max_results = int(raw.get("maxResults", 500))
    if not 1 <= max_results <= 100000:
        raise InputError("maxResults deve estar entre 1 e 100.000.")
    since = raw.get("publishedAfter")
    since_date = None
    if since:
        try:
            since_date = dt.date.fromisoformat(since[:10])
        except ValueError as exc:
            raise InputError("publishedAfter deve estar no formato AAAA-MM-DD.") from exc
    kw = [k.lower() for k in (raw.get("keywords") or []) if k.strip()]
    return {"startUrls": urls, "maxResults": max_results, "publishedAfter": since_date,
            "keywords": kw, "onlyNew": bool(raw.get("onlyNew", False)),
            "maxItemsPerFeed": int(raw.get("maxItemsPerFeed", 1000))}


class _LinkFinder(HTMLParser):
    def __init__(self):
        super().__init__()
        self.feeds = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "link" and (a.get("rel") or "").lower() == "alternate" and \
                (a.get("type") or "").lower() in FEED_TYPES and a.get("href"):
            self.feeds.append(a["href"])


def feeds_from_html(text: str, base: str) -> list:
    finder = _LinkFinder()
    try:
        finder.feed(text)
    except Exception:
        pass
    return [urljoin(base, f) for f in finder.feeds]


def clean(text: Optional[str], limit: int = 2000) -> Optional[str]:
    if not text:
        return None
    return re.sub(r"\s+", " ", html.unescape(TAG_RE.sub(" ", text))).strip()[:limit] or None


def _iso(struct) -> Optional[str]:
    if not struct:
        return None
    return dt.datetime(*struct[:6], tzinfo=dt.timezone.utc).isoformat()


def parse_feed(content: bytes, feed_url: str) -> tuple:
    parsed = feedparser.parse(content)
    if parsed.bozo and not parsed.entries:
        raise ValueError(f"feed inválido: {parsed.get('bozo_exception')}")
    meta = {"feedTitle": clean(parsed.feed.get("title"), 300), "feedUrl": feed_url,
            "siteUrl": parsed.feed.get("link")}
    items = []
    for e in parsed.entries:
        items.append({
            **meta,
            "title": clean(e.get("title"), 500),
            "url": e.get("link"),
            "id": e.get("id") or e.get("link"),
            "published": _iso(e.get("published_parsed") or e.get("updated_parsed")),
            "author": clean(e.get("author"), 200),
            "summary": clean(e.get("summary")),
            "categories": [t.get("term") for t in e.get("tags", []) if t.get("term")],
            "enclosures": [{"url": l.get("href"), "type": l.get("type")} for l in e.get("links", [])
                           if l.get("rel") == "enclosure" and l.get("href")],
        })
    return meta, items


def keep(item: dict, params: dict) -> bool:
    if params["publishedAfter"]:
        if not item["published"] or dt.date.fromisoformat(item["published"][:10]) < params["publishedAfter"]:
            return False
    if params["keywords"]:
        text = " ".join(filter(None, [item["title"], item["summary"], " ".join(item["categories"])])).lower()
        if not any(k in text for k in params["keywords"]):
            return False
    return True


async def _get(client: Any, url: str):
    try:
        r = await client.get(url, follow_redirects=True)
        return r.status_code, r.content[:MAX_FEED_BYTES], (r.headers.get("content-type") or "").lower()
    except Exception as exc:
        return None, str(exc).encode(), ""


def _is_feed(body: bytes, ctype: str) -> bool:
    head = body[:600].lower()
    return any(t in ctype for t in ("rss", "atom", "xml", "feed+json")) or b"<rss" in head or b"<feed" in head


async def resolve_feeds(client: Any, url: str) -> list:
    status, body, ctype = await _get(client, url)
    if status == 200 and _is_feed(body, ctype):
        return [(url, body)]
    found = feeds_from_html(body.decode("utf-8", "ignore"), url) if status == 200 else []
    if not found:
        p = urlparse(url)
        found = [f"{p.scheme}://{p.netloc}{path}" for path in COMMON_PATHS]
    out = []
    for f in found:
        s, b, c = await _get(client, f)
        if s == 200 and _is_feed(b, c):
            out.append((f, b))
            if len(found) > 1 and f.endswith(COMMON_PATHS):
                break
    return out


async def fetch_records(params: dict, client: Any, seen: Optional[Iterable[str]] = None,
                        log=print) -> AsyncIterator[dict]:
    seen = set(seen or ())
    emitted = set()
    for start in params["startUrls"]:
        feeds = await resolve_feeds(client, start)
        if not feeds:
            yield {"feedUrl": None, "url": None, "source": start, "error": "no_feed_found"}
            continue
        for feed_url, body in feeds:
            try:
                _, items = parse_feed(body, feed_url)
            except Exception as exc:
                log(f"Feed inválido {feed_url}: {exc}")
                yield {"feedUrl": feed_url, "url": None, "source": start, "error": "invalid_feed"}
                continue
            for item in items[: params["maxItemsPerFeed"]]:
                key = item["id"] or item["url"]
                if not key or key in emitted or not keep(item, params):
                    continue
                if params["onlyNew"] and key in seen:
                    continue
                emitted.add(key)
                yield {"source": start, **item}

"""Núcleo do On-Page SEO Audit (sem dependência da Apify, testável offline).

Baixa cada página uma vez (sem navegador, sem proxy), lê o HTML e os
cabeçalhos e aplica checagens de SEO on-page com severidade e dica de
correção. Opcionalmente segue links internos do mesmo site, respeitando o
robots.txt. Não coleta e-mails, telefones nem qualquer dado pessoal.
"""
import asyncio
import datetime as dt
import json
import re
import time
from html.parser import HTMLParser
from typing import Any, AsyncIterator, Callable, Optional
from urllib.parse import urldefrag, urljoin, urlparse
from urllib.robotparser import RobotFileParser

MAX_HTML_BYTES = 3 * 1024 * 1024
USER_AGENT_TOKEN = "OnPageSEOAudit"
SEVERITY_PENALTY = {"error": 15, "warning": 5, "notice": 1}
SKIP_EXTENSIONS = re.compile(
    r"\.(pdf|jpe?g|png|gif|webp|svg|ico|bmp|tiff?|avif|css|js|mjs|json|xml|rss|atom|txt|csv|zip|gz|tgz|rar|7z|"
    r"mp3|mp4|m4a|wav|ogg|webm|mov|avi|woff2?|ttf|eot|otf|docx?|xlsx?|pptx?|exe|dmg|apk|iso)$", re.I)

TITLE_MIN, TITLE_MAX = 30, 60
DESC_MIN, DESC_MAX = 70, 160
THIN_WORDS = 200
SLOW_MS = 1500


class InputError(ValueError):
    pass


# ---------------------------------------------------------------- entrada

def normalize_url(value: str) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    if "://" not in value:
        value = "https://" + value
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or " " in parsed.netloc:
        raise InputError(f"Invalid URL: {value}")
    if not parsed.path:
        value = value + "/"
    return urldefrag(value)[0]


def _int(raw: dict, key: str, default: int, lo: int, hi: int) -> int:
    try:
        value = int(raw.get(key, default) if raw.get(key) is not None else default)
    except (TypeError, ValueError):
        raise InputError(f"{key} must be a whole number.")
    if not lo <= value <= hi:
        raise InputError(f"{key} must be between {lo:,} and {hi:,}.")
    return value


def validate_input(raw: dict) -> dict:
    items = raw.get("startUrls") or raw.get("urls") or []
    urls, seen = [], set()
    for item in items:
        u = normalize_url(item.get("url") if isinstance(item, dict) else str(item))
        if u and u not in seen:
            seen.add(u)
            urls.append(u)
    if not urls:
        raise InputError("Add at least one page URL or domain to startUrls.")
    return {
        "startUrls": urls,
        "maxResults": _int(raw, "maxResults", 100, 1, 100_000),
        "crawl": bool(raw.get("crawl", False)),
        "maxPagesPerSite": _int(raw, "maxPagesPerSite", 25, 1, 10_000),
        "respectRobotsTxt": bool(raw.get("respectRobotsTxt", True)),
        "maxConcurrency": _int(raw, "maxConcurrency", 5, 1, 20),
        "requestTimeoutSecs": _int(raw, "requestTimeoutSecs", 20, 5, 120),
    }


# ---------------------------------------------------------------- HTML

class _PageParser(HTMLParser):
    _SKIP_TEXT = {"script", "style", "noscript", "template", "svg"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title, self.lang, self.base = "", "", ""
        self.meta: dict = {}
        self.meta_robots: list = []
        self.charset = False
        self.canonicals: list = []
        self.hreflang: list = []
        self.icons = 0
        self.headings: dict = {f"h{i}": [] for i in range(1, 7)}
        self.images: list = []
        self.anchors: list = []
        self.resources: list = []
        self.jsonld: list = []
        self.microdata = False
        self.words = 0
        self._title_open = False
        self._heading: Optional[str] = None
        self._heading_text = ""
        self._skip_depth = 0
        self._jsonld_open = False
        self._jsonld_buf = ""

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if "itemscope" in a:
            self.microdata = True
        if tag == "html" and a.get("lang"):
            self.lang = a["lang"].strip()
        elif tag == "base" and a.get("href") and not self.base:
            self.base = a["href"].strip()
        elif tag == "title" and not self.title:
            self._title_open = True
        elif tag == "meta":
            if "charset" in a or a.get("http-equiv", "").lower() == "content-type":
                self.charset = True
            key = (a.get("name") or a.get("property") or "").strip().lower()
            if key and "content" in a:
                if key in ("robots", "googlebot"):
                    self.meta_robots.append(a["content"].strip())
                self.meta.setdefault(key, a["content"].strip())
        elif tag == "link":
            rel = a.get("rel", "").lower().split()
            href = a.get("href", "").strip()
            if "canonical" in rel and href:
                self.canonicals.append(href)
            if "alternate" in rel and a.get("hreflang") and href:
                self.hreflang.append({"lang": a["hreflang"].strip(), "url": href})
            if "icon" in rel:
                self.icons += 1
            if href and ("stylesheet" in rel or "preload" in rel):
                self.resources.append(href)
        elif tag in self.headings:
            self._heading, self._heading_text = tag, ""
        elif tag == "img":
            self.images.append({"src": a.get("src", ""), "hasAlt": "alt" in a,
                                "emptyAlt": "alt" in a and not a["alt"].strip()})
            if a.get("src"):
                self.resources.append(a["src"])
        elif tag == "a" and "href" in a:
            self.anchors.append({"href": a["href"].strip(), "rel": a.get("rel", "").lower()})
        elif tag in ("script", "iframe", "video", "audio", "source", "embed"):
            if a.get("src"):
                self.resources.append(a["src"])
            if tag == "script" and a.get("type", "").lower() == "application/ld+json":
                self._jsonld_open, self._jsonld_buf = True, ""
        if tag in self._SKIP_TEXT:
            self._skip_depth += 1

    def handle_endtag(self, tag):
        if tag == "title":
            self._title_open = False
        elif tag == self._heading:
            self.headings[tag].append(" ".join(self._heading_text.split())[:300])
            self._heading = None
        if tag == "script" and self._jsonld_open:
            self.jsonld.append(self._jsonld_buf)
            self._jsonld_open = False
        if tag in self._SKIP_TEXT and self._skip_depth:
            self._skip_depth -= 1

    def handle_data(self, data):
        if self._jsonld_open:
            self._jsonld_buf += data
            return
        if self._title_open:
            self.title += data
            return
        if self._heading:
            self._heading_text += data
        if not self._skip_depth:
            self.words += len(re.findall(r"\w+", data))


def parse_page(html: str) -> _PageParser:
    parser = _PageParser()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:  # HTML quebrado: fica com o que deu para ler
        pass
    return parser


def jsonld_types(blocks: list) -> list:
    """Tipos schema.org declarados em JSON-LD (inclui @graph e listas)."""
    found: list = []

    def walk(node):
        if isinstance(node, list):
            for n in node:
                walk(n)
        elif isinstance(node, dict):
            t = node.get("@type")
            for v in (t if isinstance(t, list) else [t]):
                if isinstance(v, str) and v and v not in found:
                    found.append(v)
            if "@graph" in node:
                walk(node["@graph"])

    for raw in blocks:
        try:
            walk(json.loads(raw.strip()))
        except Exception:
            continue
    return found


def _host(url: str) -> str:
    h = (urlparse(url).hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def _same_url(a: str, b: str) -> bool:
    pa, pb = urlparse(a), urlparse(b)
    return (_host(a) == _host(b) and (pa.path or "/").rstrip("/") == (pb.path or "/").rstrip("/")
            and pa.query == pb.query)


# ---------------------------------------------------------------- auditoria

def audit_page(url: str, final_url: str, status: int, headers: dict, html: str, *,
               redirects: int = 0, response_ms: Optional[int] = None,
               robots_allows_googlebot: Optional[bool] = None) -> tuple:
    """Devolve (registro, links internos absolutos) de uma página HTML já baixada."""
    headers = {k.lower(): str(v) for k, v in (headers or {}).items()}
    p = parse_page(html)
    base = urljoin(final_url, p.base) if p.base else final_url
    issues: list = []

    def issue(code, severity, message):
        issues.append({"code": code, "severity": severity, "message": message})

    title = " ".join(p.title.split())
    if not title:
        issue("title_missing", "error", "The page has no <title>. Add a unique, descriptive title.")
    elif len(title) > TITLE_MAX:
        issue("title_too_long", "warning",
              f"Title has {len(title)} characters; search results usually cut it after ~{TITLE_MAX}.")
    elif len(title) < TITLE_MIN:
        issue("title_too_short", "notice",
              f"Title has {len(title)} characters; {TITLE_MIN}-{TITLE_MAX} usually describes the page better.")

    desc = " ".join(p.meta.get("description", "").split())
    if not desc:
        issue("meta_description_missing", "warning",
              "No meta description. Add a 70-160 character summary to control the search snippet.")
    elif len(desc) > DESC_MAX:
        issue("meta_description_too_long", "notice",
              f"Meta description has {len(desc)} characters; it is usually cut after ~{DESC_MAX}.")
    elif len(desc) < DESC_MIN:
        issue("meta_description_too_short", "notice",
              f"Meta description has {len(desc)} characters; {DESC_MIN}-{DESC_MAX} is the usual range.")

    h1 = [h for h in p.headings["h1"] if h]
    if not p.headings["h1"]:
        issue("h1_missing", "warning", "No <h1> heading. Add one main heading that matches the page topic.")
    elif len(p.headings["h1"]) > 1:
        issue("h1_multiple", "notice", f"{len(p.headings['h1'])} <h1> headings; one clear main heading is simpler.")

    canonical = urljoin(base, p.canonicals[0]) if p.canonicals else None
    canonical_is_self = _same_url(canonical, final_url) if canonical else None
    if not p.canonicals:
        issue("canonical_missing", "notice", "No rel=canonical link. Add a self-referencing canonical URL.")
    elif len(set(p.canonicals)) > 1:
        issue("canonical_multiple", "warning", "More than one different rel=canonical link; search engines may ignore all of them.")
    elif not canonical_is_self:
        issue("canonical_points_elsewhere", "notice",
              f"Canonical points to another URL ({canonical}); this page is unlikely to be indexed on its own.")

    meta_robots = ", ".join(p.meta_robots)
    x_robots = headers.get("x-robots-tag", "")
    noindex = bool(re.search(r"\b(noindex|none)\b", f"{meta_robots} {x_robots}", re.I))
    if noindex:
        issue("noindex", "error", "The page asks search engines not to index it (meta robots or X-Robots-Tag). Ignore if intentional.")
    if robots_allows_googlebot is False:
        issue("blocked_by_robots_txt", "error", "robots.txt blocks Googlebot from this URL. Ignore if intentional.")

    https = urlparse(final_url).scheme == "https"
    if not https:
        issue("not_https", "warning", "The page is served over plain HTTP. Serve it over HTTPS.")
    mixed = [r for r in p.resources if r.lower().startswith("http://")] if https else []
    if mixed:
        issue("mixed_content", "warning", f"{len(mixed)} resources load over HTTP on an HTTPS page.")

    if redirects > 1:
        issue("redirect_chain", "notice", f"Reached after {redirects} redirects; link to the final URL directly.")
    if response_ms is not None and response_ms > SLOW_MS:
        issue("slow_response", "notice", f"HTML took {response_ms} ms to download (over {SLOW_MS} ms).")

    if not p.lang:
        issue("lang_missing", "notice", "The <html> tag has no lang attribute.")
    viewport = "viewport" in p.meta
    if not viewport:
        issue("viewport_missing", "warning", "No meta viewport tag; the page may not be mobile-friendly.")
    if not p.charset and "charset" not in headers.get("content-type", "").lower():
        issue("charset_missing", "notice", "No character encoding declared in a meta tag or the Content-Type header.")

    missing_alt = sum(1 for i in p.images if not i["hasAlt"])
    if missing_alt:
        issue("images_missing_alt", "notice", f"{missing_alt} of {len(p.images)} images have no alt attribute.")

    og = {k: p.meta.get(f"og:{k}") for k in ("title", "description", "image", "type", "url")}
    if not og["title"] or not og["image"]:
        issue("open_graph_incomplete", "notice", "og:title or og:image is missing; shared links show a poor preview.")

    types = jsonld_types(p.jsonld)
    if not types and not p.microdata:
        issue("structured_data_missing", "notice", "No schema.org structured data (JSON-LD or microdata) found.")

    if p.words < THIN_WORDS:
        issue("thin_content", "notice", f"Only {p.words} words of visible text (under {THIN_WORDS}).")

    internal_links, external, nofollow = [], 0, 0
    site = _host(final_url)
    for a in p.anchors:
        href = a["href"]
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
            continue
        absolute = urldefrag(urljoin(base, href))[0]
        if urlparse(absolute).scheme not in ("http", "https"):
            continue
        if "nofollow" in a["rel"].split():
            nofollow += 1
        if _host(absolute) == site:
            internal_links.append(absolute)
        else:
            external += 1

    counts = {s: sum(1 for i in issues if i["severity"] == s) for s in ("error", "warning", "notice")}
    score = max(0, 100 - sum(SEVERITY_PENALTY[s] * n for s, n in counts.items()))
    indexable = (status == 200 and not noindex and robots_allows_googlebot is not False
                 and canonical_is_self is not False)
    order = {"error": 0, "warning": 1, "notice": 2}
    issues.sort(key=lambda i: order[i["severity"]])

    record = {
        "url": url,
        "finalUrl": final_url,
        "statusCode": status,
        "score": score,
        "indexable": indexable,
        "errorCount": counts["error"],
        "warningCount": counts["warning"],
        "noticeCount": counts["notice"],
        "issueCodes": [i["code"] for i in issues],
        "issues": issues,
        "title": title[:500],
        "titleLength": len(title),
        "metaDescription": desc[:1000],
        "metaDescriptionLength": len(desc),
        "h1": h1[:10],
        "headingCounts": {k: len(v) for k, v in p.headings.items()},
        "canonical": canonical,
        "canonicalIsSelf": canonical_is_self,
        "metaRobots": meta_robots or None,
        "xRobotsTag": x_robots or None,
        "robotsTxtAllowsGooglebot": robots_allows_googlebot,
        "language": p.lang or None,
        "hreflang": [{"lang": h["lang"], "url": urljoin(base, h["url"])} for h in p.hreflang[:50]],
        "hasViewport": viewport,
        "openGraph": og,
        "twitterCard": p.meta.get("twitter:card"),
        "structuredDataTypes": types,
        "hasMicrodata": p.microdata,
        "wordCount": p.words,
        "images": {"total": len(p.images), "missingAlt": missing_alt,
                   "emptyAlt": sum(1 for i in p.images if i["emptyAlt"])},
        "links": {"internal": len(internal_links), "external": external, "nofollow": nofollow},
        "mixedContentCount": len(mixed),
        "hasFavicon": p.icons > 0,
        "redirectCount": redirects,
        "responseTimeMs": response_ms,
        "htmlBytes": len(html.encode("utf-8", errors="ignore")),
        "checkedAt": _now(),
    }
    return record, internal_links


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def _short(text, limit=160) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def error_record(url: str, message: str, status: Optional[int] = None) -> dict:
    return {"url": url, "statusCode": status, "error": message, "checkedAt": _now()}


# ---------------------------------------------------------------- robots.txt

class RobotsCache:
    """Um robots.txt por origem. 4xx = tudo liberado; falha ou 5xx = desconhecido (None)."""

    def __init__(self, client: Any, timeout: int):
        self.client, self.timeout = client, timeout
        self._cache: dict = {}
        self._locks: dict = {}

    async def _get(self, url: str):
        p = urlparse(url)
        origin = f"{p.scheme}://{p.netloc}"
        if origin in self._cache:
            return self._cache[origin]
        lock = self._locks.setdefault(origin, asyncio.Lock())
        async with lock:
            if origin in self._cache:
                return self._cache[origin]
            parser = None
            try:
                resp = await asyncio.wait_for(self.client.get(origin + "/robots.txt", follow_redirects=True),
                                              self.timeout)
                if resp.status_code < 400:
                    parser = RobotFileParser()
                    parser.parse(resp.text.splitlines())
                elif resp.status_code < 500:
                    parser = RobotFileParser()
                    parser.parse([])
            except Exception:
                parser = None
            self._cache[origin] = parser
            return parser

    async def allows(self, url: str, agent: str) -> Optional[bool]:
        parser = await self._get(url)
        return None if parser is None else parser.can_fetch(agent, url)


# ---------------------------------------------------------------- busca

async def analyze_url(url: str, client: Any, params: dict, robots: Optional[RobotsCache] = None) -> tuple:
    started = time.monotonic()
    try:
        resp = await asyncio.wait_for(client.get(url, follow_redirects=True), params["requestTimeoutSecs"])
    except asyncio.TimeoutError:
        return error_record(url, "Timed out while downloading the page; not charged."), []
    except Exception as exc:  # DNS, TLS, conexão recusada, redirecionamentos demais
        return error_record(url, f"Connection failed ({type(exc).__name__}: {_short(exc)}); not charged."), []
    elapsed = int((time.monotonic() - started) * 1000)
    status = resp.status_code
    if status >= 400:
        return error_record(url, f"The page answered HTTP {status}; not charged.", status), []
    ctype = resp.headers.get("content-type", "")
    if ctype and "html" not in ctype.lower():
        return error_record(url, f"The URL is not an HTML page ({ctype}); not charged.", status), []
    html = resp.content[:MAX_HTML_BYTES].decode(getattr(resp, "encoding", None) or "utf-8", errors="replace")
    final_url = str(getattr(resp, "url", url))
    google_ok = await robots.allows(final_url, "Googlebot") if robots else None
    return audit_page(url, final_url, status, dict(resp.headers.items()), html,
                      redirects=len(getattr(resp, "history", []) or []), response_ms=elapsed,
                      robots_allows_googlebot=google_ok)


def crawlable(url: str) -> bool:
    return not SKIP_EXTENSIONS.search(urlparse(url).path or "")


async def fetch_records(params: dict, client: Any, log: Callable = print) -> AsyncIterator[dict]:
    """Audita as páginas em paralelo e devolve um registro por página, na ordem de conclusão.

    Com crawl=False audita só as URLs informadas. Com crawl=True segue links internos de cada
    URL inicial (mesmo domínio), até maxPagesPerSite por site e maxResults no total.
    """
    robots = RobotsCache(client, params["requestTimeoutSecs"])
    queue: asyncio.Queue = asyncio.Queue()
    out: asyncio.Queue = asyncio.Queue()
    seen: set = set()
    per_site: dict = {}
    scheduled = 0
    skipped_robots = 0

    def schedule(url: str, site: str, depth: int) -> bool:
        nonlocal scheduled
        if url in seen or scheduled >= params["maxResults"]:
            return False
        if params["crawl"] and per_site.get(site, 0) >= params["maxPagesPerSite"]:
            return False
        seen.add(url)
        per_site[site] = per_site.get(site, 0) + 1
        scheduled += 1
        queue.put_nowait((url, site, depth))
        return True

    skipped_start = 0
    for u in params["startUrls"]:
        if not schedule(u, _host(u), 0):
            skipped_start += 1
    if skipped_start:
        log(f"{skipped_start} start URLs beyond maxResults were skipped.")

    async def worker():
        nonlocal skipped_robots
        while True:
            url, site, depth = await queue.get()
            try:
                record, links = await analyze_url(url, client, params, robots)
                if not record.get("error"):
                    record["site"], record["depth"] = site, depth
                await out.put(record)
                if params["crawl"] and not record.get("error"):
                    for link in links:
                        if link in seen or _host(link) != site or not crawlable(link):
                            continue
                        if params["respectRobotsTxt"] and await robots.allows(link, USER_AGENT_TOKEN) is False:
                            seen.add(link)
                            skipped_robots += 1
                            continue
                        schedule(link, site, depth + 1)
            except Exception as exc:  # nunca derrubar a execução por uma página
                await out.put(error_record(url, f"Unexpected error ({type(exc).__name__}: {_short(exc)}); not charged."))
            finally:
                queue.task_done()

    workers = [asyncio.ensure_future(worker()) for _ in range(params["maxConcurrency"])]
    done = asyncio.ensure_future(queue.join())
    try:
        while True:
            getter = asyncio.ensure_future(out.get())
            finished, _ = await asyncio.wait({getter, done}, return_when=asyncio.FIRST_COMPLETED)
            if getter in finished:
                yield getter.result()
                continue
            getter.cancel()
            while not out.empty():
                yield out.get_nowait()
            break
    finally:
        done.cancel()
        for w in workers:
            w.cancel()
        if skipped_robots:
            log(f"{skipped_robots} internal links were skipped because robots.txt disallows them.")

"""Núcleo do Tech Stack Detector (sem dependência da Apify, testável offline).

Baixa a página de cada site uma vez (sem navegador, sem proxy) e compara
cabeçalhos, cookies, metatags, scripts, links e HTML com as assinaturas de
signatures.py. Não coleta e-mails, telefones nem qualquer dado pessoal.
"""
import asyncio
import datetime as dt
import re
from html.parser import HTMLParser
from typing import Any, AsyncIterator, Callable, Optional
from urllib.parse import urlparse

from .signatures import SIGNATURES

MAX_HTML_BYTES = 3 * 1024 * 1024
EVIDENCE_MAX = 120
STRONG_SOURCES = {"header", "cookie", "meta", "script", "link"}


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
        raise InputError("Add at least one website or domain to startUrls.")
    max_results = int(raw.get("maxResults", 100))
    if not 1 <= max_results <= 100_000:
        raise InputError("maxResults must be between 1 and 100,000.")
    concurrency = int(raw.get("maxConcurrency", 5))
    if not 1 <= concurrency <= 20:
        raise InputError("maxConcurrency must be between 1 and 20.")
    timeout = int(raw.get("requestTimeoutSecs", 20))
    if not 5 <= timeout <= 120:
        raise InputError("requestTimeoutSecs must be between 5 and 120.")
    known = {s["category"] for s in SIGNATURES.values()}
    cats = [c for c in (raw.get("categories") or []) if c]
    unknown = [c for c in cats if c not in known]
    if unknown:
        raise InputError(f"Unknown categories: {', '.join(unknown)}. Valid: {', '.join(sorted(known))}.")
    return {
        "startUrls": urls,
        "maxResults": max_results,
        "maxConcurrency": concurrency,
        "requestTimeoutSecs": timeout,
        "categories": set(cats),
        "includeEvidence": bool(raw.get("includeEvidence", True)),
    }


# ---------------------------------------------------------------- HTML

class _TagCollector(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.scripts, self.links, self.meta = [], [], {}
        self.title, self.lang, self._in_title = "", "", False

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "script" and a.get("src"):
            self.scripts.append(a["src"])
        elif tag == "link" and a.get("href"):
            self.links.append(a["href"])
        elif tag == "meta":
            key = (a.get("name") or a.get("property") or "").lower()
            if key and "content" in a:
                self.meta.setdefault(key, a["content"])
        elif tag == "html" and a.get("lang"):
            self.lang = a["lang"]
        elif tag == "title" and not self.title:
            self._in_title = True

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data


def parse_page(html: str) -> dict:
    parser = _TagCollector()
    try:
        parser.feed(html)
        parser.close()
    except Exception:  # HTML quebrado: fica com o que deu para ler
        pass
    return {"scripts": parser.scripts, "links": parser.links, "meta": parser.meta,
            "title": " ".join(parser.title.split())[:300], "lang": parser.lang}


def cookie_names(set_cookie_values) -> list:
    names = []
    for value in set_cookie_values or []:
        name = value.split("=", 1)[0].strip()
        if name:
            names.append(name)
    return names


# ---------------------------------------------------------------- detecção

_COMPILED: dict = {}


def _rx(pattern: str):
    if pattern not in _COMPILED:
        _COMPILED[pattern] = re.compile(pattern, re.I)
    return _COMPILED[pattern]


def _short(text: str) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= EVIDENCE_MAX else text[:EVIDENCE_MAX - 1] + "…"


def _version(match) -> Optional[str]:
    try:
        v = match.group("version")
    except IndexError:
        return None
    return v or None


def detect(headers: dict, cookies: list, html: str, page: Optional[dict] = None) -> list:
    """Devolve as tecnologias encontradas, já com as implicações resolvidas."""
    headers = {k.lower(): str(v) for k, v in (headers or {}).items()}
    page = page or parse_page(html or "")
    found: dict = {}

    def hit(name, source, evidence, version=None):
        t = found.setdefault(name, {"version": None, "sources": set(), "evidence": []})
        t["sources"].add(source)
        if version and not t["version"]:
            t["version"] = version
        if len(t["evidence"]) < 3:
            t["evidence"].append(_short(evidence))

    for name, sig in SIGNATURES.items():
        for header, pattern in (sig.get("headers") or {}).items():
            if header in headers:
                m = _rx(pattern).search(headers[header])
                if m:
                    hit(name, "header", f"{header}: {headers[header]}", _version(m))
        for pattern in sig.get("cookies") or []:
            for c in cookies:
                if _rx(pattern).search(c):
                    hit(name, "cookie", f"cookie {c}")
                    break
        for key, pattern in (sig.get("meta") or {}).items():
            if key in page["meta"]:
                m = _rx(pattern).search(page["meta"][key])
                if m:
                    hit(name, "meta", f'meta {key}="{page["meta"][key]}"', _version(m))
        for kind, values in (("script", page["scripts"]), ("link", page["links"])):
            for pattern in sig.get(kind + "s") or []:
                for value in values:
                    m = _rx(pattern).search(value)
                    if m:
                        hit(name, kind, f"{kind} {value}", _version(m))
                        break
        for pattern in sig.get("html") or []:
            m = _rx(pattern).search(html or "")
            if m:
                hit(name, "html", f"html …{m.group(0)}…", _version(m))

    # implicações (ex.: Next.js → React), em cadeia
    queue = list(found)
    while queue:
        name = queue.pop()
        for implied in SIGNATURES.get(name, {}).get("implies", []):
            if implied not in found:
                found[implied] = {"version": None, "sources": {"implied"}, "evidence": [f"implied by {name}"]}
                queue.append(implied)

    out = []
    for name, t in found.items():
        sig = SIGNATURES[name]
        if t["sources"] & STRONG_SOURCES or len(t["evidence"]) > 1:
            confidence = "high"
        elif t["sources"] == {"implied"}:
            confidence = "implied"
        else:
            confidence = "medium"
        out.append({"name": name, "category": sig["category"], "version": t["version"],
                    "confidence": confidence, "website": sig["website"], "evidence": t["evidence"]})
    order = {"high": 0, "medium": 1, "implied": 2}
    out.sort(key=lambda t: (t["category"], order[t["confidence"]], t["name"]))
    return out


def build_record(url: str, final_url: str, status: int, headers: dict, cookies: list, html: str,
                 categories=frozenset(), include_evidence=True) -> dict:
    page = parse_page(html)
    techs = detect(headers, cookies, html, page)
    if categories:
        techs = [t for t in techs if t["category"] in categories]
    if not include_evidence:
        for t in techs:
            t.pop("evidence", None)
    by_cat: dict = {}
    for t in techs:
        by_cat.setdefault(t["category"], []).append(t["name"])
    return {
        "url": url,
        "finalUrl": final_url,
        "domain": urlparse(final_url).hostname or "",
        "statusCode": status,
        "title": page["title"],
        "language": page["lang"],
        "technologyCount": len(techs),
        "technologyNames": [t["name"] for t in techs],
        "technologiesByCategory": by_cat,
        "technologies": techs,
        "checkedAt": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
    }


def error_record(url: str, message: str, status: Optional[int] = None) -> dict:
    return {"url": url, "statusCode": status, "error": message,
            "checkedAt": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()}


# ---------------------------------------------------------------- busca

def _set_cookies(resp) -> list:
    h = resp.headers
    if hasattr(h, "get_list"):
        return h.get_list("set-cookie")
    value = h.get("set-cookie")
    return [value] if value else []


async def analyze_url(url: str, client: Any, params: dict) -> dict:
    try:
        resp = await asyncio.wait_for(client.get(url, follow_redirects=True), params["requestTimeoutSecs"])
    except asyncio.TimeoutError:
        return error_record(url, "Timed out while downloading the page; not charged.")
    except Exception as exc:  # DNS, TLS, conexão recusada
        return error_record(url, f"Connection failed ({type(exc).__name__}: {_short(exc)}); not charged.")
    status = resp.status_code
    if status >= 400:
        return error_record(url, f"The site answered HTTP {status}; not charged.", status)
    ctype = resp.headers.get("content-type", "")
    if ctype and "html" not in ctype.lower() and "xml" not in ctype.lower():
        return error_record(url, f"The URL is not an HTML page ({ctype}); not charged.", status)
    html = resp.content[:MAX_HTML_BYTES].decode(getattr(resp, "encoding", None) or "utf-8", errors="replace")
    headers = {k: v for k, v in resp.headers.items()}
    return build_record(url, str(getattr(resp, "url", url)), status, headers, _set_cookies(resp), html,
                        params["categories"], params["includeEvidence"])


async def fetch_records(params: dict, client: Any, log: Callable = print) -> AsyncIterator[dict]:
    """Analisa os sites em paralelo e devolve um registro por site, na ordem de conclusão."""
    urls = params["startUrls"][: params["maxResults"]]
    if len(params["startUrls"]) > len(urls):
        log(f"{len(params['startUrls']) - len(urls)} sites beyond maxResults were skipped.")
    sem = asyncio.Semaphore(params["maxConcurrency"])

    async def one(u):
        async with sem:
            return await analyze_url(u, client, params)

    tasks = [asyncio.ensure_future(one(u)) for u in urls]
    try:
        for fut in asyncio.as_completed(tasks):
            yield await fut
    finally:
        for t in tasks:
            t.cancel()

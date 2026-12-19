"""Núcleo do Sitemap URL Extractor (sem dependência da Apify, testável offline).

Descobre sitemaps pelo robots.txt e por caminhos padrão, segue índices de
sitemap e arquivos .gz, e devolve uma linha por URL com metadados.
"""
import datetime as dt
import gzip
import io
import re
import zlib
from typing import Any, AsyncIterator, Iterable, Optional
from urllib.parse import urljoin, urlparse

from defusedxml import ElementTree as ET
from defusedxml.common import DefusedXmlException

MAX_SITEMAP_BYTES = 50 * 1024 * 1024        # limite do protocolo sitemaps.org (descompactado)
DEFAULT_PATHS = ("/sitemap.xml", "/sitemap_index.xml", "/wp-sitemap.xml", "/sitemap-index.xml")
NS_RE = re.compile(r"^\{[^}]*\}")


class InputError(ValueError):
    pass


def _local(tag: str) -> str:
    return NS_RE.sub("", tag)


def _compile(patterns) -> list:
    out = []
    for p in patterns or []:
        try:
            out.append(re.compile(p))
        except re.error as exc:
            raise InputError(f"Padrão inválido {p!r}: {exc}") from exc
    return out


def _parse_date(value: Optional[str]) -> Optional[dt.date]:
    """Datas W3C dos sitemaps: AAAA-MM-DD, com hora e fuso (convertida para UTC), AAAA-MM ou AAAA."""
    if not value:
        return None
    v = value.strip()
    for candidate in (v, v.replace("Z", "+00:00")):
        try:
            d = dt.datetime.fromisoformat(candidate)
            if d.tzinfo is not None:
                d = d.astimezone(dt.timezone.utc)
            return d.date()
        except ValueError:
            pass
    for fmt in ("%Y-%m-%d", "%Y-%m", "%Y"):
        try:
            return dt.datetime.strptime(v[:10] if fmt == "%Y-%m-%d" else v, fmt).date()
        except ValueError:
            pass
    return None


def validate_input(raw: dict) -> dict:
    start = [u.get("url") if isinstance(u, dict) else u for u in (raw.get("startUrls") or [])]
    start = [u.strip() for u in start if u and u.strip()]
    if not start:
        raise InputError("Informe ao menos uma URL em startUrls (site ou sitemap).")
    for u in start:
        if urlparse(u if "://" in u else "https://" + u).scheme not in ("http", "https"):
            raise InputError(f"URL inválida: {u}")
    max_results = int(raw.get("maxResults", 1000))
    if not 1 <= max_results <= 1_000_000:
        raise InputError("maxResults deve estar entre 1 e 1.000.000.")
    max_sitemaps = int(raw.get("maxSitemaps", 200))
    if not 1 <= max_sitemaps <= 5000:
        raise InputError("maxSitemaps deve estar entre 1 e 5.000.")
    modified_after = raw.get("modifiedAfter")
    if modified_after and not _parse_date(modified_after):
        raise InputError("modifiedAfter deve estar no formato AAAA-MM-DD.")
    return {
        "startUrls": [u if "://" in u else "https://" + u for u in start],
        "maxResults": max_results,
        "maxSitemaps": max_sitemaps,
        "include": _compile(raw.get("includePatterns")),
        "exclude": _compile(raw.get("excludePatterns")),
        "modifiedAfter": _parse_date(modified_after),
        "onlyNew": bool(raw.get("onlyNew", False)),
    }


def looks_like_sitemap(url: str) -> bool:
    path = urlparse(url).path.lower()
    if path.endswith("robots.txt"):
        return False
    return path.endswith((".xml", ".xml.gz", ".gz", ".txt")) or "sitemap" in path


def sitemaps_from_robots(text: str, base: str) -> list:
    out = []
    for line in text.splitlines():
        m = re.match(r"\s*sitemap\s*:\s*(\S+)", line, re.I)
        if m:
            out.append(urljoin(base, m.group(1)))
    return list(dict.fromkeys(out))


def decode_body(content: bytes, url: str) -> bytes:
    if content[:2] == b"\x1f\x8b" or url.lower().endswith(".gz"):
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(content)) as g:
                data = g.read(MAX_SITEMAP_BYTES + 1)
        except (OSError, EOFError, zlib.error):
            if content[:2] == b"\x1f\x8b":
                raise ValueError("arquivo gzip corrompido ou truncado")
            data = content  # .gz já descompactado pelo servidor (Content-Encoding)
    else:
        data = content
    if len(data) > MAX_SITEMAP_BYTES:
        raise ValueError("sitemap acima de 50 MB")
    return data


def _entry(url: str) -> dict:
    return {"url": url, "lastmod": None, "changefreq": None, "priority": None,
            "alternates": [], "imageCount": 0}


def parse_sitemap(xml: bytes, base: str = "") -> tuple:
    """Retorna (sitemaps_filhos, entradas_de_url).

    Aceita XML (urlset/sitemapindex, com ou sem namespace) e sitemap em texto
    puro (uma URL por linha, previsto no protocolo). Levanta ValueError para
    corpo vazio, página HTML ou formato desconhecido.
    """
    xml = xml.lstrip(b"\xef\xbb\xbf \t\r\n")
    if not xml:
        raise ValueError("sitemap vazio")
    if not xml.startswith(b"<"):
        lines = (ln.strip() for ln in xml.decode("utf-8", "replace").splitlines())
        entries = [_entry(ln) for ln in lines if ln.startswith(("http://", "https://"))]
        if not entries:
            raise ValueError("não é sitemap: nem XML nem lista de URLs")
        return [], entries
    try:
        root = ET.fromstring(xml)
    except DefusedXmlException as exc:
        raise ValueError(f"XML recusado por segurança: {exc}") from exc
    kind = _local(root.tag).lower()
    children, entries = [], []
    if kind == "sitemapindex":
        for sm in root:
            loc = next((c.text.strip() for c in sm if _local(c.tag) == "loc" and c.text), None)
            if loc:
                children.append(urljoin(base, loc))
    elif kind == "urlset":
        for u in root:
            if _local(u.tag) != "url":
                continue
            rec = _entry(None)
            for c in u:
                name = _local(c.tag)
                if name == "loc" and c.text and c.text.strip():
                    rec["url"] = urljoin(base, c.text.strip())
                elif name == "lastmod" and c.text:
                    rec["lastmod"] = c.text.strip()
                elif name == "changefreq" and c.text:
                    rec["changefreq"] = c.text.strip()
                elif name == "priority" and c.text:
                    try:
                        value = float(c.text)
                        rec["priority"] = value if 0.0 <= value <= 1.0 else None
                    except ValueError:
                        pass
                elif name == "link" and c.get("rel") == "alternate" and c.get("href"):
                    rec["alternates"].append({"hreflang": c.get("hreflang"), "url": c.get("href")})
                elif name == "image":
                    rec["imageCount"] += 1
            if rec["url"]:
                entries.append(rec)
    elif kind == "html":
        raise ValueError("página HTML, não sitemap")
    else:
        raise ValueError(f"elemento raiz não suportado <{kind}>")
    return children, entries


def keep(rec: dict, params: dict) -> bool:
    url = rec["url"]
    if params["include"] and not any(p.search(url) for p in params["include"]):
        return False
    if any(p.search(url) for p in params["exclude"]):
        return False
    if params["modifiedAfter"]:
        d = _parse_date(rec.get("lastmod"))
        if not d or d < params["modifiedAfter"]:
            return False
    return True


async def _get(client: Any, url: str):
    try:
        r = await client.get(url, follow_redirects=True)
        return r.status_code, r.content
    except Exception as exc:  # rede: registra e segue
        return None, str(exc).encode()


async def discover(client: Any, start: str) -> list:
    if looks_like_sitemap(start):
        return [start]
    p = urlparse(start)
    base = f"{p.scheme}://{p.netloc}"
    status, body = await _get(client, base + "/robots.txt")
    found = sitemaps_from_robots(body.decode("utf-8", "ignore"), base) if status == 200 else []
    if found:
        return found
    for path in DEFAULT_PATHS:
        status, body = await _get(client, base + path)
        if status != 200:
            continue
        try:  # descarta "soft 404": página HTML servida com status 200
            parse_sitemap(decode_body(body, base + path), base + path)
        except Exception:
            continue
        return [base + path]
    return []


async def fetch_records(params: dict, client: Any, seen: Optional[Iterable[str]] = None,
                        log=print) -> AsyncIterator[dict]:
    seen = set(seen or ())
    emitted = set()
    for start in params["startUrls"]:
        site = urlparse(start).netloc
        queue = await discover(client, start)
        if not queue:
            log(f"Nenhum sitemap encontrado para {start}")
            yield {"site": site, "url": None, "error": "no_sitemap_found", "sitemapUrl": None}
            continue
        visited = set()
        while queue:
            sm_url = queue.pop(0)
            if sm_url in visited:
                continue
            if len(visited) >= params["maxSitemaps"]:
                log(f"Limite de {params['maxSitemaps']} sitemaps atingido em {site}")
                break
            visited.add(sm_url)
            status, body = await _get(client, sm_url)
            if status != 200:
                log(f"Falha ao baixar {sm_url}: {status}")
                continue
            try:
                children, entries = parse_sitemap(decode_body(body, sm_url), sm_url)
            except Exception as exc:
                log(f"Sitemap inválido {sm_url}: {exc}")
                continue
            queue.extend(c for c in children if c not in visited)
            for rec in entries:
                if rec["url"] in emitted or not keep(rec, params):
                    continue
                if params["onlyNew"] and rec["url"] in seen:
                    continue
                emitted.add(rec["url"])
                yield {"site": site, "sitemapUrl": sm_url, **rec}

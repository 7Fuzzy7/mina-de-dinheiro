"""Fontes extras de URLs: link de CSV/TXT/Google Sheet público e páginas web.

Sem login, navegador ou proxy: um GET por fonte, com o mesmo bloqueio de endereços
internos dos downloads. Ler uma fonte não é cobrado; quem cobra é o arquivo baixado.
Uma fonte que falha vira uma linha 'source-failed' no dataset, também sem cobrança.
"""
import asyncio
import csv
import io
import posixpath
import re
from html.parser import HTMLParser
from typing import Any, Awaitable, Callable, Optional
from urllib.parse import parse_qs, urljoin, urlparse

from .core import (_EXT_TYPES, BlockedAddress, InputError, Rejected, Resolver, _RetryableStatus, _base_record,
                   _download_once, _ext_of, _fail, _short, is_html, normalize_url, system_resolver)

SOURCE_MAX_MB = 10
_URL_CELL = re.compile(r"^(https?://|//|www\.)\S+$", re.I)
_SHEET = re.compile(r"^/spreadsheets/d/(e/)?([A-Za-z0-9_\-]+)")
_TEXT_EXTS = _EXT_TYPES["text"]
_FILE_EXTS = set().union(*_EXT_TYPES.values())
_LAZY_ATTRS = ("src", "data-src", "data-lazy-src", "data-original", "data-lazy", "data-url")
_SRCSET_ATTRS = ("srcset", "data-srcset", "data-lazy-srcset")
_META_IMAGES = {"og:image", "og:image:url", "og:image:secure_url", "twitter:image", "twitter:image:src"}


# ---------------------------------------------------------------- Google Sheets e CSV

def sheet_export_url(url: str) -> str:
    """Link de Google Sheet (editar, compartilhar ou publicado) vira o link de exportação em CSV."""
    p = urlparse(url)
    if (p.hostname or "").lower() != "docs.google.com":
        return url
    m = _SHEET.match(p.path)
    if not m:
        return url
    query = parse_qs(p.query)
    gid = (query.get("gid") or [None])[0]
    if not gid:
        fm = re.search(r"gid=(\d+)", p.fragment or "")
        gid = fm.group(1) if fm else None
    if m.group(1):  # publicado na web: /d/e/<id>/pubhtml ou /pub
        out = f"https://docs.google.com/spreadsheets/d/e/{m.group(2)}/pub?output=csv"
    else:
        out = f"https://docs.google.com/spreadsheets/d/{m.group(2)}/export?format=csv"
    return out + (f"&gid={gid}" if gid else "")


def _looks_like_url(cell: str) -> bool:
    return bool(_URL_CELL.match(cell.strip()))


def _rows(text: str) -> list:
    text = text.lstrip("\ufeff")
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    return [r for r in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in r)]


def parse_url_list(text: str, columns: list, name_column: str = "", max_rows: int = 100_000) -> list:
    """Linhas de um CSV, TSV ou TXT viram alvos {url, fileName, sourceItem}.

    Sem colunas: toda célula que parece URL é usada, e a 1ª linha é cabeçalho se não tiver URL.
    Com colunas (ou coluna de nome): a 1ª linha é o cabeçalho, comparado sem diferenciar maiúsculas.
    """
    rows = _rows(text)
    if not rows:
        return []
    header = None
    if columns or name_column:
        header = [h.strip().lower() for h in rows[0]]
        rows = rows[1:]
        missing = [c for c in list(columns) + ([name_column] if name_column else [])
                   if c.strip().lower() not in header]
        if missing:
            raise InputError(f"column '{missing[0]}' not found; the header has: "
                             f"{_short(', '.join(h for h in header if h), 200)}")
    elif not any(_looks_like_url(c) for c in rows[0]):
        rows = rows[1:]  # cabeçalho
    idx = [header.index(c.strip().lower()) for c in columns] if columns else None
    name_idx = header.index(name_column.strip().lower()) if name_column else None
    out = []
    for n, row in enumerate(rows[:max_rows]):
        cells = [row[i] for i in idx if i < len(row)] if idx is not None else row
        urls = [c.strip() for c in cells if c.strip() and (idx is not None or _looks_like_url(c))]
        name = row[name_idx].strip() if name_idx is not None and name_idx < len(row) else ""
        for k, u in enumerate(urls):
            fname = (name if len(urls) == 1 else f"{name}_{k + 1}") if name else None
            out.append({"url": u, "fileName": fname, "sourceItem": n})
    return out


# ---------------------------------------------------------------- páginas web

def parse_srcset(value: str) -> list:
    """Candidatos (url, descritor) de um srcset, aceitando vírgulas dentro da URL."""
    out, i, n, s = [], 0, len(value or ""), value or ""
    while i < n:
        while i < n and (s[i].isspace() or s[i] == ","):
            i += 1
        j = i
        while j < n and not s[j].isspace():
            j += 1
        url, i = s[i:j], j
        if not url:
            break
        if url.endswith(","):
            url, desc = url.rstrip(","), ""
        else:
            k = s.find(",", i)
            k = n if k == -1 else k
            desc, i = s[i:k].strip(), k + 1
        out.append((url, desc))
    return out


def _largest(srcset: str) -> Optional[str]:
    best, best_size = None, -1.0
    for url, desc in parse_srcset(srcset):
        m = re.fullmatch(r"(\d+(?:\.\d+)?)([wx])", desc or "")
        size = float(m.group(1)) if m else 1.0
        if size > best_size:
            best, best_size = url, size
    return best


class _PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.base: Optional[str] = None
        self.found: list = []  # (url, kind) kind = 'image' | 'media' | 'link'
        self._media = 0

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "base" and a.get("href") and self.base is None:
            self.base = a["href"]
        elif tag == "img":
            big = next((_largest(a[k]) for k in _SRCSET_ATTRS if a.get(k)), None)
            src = big or next((a[k] for k in _LAZY_ATTRS[1:] if a.get(k)), None) or a.get("src")
            if src:  # a maior versão do srcset; senão o lazy-load; senão o src
                self.found.append((src, "image"))
        elif tag == "source":
            big = next((_largest(a[k]) for k in _SRCSET_ATTRS if a.get(k)), None)
            if big:
                self.found.append((big, "image"))
            if a.get("src"):
                self.found.append((a["src"], "media" if self._media else "link"))
        elif tag in ("video", "audio"):
            self._media += 1
            if a.get("src"):
                self.found.append((a["src"], "media"))
            if tag == "video" and a.get("poster"):
                self.found.append((a["poster"], "image"))
        elif tag == "meta":
            key = (a.get("property") or a.get("name") or "").lower()
            if key in _META_IMAGES and a.get("content"):
                self.found.append((a["content"], "image"))
        elif tag == "link" and "image_src" in a.get("rel", "").lower() and a.get("href"):
            self.found.append((a["href"], "image"))
        elif tag == "a" and a.get("href"):
            self.found.append((a["href"], "link"))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag in ("video", "audio"):
            self._media -= 1

    def handle_endtag(self, tag):
        if tag in ("video", "audio") and self._media:
            self._media -= 1


def _link_kind(url: str) -> Optional[str]:
    ext = _ext_of(posixpath.basename(urlparse(url).path))
    for kind, exts in _EXT_TYPES.items():
        if ext in exts:
            return kind
    return None


def extract_page_files(html: str, page_url: str, linked_files: bool = True, file_types: Optional[list] = None,
                       limit: int = 200) -> list:
    """URLs de arquivos numa página: imagens (img, srcset, lazy-load, og:image), vídeo e áudio
    e, com linked_files, links <a> para arquivos com extensão conhecida (PDF, ZIP, DOCX...).
    Arquivos de texto (TXT, JSON, XML) só entram se 'text' estiver em file_types."""
    parser = _PageParser()
    try:
        parser.feed(html)
        parser.close()
    except Exception:  # HTML quebrado: fica com o que já foi lido
        pass
    base = urljoin(page_url, parser.base) if parser.base else page_url
    types = set(file_types or [])
    out, seen = [], set()
    for raw, kind in parser.found:
        raw = raw.strip()
        if not raw or raw.lower().startswith(("data:", "javascript:", "blob:", "mailto:", "tel:", "#")):
            continue
        url = urljoin(base, raw).split("#")[0]
        if urlparse(url).scheme not in ("http", "https"):
            continue
        if kind == "link":
            if not linked_files:
                continue
            fk = _link_kind(url)
            if fk is None or (fk == "text" and "text" not in types):
                continue
        elif kind == "media":
            fk = _link_kind(url) or "video"
        else:
            fk = "image"
        if types and fk not in types:
            continue
        if url not in seen:
            seen.add(url)
            out.append(url)
        if len(out) >= limit:
            break
    return out


# ---------------------------------------------------------------- busca das fontes

def _decode(content: bytes, content_type: str) -> str:
    m = re.search(r"charset=([\w\-]+)", content_type or "", re.I)
    for enc in ([m.group(1)] if m else []) + ["utf-8"]:
        try:
            return content.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return content.decode("utf-8", errors="replace")


async def fetch_source(url: str, client: Any, params: dict, resolver: Resolver = system_resolver,
                       sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> dict:
    """Um GET com redirecionamentos, bloqueio de endereços internos e até SOURCE_MAX_MB."""
    opts = {"maxFileSizeMb": SOURCE_MAX_MB, "allowHtml": True}
    last = ""
    for attempt in range(params["maxRetries"] + 1):
        try:
            got = await asyncio.wait_for(_download_once(url, client, opts, resolver), params["requestTimeoutSecs"])
            got["text"] = _decode(got["content"], got.get("contentType") or "")
            got["contentTypeHeader"] = got.get("contentType") or ""
            return got
        except (BlockedAddress, Rejected):
            raise
        except _RetryableStatus as exc:
            last = f"HTTP {exc.status}"
        except asyncio.TimeoutError:
            last = f"Timed out after {params['requestTimeoutSecs']} s"
        except Exception as exc:
            last = f"{type(exc).__name__}: {_short(exc)}"
        if attempt < params["maxRetries"]:
            await sleep(min(2 ** attempt, 8))
    raise ConnectionError(last)


def _source_failed(url: str, kind: str, message: str) -> dict:
    rec = _base_record({"url": url, "sourceItem": None, "sourceUrl": url}, -1)
    rec["sourceType"] = kind
    return _fail(rec, "source-failed", message)


async def collect_source_targets(params: dict, client: Any, log: Callable = print,
                                 resolver: Resolver = system_resolver,
                                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> tuple:
    """Lê listas e páginas. Devolve (alvos, linhas de fonte que falharam)."""
    targets, failed = [], []
    for raw in params.get("listUrls", []):
        try:
            url = normalize_url(raw)
        except InputError as exc:
            failed.append(_source_failed(str(raw), "list", f"Invalid list URL: {exc}"))
            continue
        fetch_url = sheet_export_url(url)
        try:
            got = await fetch_source(fetch_url, client, params, resolver, sleep)
            if is_html(got["contentTypeHeader"], got["content"][:512]):
                raise Rejected("The link returned a web page, not a CSV or text file. For Google Sheets, share "
                               "it as 'Anyone with the link can view' or use File > Share > Publish to web")
            found = parse_url_list(got["text"], params.get("listUrlColumns", []),
                                   params.get("listFileNameColumn", ""), params["maxDatasetItems"])
        except InputError as exc:
            failed.append(_source_failed(url, "list", f"Could not read the list: {exc}"))
            continue
        except Exception as exc:
            failed.append(_source_failed(url, "list", f"Could not read the list ({_short(exc)})"))
            continue
        for t in found:
            t["sourceUrl"] = url
        log(f"List {url}: {len(found)} file URLs.")
        targets.extend(found)
    for raw in params.get("pageUrls", []):
        try:
            url = normalize_url(raw)
        except InputError as exc:
            failed.append(_source_failed(str(raw), "page", f"Invalid page URL: {exc}"))
            continue
        try:
            got = await fetch_source(url, client, params, resolver, sleep)
        except Rejected as exc:
            if "larger than" in str(exc) or "above" in str(exc):  # é um arquivo grande, não uma página
                targets.append({"url": url, "fileName": None, "sourceItem": None, "sourceUrl": url})
                continue
            failed.append(_source_failed(url, "page", f"Could not open the page ({exc})"))
            continue
        except Exception as exc:
            failed.append(_source_failed(url, "page", f"Could not open the page ({_short(exc)})"))
            continue
        if not is_html(got["contentTypeHeader"], got["content"][:512]):
            # o link já é um arquivo: baixa como arquivo
            targets.append({"url": url, "fileName": None, "sourceItem": None, "sourceUrl": url})
            continue
        found = extract_page_files(got["text"], got["finalUrl"], params.get("pageLinkedFiles", True),
                                   params.get("fileTypes"), params.get("maxFilesPerPage", 200))
        log(f"Page {url}: {len(found)} file URLs.")
        if not found:
            failed.append(_source_failed(url, "page", "No images or file links found on the page (pages that "
                                         "build their content with JavaScript are not supported)"))
        targets.extend({"url": u, "fileName": None, "sourceItem": None, "sourceUrl": url} for u in found)
    return targets, failed

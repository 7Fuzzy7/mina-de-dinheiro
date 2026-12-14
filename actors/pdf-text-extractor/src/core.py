"""Núcleo do PDF Text Extractor (sem dependência da Apify, testável offline).

Baixa cada PDF uma vez (sem navegador, sem proxy, sem OCR), confere que é PDF
pelos bytes iniciais, extrai o texto com pypdf e devolve texto limpo, texto por
página e metadados do documento. O campo de autor do PDF não é devolvido, para
não carregar nome de pessoa. PDFs sem camada de texto (escaneados), protegidos
por senha, grandes demais ou inválidos voltam com o erro e não são cobrados.
"""
import asyncio
import datetime as dt
import hashlib
import io
import re
from typing import Any, AsyncIterator, Callable, Optional
from urllib.parse import unquote, urlparse

from pypdf import PdfReader
from pypdf.errors import PdfReadError

MIN_TEXT_CHARS_PER_PAGE = 20   # abaixo disso, a página é tratada como sem texto
DEFAULT_MAX_MB = 50
METADATA_FIELDS = {          # /Author fica de fora de propósito (pode ser nome de pessoa)
    "/Title": "title",
    "/Subject": "subject",
    "/Keywords": "keywords",
    "/Creator": "creator",
    "/Producer": "producer",
    "/CreationDate": "creationDate",
    "/ModDate": "modificationDate",
}


class InputError(ValueError):
    pass


class PdfError(Exception):
    """Falha de um PDF: vai para o dataset com a mensagem, sem cobrança."""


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


def parse_page_range(spec: str) -> Optional[list]:
    """'1-3, 5, 10-' -> [(1,3),(5,5),(10,None)]. Vazio -> None (todas)."""
    spec = (spec or "").strip()
    if not spec:
        return None
    ranges = []
    for part in spec.split(","):
        part = part.strip()
        m = re.fullmatch(r"(\d+)\s*(?:-\s*(\d*))?", part)
        if not m:
            raise InputError(f"Invalid page range '{part}'. Use forms like 1-3, 5, 10-.")
        start = int(m.group(1))
        if "-" in part:
            end = int(m.group(2)) if m.group(2) else None
        else:
            end = start
        if start < 1 or (end is not None and end < start):
            raise InputError(f"Invalid page range '{part}'. Pages start at 1.")
        ranges.append((start, end))
    return ranges


def select_pages(ranges: Optional[list], page_count: int, max_pages: int) -> list:
    """Índices 0-based das páginas a extrair, em ordem, sem repetição, até max_pages."""
    if ranges is None:
        wanted = range(1, page_count + 1)
    else:
        seen, wanted = set(), []
        for start, end in ranges:
            for n in range(start, min(end or page_count, page_count) + 1):
                if n not in seen:
                    seen.add(n)
                    wanted.append(n)
    return [n - 1 for n in wanted][:max_pages]


def validate_input(raw: dict) -> dict:
    items = raw.get("startUrls") or raw.get("urls") or []
    urls, seen = [], set()
    for item in items:
        u = normalize_url(item.get("url") if isinstance(item, dict) else str(item))
        if u and u not in seen:
            seen.add(u)
            urls.append(u)
    if not urls:
        raise InputError("Add at least one PDF URL to startUrls.")

    def bounded(key, default, lo, hi, label):
        try:
            v = int(raw.get(key, default) if raw.get(key) is not None else default)
        except (TypeError, ValueError):
            raise InputError(f"{key} must be a number.")
        if not lo <= v <= hi:
            raise InputError(f"{key} must be between {lo:,} and {hi:,} {label}.".replace(" .", "."))
        return v

    return {
        "startUrls": urls,
        "maxResults": bounded("maxResults", 100, 1, 100_000, "PDFs"),
        "maxPagesPerPdf": bounded("maxPagesPerPdf", 500, 1, 5_000, "pages"),
        "maxFileSizeMb": bounded("maxFileSizeMb", DEFAULT_MAX_MB, 1, 200, "MB"),
        "maxConcurrency": bounded("maxConcurrency", 3, 1, 10, ""),
        "requestTimeoutSecs": bounded("requestTimeoutSecs", 60, 5, 300, "seconds"),
        "pageRanges": parse_page_range(raw.get("pageRange", "")),
        "includePages": bool(raw.get("includePages", True)),
        "includeMetadata": bool(raw.get("includeMetadata", True)),
        "includeText": bool(raw.get("includeText", True)),
    }


# ---------------------------------------------------------------- texto

_HYPHEN_BREAK = re.compile(r"(\w)-\n(\w)")
_SPACES = re.compile(r"[ \t\f\v ]+")
_MANY_NL = re.compile(r"\n{3,}")


def clean_text(text: str) -> str:
    """Normaliza o texto extraído sem inventar conteúdo."""
    if not text:
        return ""
    text = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("ﬁ", "fi").replace("ﬂ", "fl").replace("­", "")
    text = _HYPHEN_BREAK.sub(r"\1\2", text)
    lines = [_SPACES.sub(" ", ln).strip() for ln in text.split("\n")]
    text = "\n".join(lines)
    return _MANY_NL.sub("\n\n", text).strip()


def pdf_date(value: Any) -> Optional[str]:
    """D:20231105143000+01'00' -> 2023-11-05T14:30:00+01:00 (ISO 8601)."""
    if not value:
        return None
    s = str(value).strip()
    m = re.match(r"^(?:D:)?(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?\s*(Z|[+-]\d{2}'?\d{2}'?)?", s)
    if not m:
        return None
    y, mo, d, h, mi, se, tz = m.groups()
    try:
        base = dt.datetime(int(y), int(mo or 1), int(d or 1), int(h or 0), int(mi or 0), int(se or 0))
    except ValueError:
        return None
    iso = base.isoformat()
    if tz == "Z":
        iso += "Z"
    elif tz:
        digits = tz.replace("'", "")
        iso += f"{digits[:3]}:{digits[3:5] or '00'}"
    return iso


def read_metadata(reader: PdfReader) -> dict:
    out = {v: None for v in METADATA_FIELDS.values()}
    try:
        meta = reader.metadata or {}
    except Exception:  # metadados corrompidos não derrubam a extração
        meta = {}
    for key, name in METADATA_FIELDS.items():
        val = meta.get(key) if hasattr(meta, "get") else None
        if val is None:
            continue
        if name in ("creationDate", "modificationDate"):
            out[name] = pdf_date(val)
        else:
            out[name] = clean_text(str(val))[:500] or None
    return out


def looks_like_pdf(data: bytes) -> bool:
    return b"%PDF-" in data[:1024]


def extract_pdf(data: bytes, params: dict) -> dict:
    """Extrai texto de bytes de PDF. Levanta PdfError em caso de falha não cobrável."""
    if not looks_like_pdf(data):
        raise PdfError("The URL did not return a PDF file.")
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            try:
                ok = reader.decrypt("")
            except Exception:
                ok = 0
            if not ok:
                raise PdfError("The PDF is password-protected.")
        page_count = len(reader.pages)
    except PdfError:
        raise
    except (PdfReadError, Exception) as exc:
        raise PdfError(f"Could not read the PDF: {type(exc).__name__}.")
    if page_count == 0:
        raise PdfError("The PDF has no pages.")

    requested = select_pages(params.get("pageRanges"), page_count, 10**9)
    indexes = requested[: params["maxPagesPerPdf"]]
    if not indexes:
        raise PdfError(f"The requested page range is outside the document ({page_count} pages).")

    pages, empty = [], 0
    for i in indexes:
        try:
            raw = reader.pages[i].extract_text() or ""
        except Exception:
            raw = ""
        txt = clean_text(raw)
        if len(txt) < MIN_TEXT_CHARS_PER_PAGE:
            empty += 1
        pages.append({"page": i + 1, "text": txt, "charCount": len(txt)})

    text = "\n\n".join(p["text"] for p in pages if p["text"])
    if not text.strip() or empty == len(pages):
        raise PdfError("No text layer found (scanned or image-only PDF). OCR is not supported.")

    rec = {
        "pageCount": page_count,
        "pagesExtracted": len(pages),
        "pagesWithoutText": empty,
        "charCount": len(text),
        "wordCount": len(text.split()),
        "text": text if params.get("includeText", True) else None,
        "pages": pages if params.get("includePages", True) else None,
        "metadata": read_metadata(reader) if params.get("includeMetadata", True) else None,
        "truncated": len(indexes) < len(requested),
    }
    return rec


# ---------------------------------------------------------------- download

def file_name_from(url: str, headers: Optional[dict] = None) -> str:
    cd = (headers or {}).get("content-disposition", "") if headers else ""
    m = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", cd or "", re.I)
    if m:
        return unquote(m.group(1)).strip()
    name = unquote(urlparse(url).path.rsplit("/", 1)[-1])
    return name or "document.pdf"


async def download(client: Any, url: str, max_bytes: int) -> tuple:
    """Baixa até max_bytes. Retorna (bytes, final_url, status, headers)."""
    async with client.stream("GET", url, follow_redirects=True) as resp:
        headers = {k.lower(): v for k, v in resp.headers.items()}
        if resp.status_code >= 400:
            raise PdfError(f"HTTP {resp.status_code}")
        length = headers.get("content-length")
        if length and length.isdigit() and int(length) > max_bytes:
            raise PdfError(f"The PDF is larger than the {max_bytes // (1024 * 1024)} MB limit.")
        buf = bytearray()
        async for chunk in resp.aiter_bytes():
            buf.extend(chunk)
            if len(buf) > max_bytes:
                raise PdfError(f"The PDF is larger than the {max_bytes // (1024 * 1024)} MB limit.")
        return bytes(buf), str(resp.url), resp.status_code, headers


def base_record(url: str) -> dict:
    return {"url": url, "finalUrl": None, "fileName": None, "fileSizeBytes": None, "sha256": None,
            "pageCount": None, "pagesExtracted": None, "pagesWithoutText": None,
            "charCount": None, "wordCount": None, "text": None, "pages": None,
            "metadata": None, "truncated": None, "error": None,
            "extractedAt": None}


async def process_url(url: str, params: dict, client: Any) -> dict:
    rec = base_record(url)
    try:
        data, final_url, _status, headers = await download(client, url, params["maxFileSizeMb"] * 1024 * 1024)
        rec["finalUrl"] = final_url
        rec["fileName"] = file_name_from(final_url, headers)
        rec["fileSizeBytes"] = len(data)
        rec["sha256"] = hashlib.sha256(data).hexdigest()
        # pypdf é síncrono e usa CPU: roda fora do loop para não travar os downloads
        rec.update(await asyncio.to_thread(extract_pdf, data, params))
    except PdfError as exc:
        rec["error"] = str(exc)
    except asyncio.TimeoutError:
        rec["error"] = "Timeout while downloading the PDF."
    except Exception as exc:  # erros de rede do httpx e afins
        name = type(exc).__name__
        rec["error"] = "Timeout while downloading the PDF." if "Timeout" in name else f"Download failed: {name}."
    rec["extractedAt"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    return rec


async def fetch_records(params: dict, client: Any,
                        log: Optional[Callable[[str], None]] = None) -> AsyncIterator[dict]:
    """Processa as URLs com concorrência limitada e devolve na ordem de conclusão."""
    urls = params["startUrls"][: params["maxResults"]]
    sem = asyncio.Semaphore(params["maxConcurrency"])

    async def run(u):
        async with sem:
            if log:
                log(f"Processing {u}")
            return await process_url(u, params, client)

    tasks = [asyncio.create_task(run(u)) for u in urls]
    try:
        for fut in asyncio.as_completed(tasks):
            yield await fut
    finally:
        for t in tasks:
            if not t.done():
                t.cancel()

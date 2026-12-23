"""Núcleo do Bulk File Downloader (sem dependência da Apify, testável offline).

Baixa arquivos (imagens, PDFs, documentos, áudio, vídeo, compactados...) de URLs
públicas informadas pelo usuário ou lidas de um dataset de outro Actor, em
paralelo, e devolve um registro por arquivo com nome, chave de armazenamento,
tipo, tamanho e SHA-256. Quem grava no key-value store e cobra é o main.py.

Regras:
- Cobra só arquivo baixado e guardado. URL inválida, repetida, erro de rede,
  status HTTP fora de 2xx, página HTML, tipo filtrado, arquivo acima do limite
  e endereço bloqueado vão para o dataset com o motivo e não são cobrados.
- Bloqueia endereços internos (loopback, rede privada, link-local, metadados de
  nuvem) em toda URL, inclusive nos redirecionamentos.
- Os primeiros 5 MB de cada arquivo estão no preço do arquivo; cada 5 MB
  iniciados além disso contam como um bloco extra.
"""
import asyncio
import datetime as dt
import hashlib
import ipaddress
import mimetypes
import posixpath
import re
import socket
import time
from typing import Any, AsyncIterator, Awaitable, Callable, Iterable, Optional
from urllib.parse import unquote, urljoin, urlparse

REDIRECT_STATUSES = {301, 302, 303, 307, 308}
RETRY_STATUSES = {408, 425, 429, 500, 502, 503, 504}
MAX_REDIRECTS = 10
MAX_RETRY_AFTER_SECS = 30
BLOCK_BYTES = 5 * 1024 * 1024
HARD_MAX_FILE_MB = 100
DEFAULT_USER_AGENT = "Mozilla/5.0 (compatible; BulkFileDownloader/1.0; +https://apify.com)"
KEY_MAX = 250

FILE_TYPES = ("image", "pdf", "document", "spreadsheet", "presentation", "text", "audio", "video",
              "archive", "other")
_EXT_TYPES = {
    "image": {"jpg", "jpeg", "png", "gif", "webp", "bmp", "tif", "tiff", "svg", "ico", "avif", "heic", "heif"},
    "pdf": {"pdf"},
    "document": {"doc", "docx", "odt", "rtf", "epub"},
    "spreadsheet": {"xls", "xlsx", "ods", "csv", "tsv"},
    "presentation": {"ppt", "pptx", "odp", "key"},
    "text": {"txt", "md", "json", "xml", "yaml", "yml", "log"},
    "audio": {"mp3", "wav", "ogg", "oga", "m4a", "aac", "flac", "opus"},
    "video": {"mp4", "webm", "mov", "m4v", "avi", "mkv", "mpeg", "mpg"},
    "archive": {"zip", "gz", "tgz", "tar", "rar", "7z", "bz2", "xz"},
}
_MIME_TYPES = {
    "application/pdf": "pdf",
    "application/msword": "document",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "document",
    "application/vnd.oasis.opendocument.text": "document",
    "application/rtf": "document",
    "application/epub+zip": "document",
    "application/vnd.ms-excel": "spreadsheet",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "spreadsheet",
    "application/vnd.oasis.opendocument.spreadsheet": "spreadsheet",
    "text/csv": "spreadsheet",
    "text/tab-separated-values": "spreadsheet",
    "application/vnd.ms-powerpoint": "presentation",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "presentation",
    "application/vnd.oasis.opendocument.presentation": "presentation",
    "application/json": "text",
    "application/xml": "text",
    "text/xml": "text",
    "application/zip": "archive",
    "application/x-zip-compressed": "archive",
    "application/gzip": "archive",
    "application/x-gzip": "archive",
    "application/x-tar": "archive",
    "application/x-7z-compressed": "archive",
    "application/vnd.rar": "archive",
    "application/x-rar-compressed": "archive",
    "application/x-bzip2": "archive",
    "application/x-xz": "archive",
}
_PREFERRED_EXT = {"image/jpeg": ".jpg", "image/tiff": ".tif", "text/plain": ".txt", "audio/mpeg": ".mp3",
                  "video/quicktime": ".mov", "application/octet-stream": ""}

Resolver = Callable[[str], Awaitable[list]]


class InputError(ValueError):
    pass


class BlockedAddress(Exception):
    pass


class Rejected(Exception):
    """Resposta recebida, mas que não vira arquivo cobrado (status, HTML, tipo, tamanho)."""


# ---------------------------------------------------------------- entrada

def _bounded_int(raw: dict, key: str, default: int, lo: int, hi: int) -> int:
    value = raw.get(key)
    try:
        value = default if value in (None, "") else int(value)
    except (TypeError, ValueError):
        raise InputError(f"{key} must be a whole number.")
    if not lo <= value <= hi:
        raise InputError(f"{key} must be between {lo} and {hi:,}.")
    return value


def normalize_url(value: Any) -> str:
    url = str(value or "").strip()
    if not url:
        raise InputError("empty URL")
    if url.startswith("//"):
        url = "https:" + url
    elif "://" not in url:
        url = "https://" + url
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname or " " in p.netloc:
        raise InputError(f"invalid URL '{_short(value, 120)}'; use http:// or https://")
    return url


def _parse_path(path: str) -> list:
    path = str(path or "").strip()
    if not path or not re.fullmatch(r"[A-Za-z0-9_\-]+(\[\*\]|\[\d+\])?(\.[A-Za-z0-9_\-]+(\[\*\]|\[\d+\])?)*", path):
        raise InputError(f"invalid field path '{path}'. Use names separated by dots, such as image.url, "
                         "images[*] or images[*].url.")
    steps = []
    for part in path.split("."):
        m = re.fullmatch(r"([A-Za-z0-9_\-]+)(?:\[(\*|\d+)\])?", part)
        steps.append(m.group(1))
        if m.group(2) is not None:
            steps.append("*" if m.group(2) == "*" else int(m.group(2)))
    return steps


def get_path(item: Any, steps: list) -> list:
    """Valores no caminho; '*' percorre listas. Um número também serve como índice de lista."""
    values = [item]
    for step in steps:
        nxt = []
        for v in values:
            if step == "*":
                if isinstance(v, list):
                    nxt.extend(v)
            elif isinstance(step, int):
                if isinstance(v, list) and -len(v) <= step < len(v):
                    nxt.append(v[step])
            elif isinstance(v, dict) and step in v:
                nxt.append(v[step])
            elif isinstance(v, list) and step.isdigit() and int(step) < len(v):
                nxt.append(v[int(step)])
        values = nxt
    out = []
    for v in values:  # um campo pode ser uma lista de URLs
        out.extend(v if isinstance(v, list) else [v])
    return out


def targets_from_items(items: Iterable[dict], url_fields: list, file_name_field: str = "",
                       max_per_item: int = 100) -> list:
    """Transforma linhas de um dataset em alvos {url, fileName, sourceItem}."""
    paths = [_parse_path(p) for p in url_fields]
    name_path = _parse_path(file_name_field) if file_name_field else None
    out = []
    for n, item in enumerate(items):
        urls = []
        for steps in paths:
            for v in get_path(item, steps):
                if isinstance(v, dict):  # {url: ...} ou {src: ...}
                    v = v.get("url") or v.get("src") or v.get("href")
                if isinstance(v, str) and v.strip():
                    urls.append(v.strip())
        name = None
        if name_path:
            found = [v for v in get_path(item, name_path) if isinstance(v, (str, int, float))]
            name = str(found[0]) if found else None
        for k, u in enumerate(urls[:max_per_item]):
            fname = name if name and len(urls) == 1 else (f"{name}_{k + 1}" if name else None)
            out.append({"url": u, "fileName": fname, "sourceItem": n})
    return out


def validate_input(raw: dict) -> dict:
    """Valida o input. As URLs de dataset são somadas depois, no main (precisam da API)."""
    targets = []
    for u in raw.get("urls") or []:
        if isinstance(u, dict):
            targets.append({"url": u.get("url"), "fileName": u.get("fileName"), "sourceItem": None})
        elif u not in (None, ""):
            targets.append({"url": u, "fileName": None, "sourceItem": None})
    dataset_id = str(raw.get("datasetId") or "").strip()
    url_fields = [str(f).strip() for f in (raw.get("urlFields") or []) if str(f).strip()]
    if dataset_id:
        if not re.fullmatch(r"[A-Za-z0-9~._\-]{1,100}", dataset_id):
            raise InputError("datasetId must be a dataset ID or name, such as 'aBcD1234efGh5678i'.")
        if not url_fields:
            url_fields = ["url"]
        for f in url_fields:
            _parse_path(f)
    file_name_field = str(raw.get("fileNameField") or "").strip()
    if file_name_field:
        _parse_path(file_name_field)
    list_urls = [str(u).strip() for u in (raw.get("listUrls") or []) if str(u or "").strip()]
    page_urls = [str(u).strip() for u in (raw.get("pageUrls") or []) if str(u or "").strip()]
    list_columns = [str(c).strip() for c in (raw.get("listUrlColumns") or []) if str(c or "").strip()]
    list_name_column = str(raw.get("listFileNameColumn") or "").strip()
    if len(list_urls) > 100 or len(page_urls) > 1000:
        raise InputError("Use at most 100 list links and 1,000 page URLs per run.")
    if not targets and not dataset_id and not list_urls and not page_urls:
        raise InputError("Add at least one file URL to 'urls', a CSV or Google Sheet link to 'listUrls', "
                         "a web page to 'pageUrls' or a source dataset in 'datasetId'.")
    types = [str(t).strip().lower() for t in (raw.get("fileTypes") or []) if str(t).strip()]
    unknown = [t for t in types if t not in FILE_TYPES]
    if unknown:
        raise InputError(f"fileTypes: unknown type '{unknown[0]}'. Use: {', '.join(FILE_TYPES)}.")
    prefix = str(raw.get("keyPrefix") or "").strip()
    if prefix and not re.fullmatch(r"[A-Za-z0-9!\-_.'()]{1,60}", prefix):
        raise InputError("keyPrefix may use only letters, digits and ! - _ . ' ( ), up to 60 characters.")
    return {
        "targets": targets,
        "datasetId": dataset_id,
        "urlFields": url_fields,
        "fileNameField": file_name_field,
        "listUrls": list_urls,
        "listUrlColumns": list_columns,
        "listFileNameColumn": list_name_column,
        "pageUrls": page_urls,
        "pageLinkedFiles": bool(raw.get("pageLinkedFiles", True)),
        "maxFilesPerPage": _bounded_int(raw, "maxFilesPerPage", 200, 1, 5000),
        "maxDatasetItems": _bounded_int(raw, "maxDatasetItems", 1000, 1, 100_000),
        "maxResults": _bounded_int(raw, "maxResults", 1000, 1, 100_000),
        "fileTypes": types,
        "allowHtml": bool(raw.get("allowHtml", False)),
        "dedupe": bool(raw.get("dedupe", True)),
        "maxFileSizeMb": _bounded_int(raw, "maxFileSizeMb", 50, 1, HARD_MAX_FILE_MB),
        "maxConcurrency": _bounded_int(raw, "maxConcurrency", 5, 1, 20),
        "requestTimeoutSecs": _bounded_int(raw, "requestTimeoutSecs", 120, 5, 600),
        "maxRetries": _bounded_int(raw, "maxRetries", 2, 0, 5),
        "createZip": bool(raw.get("createZip", False)),
        "zipMaxMb": _bounded_int(raw, "zipMaxMb", 100, 1, 500),
        "keyPrefix": prefix,
    }


# ---------------------------------------------------------------- nomes e tipos

def _ext_of(name: str) -> str:
    ext = posixpath.splitext(name or "")[1].lower().lstrip(".")
    return ext if re.fullmatch(r"[a-z0-9]{1,8}", ext or "") else ""


def classify(content_type: str, name: str) -> str:
    ctype = (content_type or "").split(";")[0].strip().lower()
    ext = _ext_of(name)
    if ctype in _MIME_TYPES:
        return _MIME_TYPES[ctype]
    for prefix in ("image", "audio", "video"):
        if ctype.startswith(prefix + "/"):
            return prefix
    for kind, exts in _EXT_TYPES.items():
        if ext in exts:
            return kind
    if ctype.startswith("text/") and ctype != "text/html":
        return "text"
    return "other"


def is_html(content_type: str, head: bytes) -> bool:
    ctype = (content_type or "").split(";")[0].strip().lower()
    if ctype in ("text/html", "application/xhtml+xml"):
        return True
    start = head[:512].lstrip().lower()
    return not ctype and (start.startswith(b"<!doctype html") or start.startswith(b"<html"))


def safe_name(text: str) -> str:
    text = re.sub(r"[^A-Za-z0-9!\-_.'()]+", "-", text or "").strip("-.")
    return re.sub(r"-{2,}", "-", text)


def file_name_for(url: str, content_type: str, wanted: Optional[str], disposition: str = "") -> str:
    """Nome do arquivo: o pedido pelo usuário, o do Content-Disposition, o da URL ou 'file'."""
    name = ""
    if wanted:
        name = str(wanted)
    else:
        m = re.search(r"filename\*\s*=\s*[^']*''([^;]+)|filename\s*=\s*\"?([^\";]+)", disposition or "", re.I)
        if m:
            name = unquote(m.group(1) or m.group(2) or "")
        if not name:
            name = unquote(posixpath.basename(urlparse(url).path))
    name = safe_name(posixpath.basename(name.replace("\\", "/"))) or "file"
    if not _ext_of(name):
        ctype = (content_type or "").split(";")[0].strip().lower()
        ext = _PREFERRED_EXT.get(ctype)
        if ext is None:
            ext = mimetypes.guess_extension(ctype) or ""
        if not ext and ctype in ("", "application/octet-stream", "binary/octet-stream"):
            url_ext = _ext_of(posixpath.basename(urlparse(url).path))  # nome escolhido sem extensão
            ext = f".{url_ext}" if url_ext else ""
        name += ext
    return name


class KeyAllocator:
    """Chaves únicas e válidas para o key-value store (até 250 caracteres)."""

    def __init__(self, prefix: str = ""):
        self.prefix = f"{prefix}-" if prefix else ""
        self.used: set = set()

    def allocate(self, name: str) -> str:
        stem, ext = posixpath.splitext(name)
        room = KEY_MAX - len(self.prefix) - len(ext) - 6
        stem = stem[:max(room, 1)] or "file"
        key, n = f"{self.prefix}{stem}{ext}", 1
        while key.lower() in self.used or key.upper() in ("INPUT", "OUTPUT", "SDK_STATE"):
            n += 1
            key = f"{self.prefix}{stem}-{n}{ext}"
        self.used.add(key.lower())
        return key


def billed_blocks(size: int) -> int:
    """Blocos de 5 MB iniciados; o primeiro vem no preço do arquivo."""
    return max(1, -(-size // BLOCK_BYTES))


# ---------------------------------------------------------------- rede

def is_public_ip(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return addr.is_global and not addr.is_multicast


async def system_resolver(host: str) -> list:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return sorted({i[4][0] for i in infos})


async def ensure_public(url: str, resolver: Resolver) -> None:
    host = urlparse(url).hostname or ""
    try:
        ips = [str(ipaddress.ip_address(host))]
    except ValueError:
        if host.lower() == "localhost" or host.lower().endswith((".localhost", ".internal", ".local")):
            raise BlockedAddress(f"{host} is an internal address")
        try:
            ips = await resolver(host)
        except socket.gaierror as exc:
            raise ConnectionError(f"DNS lookup failed for {host} ({exc.strerror or exc})")
    if not ips:
        raise ConnectionError(f"DNS lookup returned no address for {host}")
    bad = [ip for ip in ips if not is_public_ip(ip)]
    if bad:
        raise BlockedAddress(f"{host} resolves to a private or reserved address ({bad[0]})")


def _short(text: Any, n: int = 200) -> str:
    s = " ".join(str(text).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _retry_after(headers: Any) -> Optional[float]:
    value = headers.get("retry-after") if headers is not None else None
    try:
        return max(0.0, min(float(value), MAX_RETRY_AFTER_SECS)) if value else None
    except ValueError:
        return None


class _RetryableStatus(Exception):
    def __init__(self, status: int, headers: Any):
        super().__init__(f"HTTP {status}")
        self.status, self.headers = status, headers


async def _download_once(url: str, client: Any, params: dict, resolver: Resolver) -> dict:
    cap = params["maxFileSizeMb"] * 1024 * 1024
    headers = {"User-Agent": DEFAULT_USER_AGENT, "Accept": "*/*"}
    started = time.monotonic()
    for _ in range(MAX_REDIRECTS + 1):
        await ensure_public(url, resolver)
        async with client.stream("GET", url, headers=headers, follow_redirects=False) as resp:
            status = resp.status_code
            location = resp.headers.get("location")
            if status in REDIRECT_STATUSES and location:
                url = urljoin(str(resp.url), location)
                continue
            if status in RETRY_STATUSES:
                raise _RetryableStatus(status, resp.headers)
            if not 200 <= status < 300:
                raise Rejected(f"HTTP {status}")
            ctype = resp.headers.get("content-type", "")
            length = resp.headers.get("content-length")
            if length and length.isdigit() and int(length) > cap:
                raise Rejected(f"File is {int(length) / 1048576:.1f} MB, above maxFileSizeMb "
                               f"({params['maxFileSizeMb']} MB)")
            chunks, size, sha = [], 0, hashlib.sha256()
            async for chunk in resp.aiter_bytes():
                size += len(chunk)
                if size > cap:
                    raise Rejected(f"File is larger than maxFileSizeMb ({params['maxFileSizeMb']} MB)")
                if not chunks and not params["allowHtml"] and is_html(ctype, chunk):
                    raise Rejected("The URL returned a web page (HTML), not a file. Turn on allowHtml to save "
                                   "pages as .html files")
                sha.update(chunk)
                chunks.append(chunk)
            return {
                "finalUrl": str(resp.url),
                "statusCode": status,
                "contentType": ctype.split(";")[0].strip() or None,
                "disposition": resp.headers.get("content-disposition", ""),
                "content": b"".join(chunks),
                "sha256": sha.hexdigest(),
                "elapsedMs": int((time.monotonic() - started) * 1000),
            }
    raise ConnectionError(f"More than {MAX_REDIRECTS} redirects")


def _base_record(target: dict, index: int) -> dict:
    return {
        "index": index,
        "url": target.get("url"),
        "sourceItem": target.get("sourceItem"),
        "sourceUrl": target.get("sourceUrl"),
        "status": None,
        "fileName": None,
        "key": None,
        "fileUrl": None,
        "contentType": None,
        "fileType": None,
        "sizeBytes": None,
        "sha256": None,
        "finalUrl": None,
        "httpStatus": None,
        "attempts": 0,
        "error": None,
        "downloadedAt": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }


def _fail(rec: dict, status: str, message: str) -> dict:
    rec["status"] = status
    rec["error"] = f"{message}; not charged."
    return rec


async def download(target: dict, index: int, client: Any, params: dict, keys: KeyAllocator,
                   resolver: Resolver = system_resolver,
                   sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> dict:
    """Baixa um alvo. Registro com status diferente de 'downloaded' não é cobrado.

    Um registro baixado traz 'content' (bytes) e 'blocks' para o main gravar e cobrar.
    """
    rec = _base_record(target, index)
    try:
        url = normalize_url(target.get("url"))
    except InputError as exc:
        return _fail(rec, "invalid", f"Invalid URL: {exc}")
    rec["url"] = url
    got, last_err = None, ""
    for attempt in range(params["maxRetries"] + 1):
        rec["attempts"] = attempt + 1
        wait = None
        try:
            got = await asyncio.wait_for(_download_once(url, client, params, resolver),
                                         params["requestTimeoutSecs"])
            break
        except BlockedAddress as exc:
            return _fail(rec, "blocked", f"Blocked: {exc}. Only public addresses are allowed")
        except Rejected as exc:
            return _fail(rec, "rejected", str(exc))
        except _RetryableStatus as exc:
            rec["httpStatus"] = exc.status
            last_err, wait = f"HTTP {exc.status}", _retry_after(exc.headers)
        except asyncio.TimeoutError:
            last_err = f"Timed out after {params['requestTimeoutSecs']} s"
        except Exception as exc:  # DNS, TLS, conexão recusada, laço de redirecionamento
            last_err = f"Download failed ({type(exc).__name__}: {_short(exc)})"
        if attempt < params["maxRetries"]:
            await sleep(wait if wait is not None else min(2 ** attempt, 8))
    if got is None:
        return _fail(rec, "failed", last_err)
    name = file_name_for(got["finalUrl"] if not target.get("fileName") else url, got["contentType"] or "",
                         target.get("fileName"), got["disposition"])
    ctype = got["contentType"]
    if ctype in (None, "application/octet-stream", "binary/octet-stream"):
        ctype = mimetypes.guess_type(name)[0] or ctype  # S3 e GitHub costumam mandar octet-stream
    kind = classify(ctype or "", name)
    rec.update(finalUrl=got["finalUrl"], httpStatus=got["statusCode"], contentType=ctype,
               fileType=kind, sizeBytes=len(got["content"]), sha256=got["sha256"], fileName=name)
    if params["fileTypes"] and kind not in params["fileTypes"]:
        return _fail(rec, "filtered", f"File type '{kind}' is not in fileTypes")
    if not got["content"]:
        return _fail(rec, "rejected", "Empty file (0 bytes)")
    rec["status"] = "downloaded"
    rec["key"] = keys.allocate(name)
    rec["content"] = got["content"]
    rec["blocks"] = billed_blocks(len(got["content"]))
    return rec


async def download_all(targets: list, params: dict, client: Any, log: Callable = print,
                       resolver: Resolver = system_resolver,
                       sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> AsyncIterator[dict]:
    """Baixa em paralelo e devolve os registros à medida que terminam (o campo index guarda a ordem).

    No máximo maxConcurrency downloads ficam em andamento, então a memória fica limitada a
    maxConcurrency arquivos. Repetidos (mesma URL normalizada) saem como 'duplicate', sem
    download nem cobrança.
    """
    keys = KeyAllocator(params["keyPrefix"])
    seen: set = set()
    jobs = []
    for n, t in enumerate(targets[: params["maxResults"]]):
        norm = None
        try:
            norm = normalize_url(t.get("url"))
        except InputError:
            pass
        if params["dedupe"] and norm is not None:
            if norm in seen:
                jobs.append((n, t, True))
                continue
            seen.add(norm)
        jobs.append((n, t, False))
    skipped = len(targets) - len(jobs)
    if skipped > 0:
        log(f"{skipped} URLs beyond maxResults were skipped.")
    pending: set = set()
    try:
        for n, t, dup in jobs:
            if dup:
                rec = _base_record(t, n)
                rec["url"] = normalize_url(t.get("url"))
                yield _fail(rec, "duplicate", "Same URL already downloaded in this run")
                continue
            while len(pending) >= params["maxConcurrency"]:
                done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                for task in sorted(done, key=lambda x: x.get_name()):
                    yield task.result()
            pending.add(asyncio.create_task(download(t, n, client, params, keys, resolver, sleep),
                                            name=f"{n:09d}"))
        while pending:
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for task in sorted(done, key=lambda x: x.get_name()):
                yield task.result()
    finally:
        for task in pending:
            task.cancel()

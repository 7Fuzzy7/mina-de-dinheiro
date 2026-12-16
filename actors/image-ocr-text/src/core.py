"""Núcleo do Bulk OCR (sem dependência da Apify, testável offline).

Baixa cada arquivo uma vez (sem navegador, sem proxy, sem API externa), detecta
o tipo pelos bytes iniciais (PNG, JPEG, WebP, GIF, BMP, TIFF ou PDF), prepara a
imagem com Pillow e roda o Tesseract (licença Apache 2.0) instalado na própria
imagem Docker. PDFs são rasterizados página a página com pypdfium2.

Cada página (uma imagem = uma página) vira um registro. Páginas sem texto
reconhecido e arquivos que falham voltam com o erro e não são cobrados.
"""
import asyncio
import datetime as dt
import hashlib
import io
import os
import re
import subprocess
from typing import Any, AsyncIterator, Callable, Iterable, Optional
from urllib.parse import unquote, urlparse

from PIL import Image, ImageOps

DEFAULT_MAX_MB = 20
MAX_PIXELS = 40_000_000          # proteção contra imagens-bomba
MAX_SIDE = 6000                  # lados maiores são reduzidos antes do OCR
UPSCALE_BELOW = 1000             # imagens pequenas são ampliadas (texto miúdo)
TESSERACT_TIMEOUT_SECS = 180
MAX_LANGUAGES = 4

Image.MAX_IMAGE_PIXELS = MAX_PIXELS

# Códigos aceitos -> código do Tesseract. Só idiomas instalados no Dockerfile.
LANGUAGE_ALIASES = {
    "eng": "eng", "en": "eng", "english": "eng",
    "por": "por", "pt": "por", "portuguese": "por", "português": "por", "portugues": "por",
    "spa": "spa", "es": "spa", "spanish": "spa", "español": "spa", "espanol": "spa",
    "fra": "fra", "fr": "fra", "french": "fra", "français": "fra", "francais": "fra",
    "deu": "deu", "de": "deu", "german": "deu", "deutsch": "deu",
    "ita": "ita", "it": "ita", "italian": "ita", "italiano": "ita",
    "nld": "nld", "nl": "nld", "dutch": "nld",
    "pol": "pol", "pl": "pol", "polish": "pol",
    "tur": "tur", "tr": "tur", "turkish": "tur",
    "rus": "rus", "ru": "rus", "russian": "rus",
    "ukr": "ukr", "uk": "ukr", "ukrainian": "ukr",
    "ind": "ind", "id": "ind", "indonesian": "ind",
    "vie": "vie", "vi": "vie", "vietnamese": "vie",
    "ara": "ara", "ar": "ara", "arabic": "ara",
    "hin": "hin", "hi": "hin", "hindi": "hin",
    "chi_sim": "chi_sim", "zh": "chi_sim", "zh-cn": "chi_sim", "chinese": "chi_sim",
    "chinese simplified": "chi_sim",
    "chi_tra": "chi_tra", "zh-tw": "chi_tra", "chinese traditional": "chi_tra",
    "jpn": "jpn", "ja": "jpn", "japanese": "jpn",
    "kor": "kor", "ko": "kor", "korean": "kor",
    "tha": "tha", "th": "tha", "thai": "tha",
}
SUPPORTED_LANGUAGES = sorted(set(LANGUAGE_ALIASES.values()))

SEGMENTATION_MODES = {   # modo do input -> --psm do Tesseract
    "auto": 3,
    "single_block": 6,
    "single_column": 4,
    "sparse_text": 11,
    "single_line": 7,
}
OUTPUT_DETAILS = ("text", "lines", "words")


class InputError(ValueError):
    pass


class OcrError(Exception):
    """Falha de um arquivo ou página: vai para o dataset com a mensagem, sem cobrança."""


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


def normalize_languages(value: Any) -> list:
    """['en', 'Portuguese', 'eng+spa'] -> ['eng', 'por', 'spa'] (sem repetição, na ordem)."""
    if value in (None, "", []):
        return ["eng"]
    items = value if isinstance(value, list) else [value]
    out = []
    for item in items:
        for part in re.split(r"[+,;]", str(item)):
            key = part.strip().lower()
            if not key:
                continue
            code = LANGUAGE_ALIASES.get(key) or LANGUAGE_ALIASES.get(key.replace("-", "_"))
            if not code:
                raise InputError(f"Unsupported language '{part.strip()}'. "
                                 f"Supported: {', '.join(SUPPORTED_LANGUAGES)}.")
            if code not in out:
                out.append(code)
    if not out:
        return ["eng"]
    if len(out) > MAX_LANGUAGES:
        raise InputError(f"Use at most {MAX_LANGUAGES} languages per run (more languages make OCR "
                         "slower and less accurate).")
    return out


def validate_input(raw: dict) -> dict:
    items = raw.get("startUrls") or raw.get("urls") or raw.get("imageUrls") or []
    urls, seen = [], set()
    for item in items:
        u = normalize_url(item.get("url") if isinstance(item, dict) else str(item))
        if u and u not in seen:
            seen.add(u)
            urls.append(u)
    if not urls:
        raise InputError("Add at least one image or PDF URL to startUrls.")

    def bounded(key, default, lo, hi, label=""):
        val = raw.get(key)
        try:
            v = int(default if val is None or val == "" else val)
        except (TypeError, ValueError):
            raise InputError(f"{key} must be a number.")
        if not lo <= v <= hi:
            raise InputError(f"{key} must be between {lo:,} and {hi:,}{' ' + label if label else ''}.")
        return v

    def choice(key, default, options):
        v = raw.get(key) or default
        if v not in options:
            raise InputError(f"{key} must be one of: {', '.join(options)}.")
        return v

    return {
        "startUrls": urls,
        "languages": normalize_languages(raw.get("languages")),
        "segmentation": choice("segmentation", "auto", list(SEGMENTATION_MODES)),
        "outputDetail": choice("outputDetail", "text", list(OUTPUT_DETAILS)),
        "preprocess": bool(raw.get("preprocess", True)),
        "maxResults": bounded("maxResults", 100, 1, 100_000, "pages"),
        "maxPagesPerFile": bounded("maxPagesPerFile", 20, 1, 500, "pages"),
        "pdfDpi": bounded("pdfDpi", 200, 72, 400, "DPI"),
        "maxFileSizeMb": bounded("maxFileSizeMb", DEFAULT_MAX_MB, 1, 100, "MB"),
        "maxConcurrency": bounded("maxConcurrency", 2, 1, 8),
        "requestTimeoutSecs": bounded("requestTimeoutSecs", 60, 5, 300, "seconds"),
    }


# ---------------------------------------------------------------- tipo de arquivo

def sniff_type(data: bytes) -> Optional[str]:
    head = data[:16]
    if b"%PDF-" in data[:1024]:
        return "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if head[:2] == b"BM":
        return "bmp"
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return "tiff"
    return None


# ---------------------------------------------------------------- imagens

def prepare_image(img: Image.Image, preprocess: bool = True) -> Image.Image:
    """Ajusta orientação, cor e tamanho para o Tesseract. Não altera o conteúdo."""
    try:
        img = ImageOps.exif_transpose(img)
    except Exception:
        pass
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        bg = Image.new("RGBA", img.size, (255, 255, 255, 255))
        img = Image.alpha_composite(bg, img)
    img = img.convert("RGB") if img.mode not in ("RGB", "L") else img
    w, h = img.size
    longest = max(w, h)
    if longest > MAX_SIDE:
        scale = MAX_SIDE / longest
        img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
    elif preprocess and longest < UPSCALE_BELOW:
        scale = min(2.0, 2000 / max(longest, 1))
        img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
    if preprocess:
        img = ImageOps.autocontrast(ImageOps.grayscale(img), cutoff=1)
    return img


def image_pages(data: bytes, max_pages: int) -> tuple:
    """Bytes de imagem -> (lista de (nº da página, PIL.Image), total de páginas)."""
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Image.DecompressionBombError:
        raise OcrError("The image is too large (over 40 megapixels).")
    except Exception as exc:
        raise OcrError(f"Could not read the image: {type(exc).__name__}.")
    total = getattr(img, "n_frames", 1) or 1
    pages = []
    # TIFF com várias páginas vira várias páginas; GIF animado usa só o 1º quadro.
    frames = total if img.format == "TIFF" else 1
    for i in range(min(frames, max_pages)):
        try:
            img.seek(i)
            pages.append((i + 1, img.copy()))
        except EOFError:
            break
    return pages, (frames if img.format == "TIFF" else 1)


def pdf_pages(data: bytes, max_pages: int, dpi: int) -> tuple:
    """Rasteriza as primeiras páginas de um PDF. Retorna (páginas, total de páginas)."""
    import pypdfium2 as pdfium
    try:
        pdf = pdfium.PdfDocument(data)
    except Exception as exc:
        msg = str(exc).lower()
        if "password" in msg:
            raise OcrError("The PDF is password-protected.")
        raise OcrError(f"Could not read the PDF: {type(exc).__name__}.")
    try:
        total = len(pdf)
        if total == 0:
            raise OcrError("The PDF has no pages.")
        pages = []
        for i in range(min(total, max_pages)):
            page = pdf[i]
            w, h = page.get_size()
            scale = dpi / 72
            # nunca passar do teto de pixels, mesmo em páginas enormes
            if w * h * scale * scale > MAX_PIXELS:
                scale = (MAX_PIXELS / (w * h)) ** 0.5
            pages.append((i + 1, page.render(scale=scale).to_pil()))
            page.close()
        return pages, total
    finally:
        pdf.close()


# ---------------------------------------------------------------- Tesseract

def tesseract_cmd(languages: list, psm: int) -> list:
    return ["tesseract", "stdin", "stdout", "-l", "+".join(languages), "--psm", str(psm),
            "-c", "preserve_interword_spaces=1", "tsv"]


def run_tesseract(img: Image.Image, languages: list, psm: int,
                  runner: Optional[Callable] = None) -> str:
    """Roda o Tesseract na imagem (PNG pela entrada padrão) e devolve o TSV."""
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    env = dict(os.environ, OMP_THREAD_LIMIT="1")
    run = runner or subprocess.run
    try:
        proc = run(tesseract_cmd(languages, psm), input=buf.getvalue(), capture_output=True,
                   timeout=TESSERACT_TIMEOUT_SECS, env=env)
    except subprocess.TimeoutExpired:
        raise OcrError(f"OCR took longer than {TESSERACT_TIMEOUT_SECS} seconds on this page.")
    except FileNotFoundError:
        raise OcrError("The OCR engine is not installed.")
    if proc.returncode != 0:
        err = (proc.stderr or b"").decode("utf-8", "ignore").strip().splitlines()
        raise OcrError("OCR failed: " + (err[-1][:200] if err else f"exit code {proc.returncode}."))
    return proc.stdout.decode("utf-8", "ignore")


def parse_tsv(tsv: str) -> dict:
    """TSV do Tesseract -> texto, linhas e palavras com confiança e caixas.

    Linhas são agrupadas por (bloco, parágrafo, linha); blocos ou parágrafos
    diferentes são separados por uma linha em branco.
    """
    words, lines, order = [], {}, []
    rows = tsv.splitlines()
    if not rows:
        return {"text": "", "lines": [], "words": [], "meanConfidence": None}
    header = rows[0].split("\t")
    idx = {name: i for i, name in enumerate(header)}
    needed = ("level", "block_num", "par_num", "line_num", "left", "top", "width", "height", "conf", "text")
    if not all(n in idx for n in needed):
        raise OcrError("Unexpected OCR output.")
    for row in rows[1:]:
        cols = row.split("\t")
        if len(cols) < len(header):
            continue
        if cols[idx["level"]] != "5":
            continue
        text = cols[idx["text"]].strip()
        try:
            conf = float(cols[idx["conf"]])
        except ValueError:
            conf = -1.0
        if not text or conf < 0:
            continue
        box = {k: int(float(cols[idx[k]])) for k in ("left", "top", "width", "height")}
        key = (int(cols[idx["block_num"]]), int(cols[idx["par_num"]]), int(cols[idx["line_num"]]))
        word = {"text": text, "confidence": round(conf, 1), "bbox": box}
        words.append(word)
        if key not in lines:
            lines[key] = []
            order.append(key)
        lines[key].append(word)

    out_lines, parts, prev = [], [], None
    for key in order:
        ws = lines[key]
        text = " ".join(w["text"] for w in ws)
        left = min(w["bbox"]["left"] for w in ws)
        top = min(w["bbox"]["top"] for w in ws)
        right = max(w["bbox"]["left"] + w["bbox"]["width"] for w in ws)
        bottom = max(w["bbox"]["top"] + w["bbox"]["height"] for w in ws)
        conf = sum(w["confidence"] for w in ws) / len(ws)
        out_lines.append({"text": text, "confidence": round(conf, 1),
                          "bbox": {"left": left, "top": top, "width": right - left, "height": bottom - top}})
        if prev is not None and prev[:2] != key[:2]:
            parts.append("")
        parts.append(text)
        prev = key
    mean = round(sum(w["confidence"] for w in words) / len(words), 1) if words else None
    return {"text": "\n".join(parts).strip(), "lines": out_lines, "words": words, "meanConfidence": mean}


def ocr_page(img: Image.Image, params: dict, runner: Optional[Callable] = None) -> dict:
    prepared = prepare_image(img, params.get("preprocess", True))
    tsv = run_tesseract(prepared, params["languages"], SEGMENTATION_MODES[params["segmentation"]], runner)
    parsed = parse_tsv(tsv)
    detail = params.get("outputDetail", "text")
    return {
        "width": img.size[0],
        "height": img.size[1],
        "text": parsed["text"],
        "charCount": len(parsed["text"]),
        "wordCount": len(parsed["words"]),
        "meanConfidence": parsed["meanConfidence"],
        # caixas em pixels da imagem preparada (ampliada/reduzida); escala informada
        "ocrWidth": prepared.size[0],
        "ocrHeight": prepared.size[1],
        "lines": parsed["lines"] if detail in ("lines", "words") else None,
        "words": parsed["words"] if detail == "words" else None,
    }


# ---------------------------------------------------------------- download

def file_name_from(url: str, headers: Optional[dict] = None) -> str:
    cd = (headers or {}).get("content-disposition", "") if headers else ""
    m = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", cd or "", re.I)
    if m:
        return unquote(m.group(1)).strip()
    name = unquote(urlparse(url).path.rsplit("/", 1)[-1])
    return name or "file"


async def download(client: Any, url: str, max_bytes: int) -> tuple:
    """Baixa até max_bytes. Retorna (bytes, final_url, headers)."""
    limit_msg = f"The file is larger than the {max_bytes // (1024 * 1024)} MB limit."
    async with client.stream("GET", url, follow_redirects=True) as resp:
        headers = {k.lower(): v for k, v in resp.headers.items()}
        if resp.status_code >= 400:
            raise OcrError(f"HTTP {resp.status_code}")
        length = headers.get("content-length")
        if length and length.isdigit() and int(length) > max_bytes:
            raise OcrError(limit_msg)
        buf = bytearray()
        async for chunk in resp.aiter_bytes():
            buf.extend(chunk)
            if len(buf) > max_bytes:
                raise OcrError(limit_msg)
        return bytes(buf), str(resp.url), headers


def base_record(url: str) -> dict:
    return {"url": url, "finalUrl": None, "fileName": None, "fileType": None,
            "fileSizeBytes": None, "sha256": None, "page": None, "pageCount": None,
            "languages": None, "text": None, "charCount": None, "wordCount": None,
            "meanConfidence": None, "width": None, "height": None, "ocrWidth": None,
            "ocrHeight": None, "lines": None, "words": None, "truncated": None,
            "error": None, "processedAt": None}


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def load_pages(data: bytes, params: dict) -> tuple:
    """(tipo, páginas, total). Levanta OcrError para formatos não suportados."""
    kind = sniff_type(data)
    if kind is None:
        raise OcrError("Unsupported file type. Use PNG, JPEG, WebP, GIF, BMP, TIFF or PDF.")
    if kind == "pdf":
        pages, total = pdf_pages(data, params["maxPagesPerFile"], params["pdfDpi"])
    else:
        pages, total = image_pages(data, params["maxPagesPerFile"])
    return kind, pages, total


async def process_url(url: str, params: dict, client: Any,
                      runner: Optional[Callable] = None) -> list:
    """Um arquivo -> lista de registros (um por página)."""
    rec = base_record(url)
    rec["languages"] = "+".join(params["languages"])
    try:
        data, final_url, headers = await download(client, url, params["maxFileSizeMb"] * 1024 * 1024)
        rec.update(finalUrl=final_url, fileName=file_name_from(final_url, headers),
                   fileSizeBytes=len(data), sha256=hashlib.sha256(data).hexdigest())
        kind, pages, total = await asyncio.to_thread(load_pages, data, params)
        rec.update(fileType=kind, pageCount=total, truncated=len(pages) < total)
    except OcrError as exc:
        rec.update(error=str(exc), processedAt=_now())
        return [rec]
    except Exception as exc:  # erros de rede do httpx e afins
        name = type(exc).__name__
        rec.update(error="Timeout while downloading the file." if "Timeout" in name
                   else f"Download failed: {name}.", processedAt=_now())
        return [rec]

    out = []
    for number, img in pages:
        page_rec = dict(rec, page=number)
        try:
            # Tesseract e Pillow usam CPU: rodam fora do loop para não travar os downloads
            page_rec.update(await asyncio.to_thread(ocr_page, img, params, runner))
            if not page_rec["wordCount"]:
                page_rec["error"] = "No text recognized on this page."
        except OcrError as exc:
            page_rec["error"] = str(exc)
        page_rec["processedAt"] = _now()
        out.append(page_rec)
    return out


async def fetch_records(params: dict, client: Any, log: Optional[Callable[[str], None]] = None,
                        runner: Optional[Callable] = None) -> AsyncIterator[dict]:
    """Processa os arquivos com concorrência limitada; devolve páginas na ordem de conclusão."""
    sem = asyncio.Semaphore(params["maxConcurrency"])

    async def run(u):
        async with sem:
            if log:
                log(f"Processing {u}")
            return await process_url(u, params, client, runner)

    tasks = [asyncio.create_task(run(u)) for u in params["startUrls"]]
    try:
        for fut in asyncio.as_completed(tasks):
            for rec in await fut:
                yield rec
    finally:
        for t in tasks:
            if not t.done():
                t.cancel()


def is_billable(rec: dict) -> bool:
    return not rec.get("error") and bool(rec.get("wordCount"))


def summarize(records: Iterable[dict]) -> str:
    recs = list(records)
    ok = sum(1 for r in recs if is_billable(r))
    return f"{ok} pages with text, {len(recs) - ok} without text or failed (not charged)."

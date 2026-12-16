import asyncio
import io
import shutil
import subprocess

import pytest
from PIL import Image, ImageDraw, ImageFont

from src.core import (InputError, OcrError, fetch_records, file_name_from, image_pages,
                      is_billable, load_pages, normalize_languages, parse_tsv, pdf_pages,
                      prepare_image, process_url, run_tesseract, sniff_type, summarize,
                      tesseract_cmd, validate_input)

HAS_TESSERACT = shutil.which("tesseract") is not None


# ------------------------------------------------------------ arquivos de teste

def text_image(lines=("HELLO WORLD", "INVOICE 2026"), size=(900, 300), mode="RGB"):
    img = Image.new(mode, size, "white" if mode != "RGBA" else (255, 255, 255, 0))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.load_default(size=56)
    except TypeError:  # Pillow antigo sem fonte escalável
        font = ImageFont.load_default()
    for i, line in enumerate(lines):
        draw.text((30, 30 + i * 100), line, fill="black", font=font)
    return img


def to_bytes(img, fmt, **kw):
    buf = io.BytesIO()
    img.save(buf, format=fmt, **kw)
    return buf.getvalue()


def scanned_pdf(n=2):
    pages = [text_image((f"PAGE {i + 1} SCANNED",), size=(1240, 400)) for i in range(n)]
    buf = io.BytesIO()
    pages[0].save(buf, format="PDF", save_all=True, append_images=pages[1:], resolution=150)
    return buf.getvalue()


TSV = "\n".join([
    "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext",
    "1\t1\t0\t0\t0\t0\t0\t0\t900\t300\t-1\t",
    "2\t1\t1\t0\t0\t0\t30\t30\t400\t60\t-1\t",
    "4\t1\t1\t1\t1\t0\t30\t30\t400\t60\t-1\t",
    "5\t1\t1\t1\t1\t1\t30\t30\t180\t60\t96.5\tHELLO",
    "5\t1\t1\t1\t1\t2\t230\t32\t200\t58\t91.5\tWORLD",
    "5\t1\t1\t1\t2\t1\t30\t130\t200\t60\t88\tsecond",
    "5\t1\t1\t1\t2\t2\t240\t130\t10\t60\t-1\t ",
    "5\t1\t2\t1\t1\t1\t30\t230\t300\t60\t80\tINVOICE",
])


# ------------------------------------------------------------ cliente e Tesseract falsos

class FakeResp:
    def __init__(self, url, status, body, headers):
        self.url, self.status_code, self._body, self.headers = url, status, body, headers

    async def aiter_bytes(self):
        for i in range(0, len(self._body), 4096):
            yield self._body[i:i + 4096]


class FakeStream:
    def __init__(self, resp):
        self.resp = resp

    async def __aenter__(self):
        if isinstance(self.resp, Exception):
            raise self.resp
        return self.resp

    async def __aexit__(self, *a):
        return False


class FakeClient:
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def stream(self, method, url, follow_redirects=True):
        self.calls.append(url)
        r = self.routes.get(url)
        if r is None:
            return FakeStream(FakeResp(url, 404, b"not found", {}))
        if isinstance(r, Exception):
            return FakeStream(r)
        status, body, headers = r
        return FakeStream(FakeResp(url, status, body, headers))


class Proc:
    def __init__(self, out=b"", code=0, err=b""):
        self.stdout, self.returncode, self.stderr = out, code, err


def fake_runner(tsv=TSV):
    calls = []

    def runner(cmd, **kw):
        calls.append((cmd, kw))
        return Proc(tsv.encode())
    runner.calls = calls
    return runner


def run(coro):
    return asyncio.run(coro)


def params(**extra):
    return validate_input({"startUrls": ["https://ex.com/a.png"], **extra})


# ------------------------------------------------------------ entrada

def test_input_defaults_normalize_and_dedupe():
    p = validate_input({"startUrls": ["ex.com/a.png", {"url": "https://ex.com/a.png"}, " ", "https://ex.com/b.pdf"]})
    assert p["startUrls"] == ["https://ex.com/a.png", "https://ex.com/b.pdf"]
    assert p["languages"] == ["eng"] and p["segmentation"] == "auto" and p["outputDetail"] == "text"
    assert p["maxResults"] == 100 and p["maxPagesPerFile"] == 20 and p["pdfDpi"] == 200
    assert p["preprocess"] is True


@pytest.mark.parametrize("raw", [
    {},
    {"startUrls": ["ftp://ex.com/a.png"]},
    {"startUrls": ["https://ex.com/a.png"], "maxResults": 0},
    {"startUrls": ["https://ex.com/a.png"], "maxResults": "many"},
    {"startUrls": ["https://ex.com/a.png"], "pdfDpi": 1000},
    {"startUrls": ["https://ex.com/a.png"], "segmentation": "magic"},
    {"startUrls": ["https://ex.com/a.png"], "outputDetail": "everything"},
    {"startUrls": ["https://ex.com/a.png"], "languages": ["klingon"]},
])
def test_input_errors(raw):
    with pytest.raises(InputError):
        validate_input(raw)


def test_languages_aliases_combined_and_limit():
    assert normalize_languages(["en", "Portuguese", "eng+spa", "pt"]) == ["eng", "por", "spa"]
    assert normalize_languages("zh-CN") == ["chi_sim"]
    assert normalize_languages(None) == ["eng"]
    with pytest.raises(InputError):
        normalize_languages(["en", "pt", "es", "fr", "de"])


# ------------------------------------------------------------ tipos e imagens

def test_sniff_type_by_magic_bytes():
    img = text_image(size=(50, 20))
    assert sniff_type(to_bytes(img, "PNG")) == "png"
    assert sniff_type(to_bytes(img, "JPEG")) == "jpeg"
    assert sniff_type(to_bytes(img, "WEBP")) == "webp"
    assert sniff_type(to_bytes(img, "GIF")) == "gif"
    assert sniff_type(to_bytes(img, "BMP")) == "bmp"
    assert sniff_type(to_bytes(img, "TIFF")) == "tiff"
    assert sniff_type(scanned_pdf(1)) == "pdf"
    assert sniff_type(b"<html>not an image</html>") is None


def test_prepare_image_flattens_alpha_and_scales():
    small = Image.new("RGBA", (200, 100), (0, 0, 0, 0))
    out = prepare_image(small)
    assert out.mode == "L" and out.size == (400, 200)          # ampliada 2x, fundo branco
    assert out.getpixel((10, 10)) == 255
    assert prepare_image(small, preprocess=False).size == (200, 100)
    big = Image.new("RGB", (7000, 3500), "white")
    assert max(prepare_image(big).size) == 6000


def test_image_pages_multi_page_tiff_and_gif_first_frame():
    frames = [text_image((f"P{i}",), size=(100, 50)) for i in range(3)]
    buf = io.BytesIO()
    frames[0].save(buf, format="TIFF", save_all=True, append_images=frames[1:])
    pages, total = image_pages(buf.getvalue(), max_pages=2)
    assert total == 3 and [n for n, _ in pages] == [1, 2]
    gif = io.BytesIO()
    frames[0].save(gif, format="GIF", save_all=True, append_images=frames[1:])
    pages, total = image_pages(gif.getvalue(), max_pages=10)
    assert total == 1 and len(pages) == 1


def test_image_pages_errors():
    with pytest.raises(OcrError, match="Could not read the image"):
        image_pages(b"\x89PNG\r\n\x1a\nbroken", 5)


def test_image_bomb_is_rejected(monkeypatch):
    import src.core as core
    monkeypatch.setattr(core.Image, "MAX_IMAGE_PIXELS", 1000)
    data = to_bytes(Image.new("L", (100, 100), 255), "PNG")
    with pytest.raises(OcrError, match="too large"):
        image_pages(data, 1)


def test_pdf_pages_render_and_limit():
    pages, total = pdf_pages(scanned_pdf(3), max_pages=2, dpi=100)
    assert total == 3 and [n for n, _ in pages] == [1, 2]
    assert pages[0][1].size[0] > 100


def test_pdf_pages_errors():
    with pytest.raises(OcrError, match="Could not read the PDF"):
        pdf_pages(b"%PDF-1.4\nnot really a pdf", 5, 100)


def test_load_pages_rejects_unknown_type():
    with pytest.raises(OcrError, match="Unsupported file type"):
        load_pages(b"just text", params())


# ------------------------------------------------------------ Tesseract

def test_tesseract_cmd():
    assert tesseract_cmd(["eng", "por"], 6) == [
        "tesseract", "stdin", "stdout", "-l", "eng+por", "--psm", "6",
        "-c", "preserve_interword_spaces=1", "tsv"]


def test_parse_tsv_groups_lines_paragraphs_and_confidence():
    out = parse_tsv(TSV)
    assert out["text"] == "HELLO WORLD\nsecond\n\nINVOICE"
    assert [ln["text"] for ln in out["lines"]] == ["HELLO WORLD", "second", "INVOICE"]
    assert out["lines"][0]["bbox"] == {"left": 30, "top": 30, "width": 400, "height": 60}
    assert out["lines"][0]["confidence"] == 94.0
    assert len(out["words"]) == 4 and out["meanConfidence"] == 89.0


def test_parse_tsv_empty_and_bad_header():
    assert parse_tsv("")["text"] == ""
    header_only = TSV.splitlines()[0]
    assert parse_tsv(header_only) == {"text": "", "lines": [], "words": [], "meanConfidence": None}
    with pytest.raises(OcrError):
        parse_tsv("foo\tbar\n1\t2")


def test_run_tesseract_errors():
    img = Image.new("L", (10, 10), 255)
    with pytest.raises(OcrError, match="OCR failed: bad lang"):
        run_tesseract(img, ["eng"], 3, runner=lambda *a, **k: Proc(code=1, err=b"warn\nbad lang"))

    def timeout(*a, **k):
        raise subprocess.TimeoutExpired("tesseract", 1)
    with pytest.raises(OcrError, match="longer than"):
        run_tesseract(img, ["eng"], 3, runner=timeout)

    def missing(*a, **k):
        raise FileNotFoundError("tesseract")
    with pytest.raises(OcrError, match="not installed"):
        run_tesseract(img, ["eng"], 3, runner=missing)


def test_run_tesseract_sends_png_and_limits_threads():
    r = fake_runner()
    run_tesseract(Image.new("L", (10, 10), 255), ["eng"], 3, runner=r)
    cmd, kw = r.calls[0]
    assert kw["input"].startswith(b"\x89PNG") and kw["env"]["OMP_THREAD_LIMIT"] == "1"


# ------------------------------------------------------------ fluxo por URL

def test_file_name_from_header_and_url():
    assert file_name_from("https://ex.com/x/scan%201.png") == "scan 1.png"
    assert file_name_from("https://ex.com/", {"content-disposition": 'attachment; filename="r.pdf"'}) == "r.pdf"


def test_process_url_image_success_and_detail_levels():
    png = to_bytes(text_image(), "PNG")
    client = FakeClient({"https://ex.com/a.png": (200, png, {"content-type": "image/png"})})
    recs = run(process_url("https://ex.com/a.png", params(), client, fake_runner()))
    assert len(recs) == 1
    r = recs[0]
    assert r["fileType"] == "png" and r["page"] == 1 and r["pageCount"] == 1
    assert r["text"].startswith("HELLO WORLD") and r["wordCount"] == 4 and r["error"] is None
    assert r["lines"] is None and r["words"] is None and r["truncated"] is False
    assert len(r["sha256"]) == 64 and r["languages"] == "eng" and is_billable(r)

    recs = run(process_url("https://ex.com/a.png", params(outputDetail="words"), client, fake_runner()))
    assert len(recs[0]["lines"]) == 3 and len(recs[0]["words"]) == 4


def test_process_url_no_text_is_free():
    header = TSV.splitlines()[0]
    png = to_bytes(Image.new("L", (300, 300), 255), "PNG")
    client = FakeClient({"https://ex.com/a.png": (200, png, {})})
    r = run(process_url("https://ex.com/a.png", params(), client, fake_runner(header)))[0]
    assert r["error"] == "No text recognized on this page." and not is_billable(r)


def test_process_url_failures_are_single_free_records():
    client = FakeClient({
        "https://ex.com/html": (200, b"<html></html>", {}),
        "https://ex.com/big.png": (200, b"x", {"content-length": str(50 * 1024 * 1024)}),
        "https://ex.com/net.png": ConnectionError("boom"),
    })
    p = params()
    cases = {
        "https://ex.com/html": "Unsupported file type",
        "https://ex.com/big.png": "larger than the 20 MB limit",
        "https://ex.com/net.png": "Download failed: ConnectionError",
        "https://ex.com/missing.png": "HTTP 404",
    }
    for url, msg in cases.items():
        recs = run(process_url(url, p, client, fake_runner()))
        assert len(recs) == 1 and msg in recs[0]["error"] and not is_billable(recs[0])


def test_stream_size_cap_without_content_length():
    big = b"\x89PNG\r\n\x1a\n" + b"0" * (2 * 1024 * 1024)
    client = FakeClient({"https://ex.com/a.png": (200, big, {})})
    r = run(process_url("https://ex.com/a.png", params(maxFileSizeMb=1), client, fake_runner()))[0]
    assert "larger than the 1 MB limit" in r["error"]


def test_process_url_pdf_one_record_per_page_and_truncation():
    client = FakeClient({"https://ex.com/s.pdf": (200, scanned_pdf(3), {})})
    recs = run(process_url("https://ex.com/s.pdf", params(maxPagesPerFile=2, pdfDpi=72), client, fake_runner()))
    assert [r["page"] for r in recs] == [1, 2]
    assert all(r["fileType"] == "pdf" and r["pageCount"] == 3 and r["truncated"] for r in recs)


def test_fetch_records_yields_all_pages_and_failures():
    png = to_bytes(text_image(), "PNG")
    p = validate_input({"startUrls": ["https://ex.com/a.png", "https://ex.com/s.pdf", "https://ex.com/x"],
                        "pdfDpi": 72, "maxConcurrency": 2})
    client = FakeClient({"https://ex.com/a.png": (200, png, {}),
                         "https://ex.com/s.pdf": (200, scanned_pdf(2), {})})

    async def collect():
        return [r async for r in fetch_records(p, client, runner=fake_runner())]
    recs = run(collect())
    assert len(recs) == 4 and sum(is_billable(r) for r in recs) == 3
    assert summarize(recs) == "3 pages with text, 1 without text or failed (not charged)."


# ------------------------------------------------------------ Tesseract de verdade

@pytest.mark.skipif(not HAS_TESSERACT, reason="tesseract não instalado (roda na imagem Docker)")
def test_real_ocr_on_image():
    png = to_bytes(text_image(), "PNG")
    client = FakeClient({"https://ex.com/a.png": (200, png, {})})
    r = run(process_url("https://ex.com/a.png", params(outputDetail="lines"), client))[0]
    assert r["error"] is None, r["error"]
    assert "HELLO" in r["text"].upper() and "INVOICE" in r["text"].upper()
    assert r["meanConfidence"] > 60 and len(r["lines"]) >= 2


@pytest.mark.skipif(not HAS_TESSERACT, reason="tesseract não instalado (roda na imagem Docker)")
def test_real_ocr_on_scanned_pdf():
    client = FakeClient({"https://ex.com/s.pdf": (200, scanned_pdf(2), {})})
    recs = run(process_url("https://ex.com/s.pdf", params(), client))
    assert [r["page"] for r in recs] == [1, 2]
    assert "PAGE 2" in recs[1]["text"].upper()

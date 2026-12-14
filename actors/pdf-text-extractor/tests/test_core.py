import asyncio
import io

import pytest
from pypdf import PdfReader, PdfWriter

from src.core import (InputError, clean_text, extract_pdf, fetch_records, file_name_from,
                      parse_page_range, pdf_date, process_url, select_pages, validate_input)


# ------------------------------------------------------------ PDFs de teste

def make_pdf(pages, info=None):
    """PDF mínimo válido com uma linha de texto (Helvetica) por página."""
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", None,
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for text in pages:
        lines = text.split("\n")
        ops = ["BT /F1 12 Tf 72 720 Td 14 TL"]
        for ln in lines:
            esc = ln.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            ops.append(f"({esc}) Tj T*")
        ops.append("ET")
        stream = "\n".join(ops)
        objs.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
        content_id = len(objs)
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                    f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>")
        kids.append(f"{len(objs)} 0 R")
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    info_ref = ""
    if info:
        entries = " ".join(f"/{k} ({v})" for k, v in info.items())
        objs.append(f"<< {entries} >>")
        info_ref = f" /Info {len(objs)} 0 R"
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(out.tell())
        out.write(f"{i} 0 obj\n{body}\nendobj\n".encode("latin-1"))
    xref = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R{info_ref} >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


def blank_pdf(n=2):
    w = PdfWriter()
    for _ in range(n):
        w.add_blank_page(612, 792)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def encrypted_pdf():
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(make_pdf(["Secret quarterly numbers here"]))))
    w.encrypt(user_password="s3cret", owner_password="owner", algorithm="AES-128")
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


PARAMS = validate_input({"startUrls": ["https://ex.com/a.pdf"]})


# ------------------------------------------------------------ cliente falso

class FakeResp:
    def __init__(self, url, status, body, headers):
        self.url, self.status_code, self._body = url, status, body
        self.headers = headers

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


def run(coro):
    return asyncio.run(coro)


# ------------------------------------------------------------ entrada

def test_input_normalizes_and_dedupes():
    p = validate_input({"startUrls": [{"url": "ex.com/a.pdf"}, "https://ex.com/a.pdf", " ", "http://b.org/x.pdf"]})
    assert p["startUrls"] == ["https://ex.com/a.pdf", "http://b.org/x.pdf"]
    assert p["maxResults"] == 100 and p["maxPagesPerPdf"] == 500 and p["pageRanges"] is None
    assert p["includePages"] and p["includeMetadata"] and p["includeText"]


def test_input_requires_urls_and_bounds():
    with pytest.raises(InputError):
        validate_input({"startUrls": []})
    with pytest.raises(InputError):
        validate_input({"startUrls": ["ftp://ex.com/a.pdf"]})
    with pytest.raises(InputError):
        validate_input({"startUrls": ["ex.com/a.pdf"], "maxResults": 0})
    with pytest.raises(InputError):
        validate_input({"startUrls": ["ex.com/a.pdf"], "maxFileSizeMb": 500})
    with pytest.raises(InputError):
        validate_input({"startUrls": ["ex.com/a.pdf"], "maxConcurrency": "many"})


def test_page_range_parsing_and_selection():
    assert parse_page_range("") is None
    r = parse_page_range("1-2, 5, 9-")
    assert r == [(1, 2), (5, 5), (9, None)]
    assert select_pages(r, 10, 100) == [0, 1, 4, 8, 9]
    assert select_pages(parse_page_range("3,1-3"), 5, 100) == [2, 0, 1]
    assert select_pages(None, 4, 2) == [0, 1]
    assert select_pages(parse_page_range("20-30"), 5, 100) == []
    for bad in ("0-2", "5-3", "a", "1--2"):
        with pytest.raises(InputError):
            parse_page_range(bad)


# ------------------------------------------------------------ texto

def test_clean_text_joins_hyphens_and_collapses_space():
    raw = "Infor-\nmation   retrieval\x00\r\n\r\n\r\n\r\nNext  paraﬁx"
    assert clean_text(raw) == "Information retrieval\n\nNext parafix"
    assert clean_text("") == "" and clean_text(None) == ""


def test_pdf_date_parsing():
    assert pdf_date("D:20231105143000+01'00'") == "2023-11-05T14:30:00+01:00"
    assert pdf_date("D:20240102") == "2024-01-02T00:00:00"
    assert pdf_date("D:20240102120000Z") == "2024-01-02T12:00:00Z"
    assert pdf_date("garbage") is None and pdf_date(None) is None
    assert pdf_date("D:20241399") is None


def test_file_name_from_header_and_url():
    assert file_name_from("https://ex.com/docs/Annual%20Report.pdf") == "Annual Report.pdf"
    assert file_name_from("https://ex.com/dl?id=3", {"content-disposition": 'attachment; filename="r.pdf"'}) == "r.pdf"
    assert file_name_from("https://ex.com/") == "document.pdf"


# ------------------------------------------------------------ extração

def test_extract_text_pages_and_metadata_without_author():
    data = make_pdf(["Hello PDF world, page one text.", "Second page has more words here."],
                    info={"Title": "Test Doc", "Author": "Jane Roe", "Producer": "unit",
                          "CreationDate": "D:20240102030405Z"})
    rec = extract_pdf(data, PARAMS)
    assert rec["pageCount"] == 2 and rec["pagesExtracted"] == 2 and rec["pagesWithoutText"] == 0
    assert "Hello PDF world" in rec["text"] and "Second page" in rec["text"]
    assert [p["page"] for p in rec["pages"]] == [1, 2]
    assert rec["wordCount"] == len(rec["text"].split())
    assert rec["metadata"]["title"] == "Test Doc"
    assert rec["metadata"]["creationDate"] == "2024-01-02T03:04:05Z"
    assert "author" not in rec["metadata"] and "Jane" not in str(rec)
    assert rec["truncated"] is False


def test_extract_respects_page_range_and_max_pages():
    data = make_pdf([f"This is the content of page number {i}." for i in range(1, 6)])
    p = validate_input({"startUrls": ["ex.com/a.pdf"], "pageRange": "2-4", "maxPagesPerPdf": 2})
    rec = extract_pdf(data, p)
    assert [x["page"] for x in rec["pages"]] == [2, 3]
    assert "page number 2" in rec["text"] and "page number 4" not in rec["text"]
    assert rec["truncated"] is True and rec["pageCount"] == 5


def test_extract_optional_fields_off():
    p = validate_input({"startUrls": ["ex.com/a.pdf"], "includePages": False,
                        "includeMetadata": False, "includeText": False})
    rec = extract_pdf(make_pdf(["Some text that is long enough to count."]), p)
    assert rec["pages"] is None and rec["metadata"] is None and rec["text"] is None
    assert rec["charCount"] > 20


@pytest.mark.parametrize("data,msg", [
    (b"<html>not a pdf</html>", "did not return a PDF"),
    (b"%PDF-1.4\n garbage without structure", "Could not read"),
])
def test_extract_rejects_non_pdf_and_corrupt(data, msg):
    from src.core import PdfError
    with pytest.raises(PdfError, match=msg):
        extract_pdf(data, PARAMS)


def test_extract_scanned_and_encrypted_are_errors():
    from src.core import PdfError
    with pytest.raises(PdfError, match="No text layer"):
        extract_pdf(blank_pdf(), PARAMS)
    with pytest.raises(PdfError, match="password"):
        extract_pdf(encrypted_pdf(), PARAMS)


def test_extract_range_outside_document():
    from src.core import PdfError
    p = validate_input({"startUrls": ["ex.com/a.pdf"], "pageRange": "9-"})
    with pytest.raises(PdfError, match="outside the document"):
        extract_pdf(make_pdf(["Only one page of text in this file."]), p)


# ------------------------------------------------------------ download e fluxo

def test_process_url_success_and_errors():
    good = make_pdf(["A perfectly normal page of selectable text."])
    client = FakeClient({
        "https://ex.com/a.pdf": (200, good, {"content-type": "application/pdf"}),
        "https://ex.com/big.pdf": (200, good, {"content-length": str(10 * 1024 * 1024)}),
        "https://ex.com/page": (200, b"<html></html>", {"content-type": "text/html"}),
        "https://ex.com/down.pdf": RuntimeError("ConnectError"),
    })
    p = validate_input({"startUrls": ["ex.com/a.pdf"], "maxFileSizeMb": 1})
    ok = run(process_url("https://ex.com/a.pdf", p, client))
    assert ok["error"] is None and ok["fileName"] == "a.pdf" and len(ok["sha256"]) == 64
    assert ok["fileSizeBytes"] == len(good) and ok["extractedAt"]
    assert "perfectly normal" in ok["text"]
    assert "larger than the 1 MB" in run(process_url("https://ex.com/big.pdf", p, client))["error"]
    assert "did not return a PDF" in run(process_url("https://ex.com/page", p, client))["error"]
    assert run(process_url("https://ex.com/missing.pdf", p, client))["error"] == "HTTP 404"
    assert "Download failed" in run(process_url("https://ex.com/down.pdf", p, client))["error"]


def test_stream_size_cap_without_content_length():
    big = b"%PDF-1.4\n" + b"0" * (1024 * 1024 + 10)
    client = FakeClient({"https://ex.com/x.pdf": (200, big, {})})
    p = validate_input({"startUrls": ["ex.com/x.pdf"], "maxFileSizeMb": 1})
    assert "larger than" in run(process_url("https://ex.com/x.pdf", p, client))["error"]


def test_fetch_records_respects_max_results_and_keeps_failures():
    good = make_pdf(["Text page for the bulk extraction test run."])
    routes = {f"https://ex.com/{i}.pdf": (200, good, {}) for i in range(5)}
    routes["https://ex.com/1.pdf"] = (500, b"", {})
    client = FakeClient(routes)
    p = validate_input({"startUrls": list(routes), "maxResults": 3, "maxConcurrency": 2})

    async def collect():
        return [r async for r in fetch_records(p, client)]

    recs = run(collect())
    assert len(recs) == 3 and len(client.calls) == 3
    assert sum(1 for r in recs if r["error"]) == 1
    assert {r["url"] for r in recs} == {f"https://ex.com/{i}.pdf" for i in range(3)}

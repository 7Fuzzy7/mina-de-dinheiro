import asyncio
import hashlib
import socket

import httpx
import pytest

from src.core import (BLOCK_BYTES, InputError, KeyAllocator, billed_blocks, classify, download_all,
                      ensure_public, file_name_for, get_path, is_html, is_public_ip, normalize_url,
                      targets_from_items, validate_input, _parse_path, BlockedAddress)

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100
PDF = b"%PDF-1.4\n" + b"x" * 500


def run(coro):
    return asyncio.run(coro)


async def public_resolver(host):
    if host.endswith("nx.test"):
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
    if host == "evil.test":
        return ["169.254.169.254"]
    return ["93.184.215.14"]


async def no_sleep(_secs):
    return None


def default_handler(request):
    path = request.url.path
    if path == "/img.png":
        return httpx.Response(200, headers={"content-type": "image/png"}, content=PNG)
    if path == "/doc":
        return httpx.Response(200, headers={"content-type": "application/pdf",
                                            "content-disposition": 'attachment; filename="report 2026.pdf"'},
                              content=PDF)
    if path == "/page":
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"},
                              content=b"<!doctype html><html><body>hi</body></html>")
    if path == "/missing":
        return httpx.Response(404, content=b"not found")
    if path == "/redirect":
        return httpx.Response(302, headers={"location": "/img.png"})
    if path == "/to-metadata":
        return httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data"})
    if path == "/big":
        return httpx.Response(200, headers={"content-type": "application/zip"}, content=b"z" * (2 * 1024 * 1024))
    if path == "/empty":
        return httpx.Response(200, headers={"content-type": "image/png"}, content=b"")
    return httpx.Response(200, headers={"content-type": "application/octet-stream"}, content=b"data")


def collect(raw, handler=default_handler, resolver=public_resolver):
    params = validate_input(raw)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return [r async for r in download_all(params["targets"], params, client, log=lambda m: None,
                                                  resolver=resolver, sleep=no_sleep)]
    return sorted(run(go()), key=lambda r: r["index"])


# ------------------------------------------------------------ entrada

def test_requires_some_source():
    with pytest.raises(InputError):
        validate_input({})
    with pytest.raises(InputError):
        validate_input({"urls": [""]})


def test_defaults():
    p = validate_input({"urls": ["files.test/a.png", {"url": "https://files.test/b.pdf", "fileName": "b"}]})
    assert [t["url"] for t in p["targets"]] == ["files.test/a.png", "https://files.test/b.pdf"]
    assert p["targets"][1]["fileName"] == "b"
    assert p["maxResults"] == 1000 and p["maxFileSizeMb"] == 50 and p["maxConcurrency"] == 5
    assert p["dedupe"] is True and p["allowHtml"] is False and p["createZip"] is False


def test_dataset_only_defaults_url_field():
    p = validate_input({"datasetId": "aBcD1234efGh5678i"})
    assert p["urlFields"] == ["url"] and p["targets"] == []


@pytest.mark.parametrize("raw", [
    {"urls": ["a.test"], "maxFileSizeMb": 101},
    {"urls": ["a.test"], "maxConcurrency": 0},
    {"urls": ["a.test"], "fileTypes": ["images"]},
    {"urls": ["a.test"], "keyPrefix": "bad/prefix"},
    {"datasetId": "abc", "urlFields": ["images[x]"]},
    {"datasetId": "not a valid id!"},
])
def test_rejects_bad_input(raw):
    with pytest.raises(InputError):
        validate_input(raw)


def test_normalize_url():
    assert normalize_url("example.com/x.png") == "https://example.com/x.png"
    assert normalize_url("//cdn.test/a.jpg") == "https://cdn.test/a.jpg"
    with pytest.raises(InputError):
        normalize_url("ftp://x.test/file")


# ------------------------------------------------------------ dataset

def test_paths_and_dataset_targets():
    items = [
        {"url": "https://a.test/1.jpg", "sku": "A1"},
        {"images": ["https://a.test/2.jpg", "https://a.test/3.jpg"], "sku": "B2"},
        {"media": [{"url": "https://a.test/4.png"}, {"src": "https://a.test/5.png"}, {"other": 1}]},
        {"nested": {"photo": {"url": "https://a.test/6.gif"}}},
        {"nothing": True},
    ]
    assert _parse_path("images[*].url") == ["images", "*", "url"]
    assert get_path(items[1], _parse_path("images[1]")) == ["https://a.test/3.jpg"]
    t = targets_from_items(items, ["url", "images", "media[*]", "nested.photo.url"], "sku")
    assert [x["url"] for x in t] == [f"https://a.test/{n}" + e for n, e in
                                     [(1, ".jpg"), (2, ".jpg"), (3, ".jpg"), (4, ".png"), (5, ".png"), (6, ".gif")]]
    assert t[0]["fileName"] == "A1" and t[1]["fileName"] == "B2_1" and t[2]["fileName"] == "B2_2"
    assert [x["sourceItem"] for x in t] == [0, 1, 1, 2, 2, 3]


# ------------------------------------------------------------ nomes, tipos e cobrança

def test_classify_and_html():
    assert classify("image/webp", "x") == "image"
    assert classify("application/pdf", "") == "pdf"
    assert classify("application/octet-stream", "data.xlsx") == "spreadsheet"
    assert classify("", "song.mp3") == "audio"
    assert classify("application/x-unknown", "blob") == "other"
    assert is_html("text/html; charset=utf-8", b"")
    assert is_html("", b"  <!DOCTYPE html><html>")
    assert not is_html("image/png", PNG)


def test_file_names():
    assert file_name_for("https://x.test/a/photo%20one.JPG?v=2", "image/jpeg", None) == "photo-one.JPG"
    assert file_name_for("https://x.test/download", "application/pdf", None,
                         'attachment; filename="Q4 report.pdf"') == "Q4-report.pdf"
    assert file_name_for("https://x.test/", "image/jpeg", None) == "file.jpg"
    assert file_name_for("https://x.test/a.png", "image/png", "SKU 12/front") == "front.png"
    assert file_name_for("https://x.test/../../etc/passwd", "text/plain", None) == "passwd.txt"


def test_key_allocator_unique_and_valid():
    k = KeyAllocator("run1")
    assert k.allocate("a.png") == "run1-a.png"
    assert k.allocate("a.png") == "run1-a-2.png"
    assert k.allocate("A.png") == "run1-A-3.png"
    plain = KeyAllocator()
    assert plain.allocate("INPUT") == "INPUT-2"
    assert len(plain.allocate("x" * 400 + ".jpg")) <= 250


def test_billed_blocks():
    assert billed_blocks(1) == 1
    assert billed_blocks(BLOCK_BYTES) == 1
    assert billed_blocks(BLOCK_BYTES + 1) == 2
    assert billed_blocks(3 * BLOCK_BYTES) == 3


# ------------------------------------------------------------ rede

def test_public_ip_rules():
    assert is_public_ip("93.184.215.14")
    for ip in ("127.0.0.1", "10.1.2.3", "192.168.0.1", "169.254.169.254", "::1", "::ffff:10.0.0.1"):
        assert not is_public_ip(ip)
    with pytest.raises(BlockedAddress):
        run(ensure_public("http://localhost/x", public_resolver))


def test_downloads_files_and_hashes():
    recs = collect({"urls": ["https://files.test/img.png", "https://files.test/doc"]})
    a, b = recs
    assert a["status"] == "downloaded" and a["fileType"] == "image" and a["fileName"] == "img.png"
    assert a["sizeBytes"] == len(PNG) and a["sha256"] == hashlib.sha256(PNG).hexdigest()
    assert a["content"] == PNG and a["blocks"] == 1 and a["error"] is None
    assert b["fileName"] == "report-2026.pdf" and b["fileType"] == "pdf" and b["key"] == "report-2026.pdf"


def test_failures_are_not_charged():
    recs = collect({"urls": ["https://files.test/missing", "https://files.test/page", "https://nx.test/a.png",
                             "https://evil.test/a.png", "https://files.test/to-metadata", "notaurl://x",
                             "https://files.test/empty"], "maxRetries": 0})
    assert [r["status"] for r in recs] == ["rejected", "rejected", "failed", "blocked", "blocked", "invalid",
                                           "rejected"]
    assert all("not charged" in r["error"] and "content" not in r for r in recs)
    assert "HTTP 404" in recs[0]["error"] and "web page" in recs[1]["error"]


def test_allow_html_saves_page():
    rec = collect({"urls": ["https://files.test/page"], "allowHtml": True})[0]
    assert rec["status"] == "downloaded" and rec["fileName"] == "page.html"


def test_redirect_followed_and_size_limit():
    recs = collect({"urls": ["https://files.test/redirect", "https://files.test/big"], "maxFileSizeMb": 1})
    assert recs[0]["status"] == "downloaded" and recs[0]["finalUrl"] == "https://files.test/img.png"
    assert recs[1]["status"] == "rejected" and "maxFileSizeMb" in recs[1]["error"]


def test_type_filter_and_dedupe():
    recs = collect({"urls": ["https://files.test/img.png", "files.test/img.png", "https://files.test/doc"],
                    "fileTypes": ["pdf"]})
    assert [r["status"] for r in recs] == ["filtered", "duplicate", "downloaded"]
    recs = collect({"urls": ["https://files.test/img.png", "https://files.test/img.png"], "dedupe": False})
    assert [r["status"] for r in recs] == ["downloaded", "downloaded"]
    assert recs[0]["key"] != recs[1]["key"]


def test_retries_on_503_then_succeeds():
    calls = {"n": 0}

    def flaky(request):
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(503, headers={"retry-after": "1"})
        return httpx.Response(200, headers={"content-type": "image/png"}, content=PNG)
    rec = collect({"urls": ["https://files.test/x.png"], "maxRetries": 2}, handler=flaky)[0]
    assert rec["status"] == "downloaded" and rec["attempts"] == 3


def test_retries_exhausted_not_charged():
    rec = collect({"urls": ["https://files.test/x.png"], "maxRetries": 1},
                  handler=lambda r: httpx.Response(429))[0]
    assert rec["status"] == "failed" and rec["attempts"] == 2 and rec["httpStatus"] == 429


def test_max_results_and_concurrency_window():
    urls = [f"https://files.test/f{n}.bin" for n in range(12)]
    recs = collect({"urls": urls, "maxResults": 10, "maxConcurrency": 3})
    assert len(recs) == 10 and [r["index"] for r in recs] == list(range(10))
    assert all(r["status"] == "downloaded" for r in recs)


def test_octet_stream_gets_type_from_extension():
    rec = collect({"urls": ["https://files.test/report.pdf", "https://files.test/blob"]})
    assert rec[0]["contentType"] == "application/pdf" and rec[0]["fileType"] == "pdf"
    assert rec[1]["contentType"] == "application/octet-stream" and rec[1]["fileType"] == "other"


def test_file_name_from_input_and_dataset_name():
    rec = collect({"urls": [{"url": "https://files.test/img.png", "fileName": "product 7"}]})[0]
    assert rec["fileName"] == "product-7.png"


def test_chosen_name_without_extension_keeps_url_extension_on_octet_stream():
    def handler(request):
        return httpx.Response(200, headers={"content-type": "application/octet-stream"}, content=PDF)
    rec = collect({"urls": [{"url": "https://files.test/files/report.pdf", "fileName": "sku-9"}],
                   "fileTypes": ["pdf"]}, handler=handler)[0]
    assert rec["status"] == "downloaded" and rec["fileName"] == "sku-9.pdf" and rec["fileType"] == "pdf"
    assert rec["contentType"] == "application/pdf"

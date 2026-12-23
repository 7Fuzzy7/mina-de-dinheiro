import asyncio

import httpx
import pytest

from src.core import InputError, download_all, validate_input
from src.sources import (collect_source_targets, extract_page_files, parse_srcset, parse_url_list,
                         sheet_export_url)

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100

PAGE = """<!doctype html><html><head>
<base href="https://site.test/catalog/">
<meta property="og:image" content="/img/cover.jpg">
<meta name="twitter:image" content="https://cdn.test/cover-tw.png">
</head><body>
<img src="a.png">
<img src="placeholder.gif" data-src="lazy.webp">
<img srcset="https://cdn.test/c_scale,w_200/s.jpg 200w, https://cdn.test/c_scale,w_800/s.jpg 800w" src="s-small.jpg">
<picture><source srcset="pic-1x.avif 1x,pic-2x.avif 2x"><img src="pic.jpg"></picture>
<img src="data:image/png;base64,AAAA">
<img src="a.png">
<video poster="poster.jpg" src="clip.mp4"></video>
<a href="/docs/manual.pdf">Manual</a>
<a href="files/data.zip#top">Data</a>
<a href="/about.html">About</a>
<a href="/sitemap.xml">Sitemap</a>
<a href="mailto:x@site.test">Mail</a>
</body></html>"""


def run(coro):
    return asyncio.run(coro)


async def public_resolver(host):
    if host == "evil.test":
        return ["10.0.0.5"]
    return ["93.184.215.14"]


async def no_sleep(_s):
    return None


# ------------------------------------------------------------ Google Sheets e CSV

def test_sheet_export_url():
    assert sheet_export_url("https://docs.google.com/spreadsheets/d/AbC_12-x/edit#gid=345") == \
        "https://docs.google.com/spreadsheets/d/AbC_12-x/export?format=csv&gid=345"
    assert sheet_export_url("https://docs.google.com/spreadsheets/d/AbC/edit?usp=sharing") == \
        "https://docs.google.com/spreadsheets/d/AbC/export?format=csv"
    assert sheet_export_url("https://docs.google.com/spreadsheets/d/e/2PACX-1vX/pubhtml?gid=7") == \
        "https://docs.google.com/spreadsheets/d/e/2PACX-1vX/pub?output=csv&gid=7"
    assert sheet_export_url("https://files.test/list.csv") == "https://files.test/list.csv"
    assert sheet_export_url("https://docs.google.com/document/d/x/edit") == "https://docs.google.com/document/d/x/edit"


def test_parse_list_autodetects_url_cells_and_header():
    text = "\ufeffsku,image,notes\nA1,https://cdn.test/a1.jpg,red\nA2,www.cdn.test/a2.jpg,\n,,\nA3,no url here,x\n"
    ts = parse_url_list(text, [])
    assert [t["url"] for t in ts] == ["https://cdn.test/a1.jpg", "www.cdn.test/a2.jpg"]
    assert [t["sourceItem"] for t in ts] == [0, 1] and ts[0]["fileName"] is None


def test_parse_list_plain_text_one_per_line():
    ts = parse_url_list("https://x.test/1.pdf\nhttps://x.test/2.pdf\n", [])
    assert [t["url"] for t in ts] == ["https://x.test/1.pdf", "https://x.test/2.pdf"]


def test_parse_list_columns_names_and_semicolons():
    text = "SKU;Front Image;Back Image\nA1;https://c.test/a1f.jpg;https://c.test/a1b.jpg\nA2;https://c.test/a2f.jpg;\n"
    ts = parse_url_list(text, ["front image", "Back Image"], "sku")
    assert [(t["url"], t["fileName"]) for t in ts] == [
        ("https://c.test/a1f.jpg", "A1_1"), ("https://c.test/a1b.jpg", "A1_2"), ("https://c.test/a2f.jpg", "A2")]


def test_parse_list_missing_column_and_row_limit():
    with pytest.raises(InputError, match="column 'photo' not found"):
        parse_url_list("sku,image\nA,https://c.test/a.jpg\n", ["photo"])
    text = "url\n" + "".join(f"https://c.test/{i}.jpg\n" for i in range(10))
    assert len(parse_url_list(text, ["url"], max_rows=3)) == 3


# ------------------------------------------------------------ páginas web

def test_parse_srcset_keeps_commas_inside_urls():
    assert parse_srcset("https://c.test/c_scale,w_200/s.jpg 200w, b.jpg 2x") == [
        ("https://c.test/c_scale,w_200/s.jpg", "200w"), ("b.jpg", "2x")]
    assert parse_srcset("a.jpg 1x,b.jpg 2x") == [("a.jpg", "1x"), ("b.jpg", "2x")]


def test_extract_page_files_images_media_and_links():
    urls = extract_page_files(PAGE, "https://site.test/catalog/page")
    assert urls == [
        "https://site.test/img/cover.jpg",
        "https://cdn.test/cover-tw.png",
        "https://site.test/catalog/a.png",
        "https://site.test/catalog/lazy.webp",
        "https://cdn.test/c_scale,w_800/s.jpg",
        "https://site.test/catalog/pic-2x.avif",
        "https://site.test/catalog/pic.jpg",
        "https://site.test/catalog/clip.mp4",
        "https://site.test/catalog/poster.jpg",
        "https://site.test/docs/manual.pdf",
        "https://site.test/catalog/files/data.zip",
    ]


def test_extract_page_files_filters_and_limits():
    only_img = extract_page_files(PAGE, "https://site.test/", file_types=["image"])
    assert all(not u.endswith((".pdf", ".zip", ".mp4")) for u in only_img) and len(only_img) == 8
    no_links = extract_page_files(PAGE, "https://site.test/", linked_files=False)
    assert "https://site.test/docs/manual.pdf" not in no_links
    with_text = extract_page_files(PAGE, "https://site.test/", file_types=["text"])
    assert with_text == ["https://site.test/sitemap.xml"]
    assert len(extract_page_files(PAGE, "https://site.test/", limit=2)) == 2
    assert extract_page_files("<html><body><p>no files</p>", "https://site.test/") == []


# ------------------------------------------------------------ fontes ponta a ponta

def handler(request):
    host, path = request.url.host, request.url.path
    if host == "docs.google.com" and path.endswith("/export"):
        if "Private" in path:
            return httpx.Response(302, headers={"location": "https://accounts.google.com/login"})
        return httpx.Response(200, headers={"content-type": "text/csv"},
                              content=b"sku,image\nS1,https://files.test/s1.png\nS2,https://files.test/s2.png\n")
    if host == "accounts.google.com":
        return httpx.Response(200, headers={"content-type": "text/html"}, content=b"<html>Sign in</html>")
    if path == "/gallery":
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"},
                              content=b'<html><img src="/s1.png"><img src="/g2.png"><a href="/r.pdf">r</a></html>')
    if path == "/empty-page":
        return httpx.Response(200, headers={"content-type": "text/html"}, content=b"<html><p>JS app</p></html>")
    if path == "/gone":
        return httpx.Response(404)
    if path.endswith(".png"):
        return httpx.Response(200, headers={"content-type": "image/png"}, content=PNG)
    if path.endswith(".pdf"):
        return httpx.Response(200, headers={"content-type": "application/pdf"}, content=b"%PDF-1.4 x")
    return httpx.Response(404)


def collect_all(raw):
    params = validate_input(raw)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            targets, failed = await collect_source_targets(params, client, log=lambda m: None,
                                                           resolver=public_resolver, sleep=no_sleep)
            recs = [r async for r in download_all(params["targets"] + targets, params, client,
                                                  log=lambda m: None, resolver=public_resolver, sleep=no_sleep)]
            return targets, failed, sorted(recs, key=lambda r: r["index"])
    return run(go())


def test_validate_accepts_list_or_page_only():
    p = validate_input({"pageUrls": ["site.test/gallery"]})
    assert p["pageUrls"] == ["site.test/gallery"] and p["pageLinkedFiles"] is True and p["maxFilesPerPage"] == 200
    p = validate_input({"listUrls": ["https://files.test/l.csv"], "listUrlColumns": ["Image"],
                        "listFileNameColumn": "SKU"})
    assert p["listUrlColumns"] == ["Image"] and p["listFileNameColumn"] == "SKU"
    with pytest.raises(InputError):
        validate_input({"pageUrls": ["a.test"], "maxFilesPerPage": 0})


def test_google_sheet_list_downloads_named_files():
    targets, failed, recs = collect_all({
        "listUrls": ["https://docs.google.com/spreadsheets/d/Pub1/edit#gid=0"], "listUrlColumns": ["image"],
        "listFileNameColumn": "sku"})
    assert failed == [] and [r["fileName"] for r in recs] == ["S1.png", "S2.png"]
    assert all(r["status"] == "downloaded" for r in recs)
    assert recs[0]["sourceUrl"] == "https://docs.google.com/spreadsheets/d/Pub1/edit#gid=0"


def test_page_images_and_linked_files_with_dedupe():
    targets, failed, recs = collect_all({"pageUrls": ["https://files.test/gallery"],
                                         "urls": ["https://files.test/s1.png"]})
    assert failed == []
    assert [(r["url"], r["status"]) for r in recs] == [
        ("https://files.test/s1.png", "downloaded"),
        ("https://files.test/s1.png", "duplicate"),
        ("https://files.test/g2.png", "downloaded"),
        ("https://files.test/r.pdf", "downloaded")]
    assert recs[2]["sourceUrl"] == "https://files.test/gallery" and recs[0]["sourceUrl"] is None


def test_page_url_that_is_a_file_is_downloaded():
    targets, failed, recs = collect_all({"pageUrls": ["https://files.test/direct.png"]})
    assert failed == [] and recs[0]["status"] == "downloaded" and recs[0]["fileName"] == "direct.png"


def test_source_failures_are_rows_not_charges():
    targets, failed, _ = collect_all({
        "listUrls": ["https://docs.google.com/spreadsheets/d/Private1/edit", "https://files.test/gone"],
        "pageUrls": ["https://files.test/empty-page", "https://evil.test/p", "https://files.test/gone"],
        "urls": ["https://files.test/x.png"], "maxRetries": 0})
    assert targets == [] and len(failed) == 5
    assert all(f["status"] == "source-failed" and "not charged" in f["error"] for f in failed)
    assert "Anyone with the link" in failed[0]["error"]
    assert "No images or file links" in failed[2]["error"]
    assert "private or reserved" in failed[3]["error"]
    assert [f["sourceType"] for f in failed] == ["list", "list", "page", "page", "page"]

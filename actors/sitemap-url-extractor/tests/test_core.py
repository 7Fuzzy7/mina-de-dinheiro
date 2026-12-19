import asyncio
import gzip

import pytest

from src.core import InputError, fetch_records, parse_sitemap, sitemaps_from_robots, validate_input

NS = 'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'


def urlset(*urls, lastmod="2026-11-01"):
    body = "".join(f"<url><loc>{u}</loc><lastmod>{lastmod}</lastmod><priority>0.8</priority></url>" for u in urls)
    return f'<?xml version="1.0"?><urlset {NS}>{body}</urlset>'.encode()


def index(*sitemaps):
    body = "".join(f"<sitemap><loc>{s}</loc></sitemap>" for s in sitemaps)
    return f'<?xml version="1.0"?><sitemapindex {NS}>{body}</sitemapindex>'.encode()


class Resp:
    def __init__(self, status, content):
        self.status_code, self.content = status, content


class FakeClient:
    def __init__(self, pages):
        self.pages, self.calls = pages, []

    async def get(self, url, follow_redirects=True):
        self.calls.append(url)
        if url in self.pages:
            return Resp(200, self.pages[url])
        return Resp(404, b"not found")


def run(params, pages, seen=None):
    async def go():
        return [r async for r in fetch_records(params, FakeClient(pages), seen=seen, log=lambda *_: None)]
    return asyncio.run(go())


SITE = {
    "https://ex.com/robots.txt": b"User-agent: *\nSitemap: https://ex.com/sitemap_index.xml\n",
    "https://ex.com/sitemap_index.xml": index("https://ex.com/posts.xml.gz", "https://ex.com/pages.xml"),
    "https://ex.com/posts.xml.gz": gzip.compress(urlset("https://ex.com/blog/a", "https://ex.com/blog/b")),
    "https://ex.com/pages.xml": urlset("https://ex.com/about", "https://ex.com/blog/a", lastmod="2025-01-01"),
}


def test_discovers_via_robots_follows_index_and_gzip_and_dedupes():
    out = run(validate_input({"startUrls": ["https://ex.com"]}), SITE)
    assert [r["url"] for r in out] == ["https://ex.com/blog/a", "https://ex.com/blog/b", "https://ex.com/about"]
    assert out[0]["priority"] == 0.8 and out[0]["site"] == "ex.com"


def test_include_exclude_and_modified_after():
    p = validate_input({"startUrls": ["ex.com"], "includePatterns": ["/blog/"], "excludePatterns": ["/b$"]})
    assert [r["url"] for r in run(p, SITE)] == ["https://ex.com/blog/a"]
    p = validate_input({"startUrls": ["ex.com"], "modifiedAfter": "2026-01-01"})
    assert "https://ex.com/about" not in [r["url"] for r in run(p, SITE)]


def test_only_new_skips_seen():
    p = validate_input({"startUrls": ["https://ex.com"], "onlyNew": True})
    out = run(p, SITE, seen={"https://ex.com/blog/a", "https://ex.com/about"})
    assert [r["url"] for r in out] == ["https://ex.com/blog/b"]


def test_fallback_default_path_without_robots():
    pages = {"https://ex.com/sitemap.xml": urlset("https://ex.com/x")}
    assert [r["url"] for r in run(validate_input({"startUrls": ["https://ex.com"]}), pages)] == ["https://ex.com/x"]


def test_no_sitemap_reports_error_row():
    out = run(validate_input({"startUrls": ["https://nothing.com"]}), {})
    assert out == [{"site": "nothing.com", "url": None, "error": "no_sitemap_found", "sitemapUrl": None}]


def test_max_sitemaps_limit():
    pages = dict(SITE)
    out = run(validate_input({"startUrls": ["https://ex.com"], "maxSitemaps": 1}), pages)
    assert out == []  # só o índice foi lido


def test_index_loop_does_not_hang():
    pages = {"https://ex.com/s.xml": index("https://ex.com/s.xml")}
    assert run(validate_input({"startUrls": ["https://ex.com/s.xml"]}), pages) == []


def test_entity_expansion_is_rejected():
    bomb = b'<?xml version="1.0"?><!DOCTYPE l [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]><urlset>&b;</urlset>'
    with pytest.raises(Exception):
        parse_sitemap(bomb)


def test_robots_parsing_relative_and_case():
    assert sitemaps_from_robots("SITEMAP: /s.xml\nsitemap:https://x.com/a.xml", "https://x.com") == [
        "https://x.com/s.xml", "https://x.com/a.xml"]


def test_hreflang_and_images():
    xml = (f'<urlset {NS} xmlns:xhtml="http://www.w3.org/1999/xhtml" '
           'xmlns:image="http://www.google.com/schemas/sitemap-image/1.1"><url><loc>https://x.com/</loc>'
           '<xhtml:link rel="alternate" hreflang="pt" href="https://x.com/pt"/>'
           '<image:image><image:loc>https://x.com/i.png</image:loc></image:image></url></urlset>').encode()
    _, entries = parse_sitemap(xml)
    assert entries[0]["alternates"] == [{"hreflang": "pt", "url": "https://x.com/pt"}]
    assert entries[0]["imageCount"] == 1


@pytest.mark.parametrize("raw", [{}, {"startUrls": ["ftp://x"]}, {"startUrls": ["x.com"], "maxResults": 0},
                                 {"startUrls": ["x.com"], "includePatterns": ["("]},
                                 {"startUrls": ["x.com"], "modifiedAfter": "ontem"}])
def test_invalid_input(raw):
    with pytest.raises(InputError):
        validate_input(raw)


# --- Robustez portada da versão do Cofre (19/12/2026) ---------------------

from src.core import _parse_date, decode_body, looks_like_sitemap  # noqa: E402
import datetime as dt  # noqa: E402


def test_text_sitemap_one_url_per_line():
    _, entries = parse_sitemap(b"https://x.org/1\nhttps://x.org/2\n\nnot a url\n")
    assert [e["url"] for e in entries] == ["https://x.org/1", "https://x.org/2"]


def test_text_sitemap_end_to_end():
    pages = {"https://ex.com/urls.txt": b"https://ex.com/a\nhttps://ex.com/b\n"}
    out = run(validate_input({"startUrls": ["https://ex.com/urls.txt"]}), pages)
    assert [r["url"] for r in out] == ["https://ex.com/a", "https://ex.com/b"]


def test_bom_and_leading_whitespace():
    _, entries = parse_sitemap(b"\xef\xbb\xbf\n  " + urlset("https://x.org/1"))
    assert len(entries) == 1


def test_relative_loc_resolved_against_sitemap_url():
    _, entries = parse_sitemap(b"<urlset><url><loc>/page</loc></url></urlset>", "https://x.org/sitemap.xml")
    assert entries[0]["url"] == "https://x.org/page"
    children, _ = parse_sitemap(b"<sitemapindex><sitemap><loc>/s2.xml</loc></sitemap></sitemapindex>",
                                "https://x.org/sitemap.xml")
    assert children == ["https://x.org/s2.xml"]


def test_priority_out_of_range_dropped():
    _, entries = parse_sitemap(b"<urlset><url><loc>https://x.org/</loc><priority>7</priority></url></urlset>")
    assert entries[0]["priority"] is None


@pytest.mark.parametrize("body", [b"", b"<html><body>hi</body></html>", b"<rss></rss>", b"hello world", b"<urlset><url>"])
def test_bad_bodies_raise(body):
    with pytest.raises(Exception):
        parse_sitemap(body)


def test_truncated_gzip_raises():
    with pytest.raises(ValueError):
        decode_body(gzip.compress(urlset("https://x.org/1"))[:20], "https://x.org/s.xml.gz")


def test_gz_url_already_decompressed_by_server():
    body = urlset("https://x.org/1")
    assert decode_body(body, "https://x.org/s.xml.gz") == body


@pytest.mark.parametrize("raw,expected", [
    ("2026-12-01", dt.date(2026, 12, 1)),
    ("2026-12-01T23:30:00Z", dt.date(2026, 12, 1)),
    ("2026-12-01T23:30:00-05:00", dt.date(2026, 12, 2)),
    ("2026-12", dt.date(2026, 12, 1)),
    ("2026", dt.date(2026, 1, 1)),
    ("garbage", None),
    (None, None),
])
def test_parse_lastmod_formats(raw, expected):
    assert _parse_date(raw) == expected


def test_robots_duplicates_removed():
    robots = "Sitemap: https://ex.com/a.xml\nSitemap: https://ex.com/a.xml\n"
    assert sitemaps_from_robots(robots, "https://ex.com") == ["https://ex.com/a.xml"]


@pytest.mark.parametrize("url,expected", [
    ("https://ex.com/urls.txt", True),
    ("https://ex.com/robots.txt", False),
    ("https://ex.com/blog/", False),
])
def test_looks_like_sitemap_txt(url, expected):
    assert looks_like_sitemap(url) is expected


def test_soft_404_html_on_default_path_is_skipped():
    pages = {
        "https://ex.com/sitemap.xml": b"<!doctype html><html><body>Not found</body></html>",
        "https://ex.com/sitemap_index.xml": urlset("https://ex.com/ok"),
    }
    out = run(validate_input({"startUrls": ["https://ex.com"]}), pages)
    assert [r["url"] for r in out] == ["https://ex.com/ok"]

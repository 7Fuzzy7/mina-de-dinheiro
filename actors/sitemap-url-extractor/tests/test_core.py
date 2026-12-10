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

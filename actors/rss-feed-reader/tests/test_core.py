import asyncio

import pytest

from src.core import InputError, feeds_from_html, fetch_records, parse_feed, validate_input

RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>Blog</title><link>https://ex.com</link>
<item><title>First &amp; best</title><link>https://ex.com/1</link><guid>g1</guid>
<pubDate>Mon, 01 Dec 2026 10:00:00 GMT</pubDate><description>&lt;p&gt;Hello AI world&lt;/p&gt;</description>
<category>tech</category><enclosure url="https://ex.com/a.mp3" type="audio/mpeg" length="1"/></item>
<item><title>Old</title><link>https://ex.com/2</link><guid>g2</guid><pubDate>Mon, 01 Jan 2024 10:00:00 GMT</pubDate></item>
</channel></rss>"""

ATOM = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><title>A</title>
<entry><title>Atom post</title><link href="https://b.com/p"/><id>urn:1</id><updated>2026-12-05T00:00:00Z</updated>
<summary>Sum</summary></entry></feed>"""

HTML = b'<html><head><link rel="alternate" type="application/rss+xml" href="/feed.xml"></head></html>'


class Resp:
    def __init__(self, status, content, ctype=""):
        self.status_code, self.content, self.headers = status, content, {"content-type": ctype}


class FakeClient:
    def __init__(self, pages):
        self.pages = pages

    async def get(self, url, follow_redirects=True):
        if url in self.pages:
            body, ctype = self.pages[url]
            return Resp(200, body, ctype)
        return Resp(404, b"")


def run(params, pages, seen=None):
    async def go():
        return [r async for r in fetch_records(params, FakeClient(pages), seen=seen, log=lambda *_: None)]
    return asyncio.run(go())


PAGES = {"https://ex.com": (HTML, "text/html"), "https://ex.com/feed.xml": (RSS, "application/rss+xml"),
         "https://b.com/atom.xml": (ATOM, "application/atom+xml")}


def test_parse_rss_fields():
    _, items = parse_feed(RSS, "https://ex.com/feed.xml")
    first = items[0]
    assert first["title"] == "First & best" and first["summary"] == "Hello AI world"
    assert first["published"].startswith("2026-12-01") and first["categories"] == ["tech"]
    assert first["enclosures"] == [{"url": "https://ex.com/a.mp3", "type": "audio/mpeg"}]


def test_discovers_feed_from_html_and_reads_atom_by_url():
    out = run(validate_input({"startUrls": ["https://ex.com", "https://b.com/atom.xml"]}), PAGES)
    assert [o["url"] for o in out] == ["https://ex.com/1", "https://ex.com/2", "https://b.com/p"]


def test_fallback_common_path():
    out = run(validate_input({"startUrls": ["https://b.com"]}), PAGES)
    assert [o["url"] for o in out] == ["https://b.com/p"]


def test_filters_date_keywords_and_only_new():
    p = validate_input({"startUrls": ["https://ex.com"], "publishedAfter": "2026-01-01"})
    assert [o["url"] for o in run(p, PAGES)] == ["https://ex.com/1"]
    p = validate_input({"startUrls": ["https://ex.com"], "keywords": ["AI"]})
    assert [o["url"] for o in run(p, PAGES)] == ["https://ex.com/1"]
    p = validate_input({"startUrls": ["https://ex.com"], "onlyNew": True})
    assert [o["url"] for o in run(p, PAGES, seen={"g1"})] == ["https://ex.com/2"]


def test_no_feed_error_row():
    assert run(validate_input({"startUrls": ["https://none.com"]}), {})[0]["error"] == "no_feed_found"


def test_feeds_from_html_relative():
    assert feeds_from_html(HTML.decode(), "https://ex.com/blog/") == ["https://ex.com/feed.xml"]


@pytest.mark.parametrize("raw", [{}, {"startUrls": ["ftp://a"]}, {"startUrls": ["a.com"], "maxResults": 0},
                                 {"startUrls": ["a.com"], "publishedAfter": "x"}])
def test_invalid_input(raw):
    with pytest.raises(InputError):
        validate_input(raw)

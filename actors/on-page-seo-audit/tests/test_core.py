import asyncio

import pytest

from src.core import (InputError, RobotsCache, audit_page, crawlable, fetch_records, jsonld_types,
                      normalize_url, parse_page, validate_input)

GOOD_HTML = """<!doctype html><html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Acme Widgets - Durable Steel Widgets for Workshops</title>
<meta name="description" content="Acme makes durable steel widgets for workshops and factories, shipped worldwide with a ten year warranty.">
<link rel="canonical" href="https://acme.test/widgets">
<link rel="alternate" hreflang="pt-BR" href="/pt/widgets">
<link rel="icon" href="/favicon.ico">
<meta property="og:title" content="Acme Widgets">
<meta property="og:image" content="https://acme.test/og.png">
<meta name="twitter:card" content="summary_large_image">
<script type="application/ld+json">{"@context":"https://schema.org","@graph":[{"@type":"Organization"},{"@type":["Product","Thing"]}]}</script>
<style>.x{color:red}</style>
</head><body>
<h1>Steel <b>widgets</b></h1><h2>Why</h2><h2>Specs</h2>
<p>""" + ("widget " * 250) + """</p>
<img src="/a.png" alt="A widget"><img src="/b.png" alt="">
<a href="/about">About</a> <a href="https://acme.test/contact#form">Contact</a>
<a href="https://other.test/" rel="nofollow noopener">Partner</a>
<a href="mailto:x@acme.test">Mail</a> <a href="#top">Top</a> <a href="/files/spec.pdf">Spec</a>
<script>var hidden = "words words words";</script>
</body></html>"""

BAD_HTML = """<html><head><meta name="robots" content="noindex, follow">
<link rel="canonical" href="https://acme.test/a"><link rel="canonical" href="https://acme.test/b">
<img src="http://cdn.acme.test/x.png"><script src="http://cdn.acme.test/x.js"></script>
</head><body><h1>One</h1><h1>Two</h1><img src="y.png"> short page</body></html>"""


def codes(record):
    return set(record["issueCodes"])


# ------------------------------------------------------------ entrada

def test_input_normalizes_dedupes_and_defaults():
    p = validate_input({"startUrls": [{"url": "example.com"}, "https://example.com/", " ", "http://a.org/x#frag"]})
    assert p["startUrls"] == ["https://example.com/", "http://a.org/x"]
    assert (p["maxResults"], p["crawl"], p["maxPagesPerSite"], p["respectRobotsTxt"]) == (100, False, 25, True)
    assert (p["maxConcurrency"], p["requestTimeoutSecs"]) == (5, 20)


@pytest.mark.parametrize("raw", [
    {},
    {"startUrls": []},
    {"startUrls": ["ftp://x.org"]},
    {"startUrls": ["a.org"], "maxResults": 0},
    {"startUrls": ["a.org"], "maxPagesPerSite": 0},
    {"startUrls": ["a.org"], "maxConcurrency": 21},
    {"startUrls": ["a.org"], "requestTimeoutSecs": 2},
    {"startUrls": ["a.org"], "maxResults": "many"},
])
def test_input_rejects_invalid(raw):
    with pytest.raises(InputError):
        validate_input(raw)


def test_normalize_url_adds_scheme_and_slash():
    assert normalize_url("acme.test") == "https://acme.test/"
    assert normalize_url("http://acme.test/a?b=1#c") == "http://acme.test/a?b=1"


# ------------------------------------------------------------ parsing

def test_parse_page_counts_visible_words_only():
    p = parse_page(GOOD_HTML)
    assert p.words >= 250
    assert p.headings["h1"] == ["Steel widgets"] and len(p.headings["h2"]) == 2
    assert p.lang == "en" and p.charset and p.icons == 1


def test_jsonld_types_handles_graph_lists_and_bad_json():
    assert jsonld_types(['{"@type":"Article"}', '[{"@type":"BreadcrumbList"}]', "{not json",
                         '{"@graph":[{"@type":["Product","Thing"]},{"@type":"Article"}]}']) == \
        ["Article", "BreadcrumbList", "Product", "Thing"]


def test_broken_html_does_not_crash():
    rec, _ = audit_page("https://x.test/", "https://x.test/", 200, {}, "<html><head><title>T<<<</head><body><h1>")
    assert "score" in rec


# ------------------------------------------------------------ auditoria

def test_good_page_has_high_score_and_full_fields():
    rec, links = audit_page("https://acme.test/widgets", "https://acme.test/widgets", 200,
                            {"Content-Type": "text/html; charset=utf-8"}, GOOD_HTML,
                            response_ms=300, robots_allows_googlebot=True)
    assert rec["errorCount"] == 0 and rec["warningCount"] == 0
    assert rec["score"] == 100 and rec["indexable"] is True
    assert rec["canonicalIsSelf"] is True
    assert rec["structuredDataTypes"] == ["Organization", "Product", "Thing"]
    assert rec["hreflang"] == [{"lang": "pt-BR", "url": "https://acme.test/pt/widgets"}]
    assert rec["images"] == {"total": 2, "missingAlt": 0, "emptyAlt": 1}
    assert rec["links"] == {"internal": 3, "external": 1, "nofollow": 1}
    assert rec["openGraph"]["title"] == "Acme Widgets" and rec["twitterCard"] == "summary_large_image"
    assert "https://acme.test/contact" in links and "https://acme.test/about" in links
    assert all("mailto" not in u and "#" not in u for u in links)


def test_bad_page_flags_main_problems():
    rec, _ = audit_page("http://acme.test/x", "https://acme.test/x", 200, {}, BAD_HTML,
                        redirects=2, response_ms=2500, robots_allows_googlebot=False)
    c = codes(rec)
    for expected in ["title_missing", "meta_description_missing", "noindex", "blocked_by_robots_txt",
                     "canonical_multiple", "mixed_content", "h1_multiple", "lang_missing", "viewport_missing",
                     "images_missing_alt", "open_graph_incomplete", "structured_data_missing", "thin_content",
                     "redirect_chain", "slow_response", "charset_missing"]:
        assert expected in c, expected
    assert rec["indexable"] is False and rec["mixedContentCount"] == 2
    assert rec["issues"][0]["severity"] == "error"
    assert rec["score"] == max(0, 100 - 15 * rec["errorCount"] - 5 * rec["warningCount"] - rec["noticeCount"])


def test_x_robots_tag_and_canonical_elsewhere():
    html = GOOD_HTML.replace('href="https://acme.test/widgets"', 'href="https://acme.test/other"')
    rec, _ = audit_page("https://acme.test/widgets", "https://acme.test/widgets", 200,
                        {"X-Robots-Tag": "none"}, html)
    assert {"noindex", "canonical_points_elsewhere"} <= codes(rec)
    assert rec["indexable"] is False and rec["xRobotsTag"] == "none"


def test_title_and_description_length_rules():
    html = "<html><head><title>{}</title><meta name='description' content='{}'></head></html>"
    rec, _ = audit_page("https://a.test/", "https://a.test/", 200, {}, html.format("x" * 70, "y" * 200))
    assert {"title_too_long", "meta_description_too_long"} <= codes(rec)
    rec, _ = audit_page("https://a.test/", "https://a.test/", 200, {}, html.format("Short", "Too short"))
    assert {"title_too_short", "meta_description_too_short"} <= codes(rec)


def test_plain_http_page_is_flagged():
    rec, _ = audit_page("http://a.test/", "http://a.test/", 200, {}, GOOD_HTML)
    assert "not_https" in codes(rec) and "mixed_content" not in codes(rec)


def test_base_href_is_used_for_links():
    html = '<html><head><base href="https://acme.test/docs/"></head><body><a href="page2">x</a></body></html>'
    _, links = audit_page("https://acme.test/docs/a", "https://acme.test/docs/a", 200, {}, html)
    assert links == ["https://acme.test/docs/page2"]


def test_crawlable_skips_files():
    assert crawlable("https://a.test/blog/post") and not crawlable("https://a.test/x.PDF")


# ------------------------------------------------------------ busca (cliente falso)

class FakeResp:
    def __init__(self, url, status=200, body="", ctype="text/html; charset=utf-8", history=0):
        self.url, self.status_code = url, status
        self.headers = {"content-type": ctype}
        self.content = body.encode()
        self.text = body
        self.encoding = "utf-8"
        self.history = [None] * history


class FakeClient:
    def __init__(self, pages):
        self.pages, self.calls = pages, []

    async def get(self, url, follow_redirects=True):
        self.calls.append(url)
        page = self.pages.get(url)
        if page is None:
            if url.endswith("/robots.txt"):
                return FakeResp(url, 404, "", "text/plain")
            raise ConnectionError("Name or service not known")
        if isinstance(page, FakeResp):
            return page
        return FakeResp(url, 200, page)


def page(links):
    body = "".join(f'<a href="{l}">l</a>' for l in links)
    return f"<html><head><title>Page</title></head><body>{body}</body></html>"


def run(params, client):
    async def go():
        return [r async for r in fetch_records(params, client, log=lambda *_: None)]
    return asyncio.run(go())


def test_fetch_without_crawl_audits_only_given_urls():
    client = FakeClient({"https://a.test/": page(["/x", "/y"])})
    recs = run(validate_input({"startUrls": ["a.test", "https://missing.test"]}), client)
    ok = [r for r in recs if not r.get("error")]
    bad = [r for r in recs if r.get("error")]
    assert [r["url"] for r in ok] == ["https://a.test/"] and ok[0]["site"] == "a.test" and ok[0]["depth"] == 0
    assert "not charged" in bad[0]["error"]
    assert "https://a.test/x" not in client.calls


def test_crawl_follows_internal_links_respects_limits_and_robots():
    client = FakeClient({
        "https://a.test/robots.txt": FakeResp("https://a.test/robots.txt", 200,
                                              "User-agent: *\nDisallow: /private", "text/plain"),
        "https://a.test/": page(["/b", "/c", "/private/p", "https://www.a.test/d", "https://other.test/", "/f.pdf"]),
        "https://a.test/b": page(["/", "/c", "/e"]),
        "https://a.test/c": page([]),
        "https://www.a.test/d": page([]),
        "https://a.test/e": page([]),
    })
    recs = run(validate_input({"startUrls": ["a.test"], "crawl": True, "maxPagesPerSite": 4}), client)
    urls = {r["url"] for r in recs}
    assert len(recs) == 4 and "https://a.test/" in urls
    assert not any("private" in u or "other.test" in u or u.endswith(".pdf") for u in urls)
    assert not any("private" in u for u in client.calls)
    assert all(r["robotsTxtAllowsGooglebot"] is True for r in recs)


def test_crawl_total_limit_and_http_errors_are_free():
    client = FakeClient({
        "https://a.test/": page(["/1", "/2", "/3", "/4"]),
        "https://a.test/1": FakeResp("https://a.test/1", 404, "nope"),
        "https://a.test/2": FakeResp("https://a.test/2", 200, "%PDF", "application/pdf"),
        "https://a.test/3": page([]),
        "https://a.test/4": page([]),
    })
    recs = run(validate_input({"startUrls": ["a.test"], "crawl": True, "maxResults": 3}), client)
    assert len(recs) == 3
    errors = [r["error"] for r in recs if r.get("error")]
    assert any("HTTP 404" in e for e in errors) and any("not an HTML page" in e for e in errors)


def test_robots_cache_fetches_once_and_handles_failures():
    client = FakeClient({"https://a.test/robots.txt": FakeResp("https://a.test/robots.txt", 200,
                                                               "User-agent: Googlebot\nDisallow: /", "text/plain"),
                         "https://down.test/robots.txt": FakeResp("https://down.test/robots.txt", 503, "", "text/plain")})

    async def go():
        cache = RobotsCache(client, 5)
        r1 = await cache.allows("https://a.test/x", "Googlebot")
        r2 = await cache.allows("https://a.test/y", "OtherBot")
        r3 = await cache.allows("https://down.test/x", "Googlebot")
        return r1, r2, r3
    assert asyncio.run(go()) == (False, True, None)
    assert client.calls.count("https://a.test/robots.txt") == 1


def test_consumer_can_stop_early():
    client = FakeClient({f"https://a.test/{i}": page([]) for i in range(10)})
    params = validate_input({"startUrls": [f"https://a.test/{i}" for i in range(10)], "maxConcurrency": 2})

    async def go():
        got = []
        async for r in fetch_records(params, client, log=lambda *_: None):
            got.append(r)
            if len(got) == 3:
                break
        return got
    assert len(asyncio.run(go())) == 3

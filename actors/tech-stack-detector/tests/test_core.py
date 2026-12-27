import asyncio
import re

import pytest

from src.core import (InputError, build_record, cookie_names, detect, fetch_records, parse_page,
                      validate_input)
from src.signatures import SIGNATURES

WP_HTML = """<!doctype html><html lang="en-US"><head>
<title> Acme  Blog </title>
<meta name="generator" content="WordPress 6.4.2">
<meta name="generator" content="Elementor 3.18.0; features: e_dom_optimization">
<link rel="stylesheet" href="https://ex.com/wp-content/themes/astra/style.css">
<link href="https://fonts.googleapis.com/css2?family=Inter" rel="stylesheet">
<script src="https://ex.com/wp-includes/js/jquery/jquery.min.js?ver=3.7.1"></script>
<script src="https://code.jquery.com/jquery-3.6.0.min.js"></script>
<script async src="https://www.googletagmanager.com/gtag/js?id=G-ABC123"></script>
<!-- This site is optimized with the Yoast SEO plugin v21.7 -->
</head><body class="elementor-kit-12"><div id="page"></div></body></html>"""

NEXT_HTML = """<html><head><script src="/_next/static/chunks/main-abc.js"></script></head>
<body><div id="__next"></div><script id="__NEXT_DATA__" type="application/json">{}</script>
<script src="https://js.stripe.com/v3/"></script></body></html>"""


def names(techs):
    return {t["name"]: t for t in techs}


# ------------------------------------------------------------ entrada

def test_input_normalizes_and_dedupes():
    p = validate_input({"startUrls": [{"url": "example.com"}, "https://example.com", " ", {"url": "http://a.org/x"}]})
    assert p["startUrls"] == ["https://example.com", "http://a.org/x"]
    assert p["maxResults"] == 100 and p["maxConcurrency"] == 5 and p["includeEvidence"] is True


def test_input_requires_urls():
    with pytest.raises(InputError):
        validate_input({"startUrls": []})


def test_input_rejects_bad_scheme_and_bounds():
    with pytest.raises(InputError):
        validate_input({"startUrls": ["ftp://ex.com"]})
    with pytest.raises(InputError):
        validate_input({"startUrls": ["ex.com"], "maxResults": 0})
    with pytest.raises(InputError):
        validate_input({"startUrls": ["ex.com"], "maxConcurrency": 50})


def test_input_rejects_unknown_category():
    with pytest.raises(InputError):
        validate_input({"startUrls": ["ex.com"], "categories": ["Spaceships"]})
    assert validate_input({"startUrls": ["ex.com"], "categories": ["CMS"]})["categories"] == {"CMS"}


# ------------------------------------------------------------ assinaturas

def test_all_signatures_compile_and_have_metadata():
    for name, sig in SIGNATURES.items():
        assert sig["category"] and sig["website"].startswith("https://"), name
        for key in ("scripts", "links", "html", "cookies"):
            for p in sig.get(key) or []:
                re.compile(p)
        for key in ("headers", "meta"):
            for p in (sig.get(key) or {}).values():
                re.compile(p)
        for implied in sig.get("implies", []):
            assert implied in SIGNATURES, f"{name} implica {implied}, que não existe"


def test_signature_count_is_substantial():
    assert len(SIGNATURES) >= 120
    assert len({s["category"] for s in SIGNATURES.values()}) >= 25


# ------------------------------------------------------------ detecção

def test_parse_page_extracts_tags():
    page = parse_page(WP_HTML)
    assert page["title"] == "Acme Blog" and page["lang"] == "en-US"
    assert page["meta"]["generator"] == "WordPress 6.4.2"  # primeira ocorrência
    assert any("jquery-3.6.0" in s for s in page["scripts"])


def test_wordpress_site_with_versions_and_implications():
    t = names(detect({"Server": "nginx/1.25.3", "X-Powered-By": "PHP/8.2.10"}, [], WP_HTML))
    assert t["WordPress"]["version"] == "6.4.2" and t["WordPress"]["confidence"] == "high"
    assert t["Nginx"]["version"] == "1.25.3"
    assert t["PHP"]["version"] == "8.2.10"
    assert t["jQuery"]["version"] == "3.6.0"
    assert "Google Analytics" in t and "Google Fonts" in t and "Yoast SEO" in t and "Elementor" in t
    assert t["MySQL"]["confidence"] == "implied"


def test_nextjs_implies_react_and_detects_vercel_headers():
    t = names(detect({"server": "Vercel", "x-vercel-id": "gru1::abc", "x-powered-by": "Next.js"}, [], NEXT_HTML))
    assert {"Next.js", "React", "Vercel", "Stripe"} <= set(t)
    assert t["React"]["confidence"] == "implied"
    assert t["Vercel"]["confidence"] == "high"


def test_cloudflare_by_header_and_cookie():
    t = names(detect({"server": "cloudflare", "cf-ray": "8a1-GRU"}, cookie_names(["__cf_bm=xyz; path=/"]), "<html></html>"))
    assert t["Cloudflare"]["confidence"] == "high"
    assert len(t["Cloudflare"]["evidence"]) >= 2


def test_cookie_based_backends():
    t = names(detect({}, ["PHPSESSID", "laravel_session", "JSESSIONID"], "<html></html>"))
    assert {"PHP", "Laravel", "Java"} <= set(t)


def test_header_without_value_pattern_matches_presence():
    t = names(detect({"x-shopid": "123"}, [], "<html></html>"))
    assert "Shopify" in t


def test_no_false_positives_on_plain_page():
    assert detect({"content-type": "text/html"}, [], "<html><head><title>Hi</title></head><body>Hello</body></html>") == []


def test_server_header_does_not_cross_match():
    t = names(detect({"server": "Apache/2.4.58 (Ubuntu)"}, [], ""))
    assert set(t) == {"Apache HTTP Server"} and t["Apache HTTP Server"]["version"] == "2.4.58"


def test_broken_html_does_not_crash():
    assert isinstance(detect({}, [], "<html><script src='x.js'<<<meta name=>"), list)


# ------------------------------------------------------------ registro

def test_build_record_category_filter_and_no_evidence():
    rec = build_record("https://ex.com", "https://www.ex.com/", 200, {"server": "nginx"}, [], WP_HTML,
                       categories={"CMS"}, include_evidence=False)
    assert rec["domain"] == "www.ex.com"
    assert rec["technologyNames"] == ["WordPress"]
    assert rec["technologiesByCategory"] == {"CMS": ["WordPress"]}
    assert "evidence" not in rec["technologies"][0]
    assert rec["technologyCount"] == 1


def test_build_record_has_no_personal_fields():
    rec = build_record("https://ex.com", "https://ex.com", 200, {}, [], WP_HTML + "contact: joe@ex.com")
    assert "joe@ex.com" not in str(rec)


# ------------------------------------------------------------ busca (cliente falso)

class Headers(dict):
    def get_list(self, key):
        v = self.get(key)
        return v if isinstance(v, list) else ([v] if v else [])

    def items(self):
        return [(k, v if not isinstance(v, list) else ", ".join(v)) for k, v in super().items()]


class Resp:
    def __init__(self, url, status, html, headers=None):
        self.url, self.status_code = url, status
        self.content = html.encode()
        self.encoding = "utf-8"
        self.headers = Headers({"content-type": "text/html; charset=utf-8", **(headers or {})})


class FakeClient:
    def __init__(self, pages, slow=()):
        self.pages, self.slow, self.calls = pages, set(slow), []

    async def get(self, url, follow_redirects=True):
        self.calls.append(url)
        if url in self.slow:
            await asyncio.sleep(5)
        if url not in self.pages:
            raise ConnectionError("Name or service not known")
        return self.pages[url]


def run(params, client):
    async def go():
        return [r async for r in fetch_records(params, client, log=lambda *_: None)]
    return asyncio.run(go())


def test_fetch_records_success_errors_and_limits():
    pages = {
        "https://wp.com": Resp("https://www.wp.com/", 200, WP_HTML, {"server": "nginx", "set-cookie": ["PHPSESSID=1"]}),
        "https://gone.com": Resp("https://gone.com", 404, "nope"),
        "https://pdf.com": Resp("https://pdf.com", 200, "%PDF", {"content-type": "application/pdf"}),
    }
    params = validate_input({"startUrls": ["wp.com", "gone.com", "pdf.com", "nxdomain.com", "extra.com"],
                             "maxResults": 4})
    recs = {r["url"]: r for r in run(params, FakeClient(pages))}
    assert set(recs) == {"https://wp.com", "https://gone.com", "https://pdf.com", "https://nxdomain.com"}
    ok = recs["https://wp.com"]
    assert "error" not in ok and ok["finalUrl"] == "https://www.wp.com/" and "WordPress" in ok["technologyNames"]
    assert "PHP" in ok["technologyNames"]
    assert recs["https://gone.com"]["statusCode"] == 404 and "404" in recs["https://gone.com"]["error"]
    assert "HTML" in recs["https://pdf.com"]["error"]
    assert "Connection failed" in recs["https://nxdomain.com"]["error"]


def test_fetch_records_timeout_is_error():
    pages = {"https://slow.com": Resp("https://slow.com", 200, "<html></html>")}
    params = validate_input({"startUrls": ["slow.com"], "requestTimeoutSecs": 5})
    params["requestTimeoutSecs"] = 0.05
    recs = run(params, FakeClient(pages, slow={"https://slow.com"}))
    assert recs[0]["error"].startswith("Timed out")


def test_input_schema_categories_match_signatures():
    import json
    import pathlib
    schema = json.loads((pathlib.Path(__file__).parent.parent / ".actor" / "input_schema.json").read_text())
    enum = schema["properties"]["categories"]["items"]["enum"]
    assert sorted(enum) == sorted({s["category"] for s in SIGNATURES.values()})


# ------------------------------------------------------------ e-mail via DNS (MX e SPF)

from src.core import email_domain, email_provider, lookup_email_dns, spf_mechanisms  # noqa: E402


def test_spf_mechanisms_reads_include_and_redirect_only_from_spf():
    txt = ['"v=spf1 include:_spf.google.com include:SendGrid.net ~include:mail.zendesk.com -all"',
           "google-site-verification=abc", "v=spf1 redirect=_spf.example.net"]
    assert spf_mechanisms(txt) == ["_spf.google.com", "sendgrid.net", "mail.zendesk.com", "_spf.example.net"]
    assert spf_mechanisms(["hello world"]) == [] and spf_mechanisms(None) == []


def test_email_domain_strips_www_only():
    assert email_domain("https://www.acme.com/pricing") == "acme.com"
    assert email_domain("https://shop.acme.com") == "shop.acme.com"
    assert email_domain("https://www.com") == "www.com"


def test_email_provider_by_mx_then_spf_behind_gateway():
    assert email_provider(["aspmx.l.google.com.", "alt1.aspmx.l.google.com"], []) == \
        {"provider": "Google Workspace", "source": "mx", "security": None}
    behind = email_provider(["us-smtp-inbound-1.mimecast.com"], ["spf.protection.outlook.com"])
    assert behind == {"provider": "Microsoft 365", "source": "spf", "security": "Mimecast"}
    assert email_provider([], [])["provider"] is None


def test_detect_email_techs_from_dns_with_high_confidence():
    t = names(detect({}, [], "<html></html>", mx_hosts=["acme-com.mail.protection.outlook.com"],
                     spf_includes=["spf.protection.outlook.com", "sendgrid.net", "amazonses.com",
                                   "servers.mcsv.net", "1234.hubspotemail.net"]))
    assert {"Microsoft 365", "SendGrid", "Amazon SES", "Mailchimp", "HubSpot"} <= set(t)
    assert t["Microsoft 365"]["confidence"] == "high" and len(t["Microsoft 365"]["evidence"]) == 2
    assert t["SendGrid"]["category"] == "Email delivery"


def test_dns_patterns_do_not_cross_match():
    t = names(detect({}, [], "", mx_hosts=["mx.notgoogle.com.evil.org", "mail.example.com"],
                     spf_includes=["google.com.example.net"]))
    assert t == {}


def test_build_record_email_block_and_category_filter():
    dns = {"domain": "acme.com", "mx": ["aspmx.l.google.com"], "txt": ["v=spf1 include:mailgun.org ~all"], "error": None}
    rec = build_record("https://acme.com", "https://www.acme.com/", 200, {}, [], "<html></html>",
                       categories={"Email hosting"}, dns=dns)
    assert rec["emailProvider"] == "Google Workspace"
    assert rec["email"] == {"domain": "acme.com", "checked": True, "provider": "Google Workspace",
                            "providerSource": "mx", "security": None,
                            "mxRecords": ["aspmx.l.google.com"], "spfIncludes": ["mailgun.org"]}
    assert rec["technologyNames"] == ["Google Workspace"]  # Mailgun filtrado pela categoria


def test_build_record_without_dns_has_no_email_fields():
    rec = build_record("https://ex.com", "https://ex.com", 200, {}, [], "<html></html>")
    assert "email" not in rec and "emailProvider" not in rec


def test_lookup_email_dns_errors_and_timeouts_are_soft():
    async def resolve(name, rtype):
        if rtype == "MX":
            raise RuntimeError("SERVFAIL")
        await asyncio.sleep(5)

    out = asyncio.run(lookup_email_dns("acme.com", resolve, timeout=0.05))
    assert out["mx"] == [] and out["txt"] == []
    assert out["error"] == "DNS lookup failed: MX RuntimeError, TXT timeout"
    assert asyncio.run(lookup_email_dns("localhost", resolve))["error"] == "No domain name to look up."


def test_fetch_records_with_dns_and_toggle_off():
    pages = {"https://acme.com": Resp("https://www.acme.com/", 200, "<html></html>")}
    asked = []

    async def resolve(name, rtype):
        asked.append((name, rtype))
        return {"MX": ["mx01.mail.icloud.com"], "TXT": ["v=spf1 include:icloud.com ~all"]}[rtype]

    async def go(params):
        return [r async for r in fetch_records(params, FakeClient(pages), log=lambda *_: None, resolve=resolve)]

    rec = asyncio.run(go(validate_input({"startUrls": ["acme.com"]})))[0]
    assert asked == [("acme.com", "MX"), ("acme.com", "TXT")]
    assert rec["emailProvider"] == "iCloud Mail" and rec["email"]["checked"] is True
    off = asyncio.run(go(validate_input({"startUrls": ["acme.com"], "checkEmailDns": False})))[0]
    assert "email" not in off and len(asked) == 2


def test_failed_site_skips_dns():
    asked = []

    async def resolve(name, rtype):
        asked.append(name)
        return []

    async def go():
        params = validate_input({"startUrls": ["gone.com"]})
        return [r async for r in fetch_records(params, FakeClient({}), log=lambda *_: None, resolve=resolve)]

    assert "error" in asyncio.run(go())[0] and asked == []

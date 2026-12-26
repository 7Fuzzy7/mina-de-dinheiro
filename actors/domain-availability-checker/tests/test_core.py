import asyncio
import datetime as dt
import json

import httpx
import pytest

from src.core import (BOOTSTRAP_URL, InputError, check_domains, dns_lookup, invalid_records, normalize_domain,
                      parse_bootstrap, parse_rdap_domain, rdap_base_for, rdap_lookup, validate_input)

BOOTSTRAP = {
    "version": "1.0",
    "services": [
        [["com", "net"], ["http://rdap.verisign.example/com/v1/", "https://rdap.verisign.example/com/v1/"]],
        [["io"], ["https://rdap.identitydigital.example/rdap"]],
        [["uk", "co.uk"], ["https://rdap.nominet.example/uk/"]],
    ],
}

REGISTERED = {
    "objectClassName": "domain",
    "ldhName": "GOOGLE.COM",
    "status": ["client delete prohibited", "server transfer prohibited"],
    "events": [
        {"eventAction": "registration", "eventDate": "1997-09-15T04:00:00Z"},
        {"eventAction": "expiration", "eventDate": "2028-09-14T04:00:00Z"},
        {"eventAction": "last changed", "eventDate": "2019-09-09T15:39:04Z"},
        {"eventAction": "last update of RDAP database", "eventDate": "2026-12-26T10:00:00Z"},
    ],
    "entities": [
        {"objectClassName": "entity", "roles": ["registrant"],
         "vcardArray": ["vcard", [["version", {}, "text", "4.0"], ["fn", {}, "text", "Jane Private Person"],
                                  ["email", {}, "text", "jane@example.org"]]]},
        {"objectClassName": "entity", "handle": "292", "roles": ["registrar"],
         "publicIds": [{"type": "IANA Registrar ID", "identifier": "292"}],
         "vcardArray": ["vcard", [["version", {}, "text", "4.0"], ["fn", {}, "text", "MarkMonitor Inc."]]]},
    ],
    "nameservers": [{"objectClassName": "nameserver", "ldhName": "NS1.GOOGLE.COM"},
                    {"objectClassName": "nameserver", "ldhName": "NS2.GOOGLE.COM."}],
    "secureDNS": {"delegationSigned": False},
}


def run(coro):
    return asyncio.run(coro)


async def no_sleep(_):
    return None


def client_for(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def collect(params, handler, resolve_ns=None, table=None):
    out = []
    async with client_for(handler) as client:
        async for rec in check_domains(params, client, resolve_ns=resolve_ns, table=table, sleep=no_sleep):
            out.append(rec)
    return out


# ------------------------------------------------------------ entrada

def test_normalize_domain_cleans_urls_and_www():
    assert normalize_domain("https://WWW.Example.com/pricing?x=1") == "example.com"
    assert normalize_domain("example.com/path") == "example.com"
    assert normalize_domain("  shop.example.co.uk. ") == "example.co.uk"
    assert normalize_domain("a.b.example.com") == "example.com"
    assert normalize_domain("acme.com.br") == "acme.com.br"
    assert normalize_domain("blog.acme.io") == "acme.io"
    assert normalize_domain("") == ""


def test_normalize_domain_idn_to_punycode():
    assert normalize_domain("café.com") == "xn--caf-dma.com"


@pytest.mark.parametrize("bad", ["localhost", "-bad.com", "bad-.com", "a..com", "1.2.3.4", "x" * 64 + ".com",
                                 "under_score.com"])
def test_normalize_domain_rejects_invalid(bad):
    with pytest.raises(InputError):
        normalize_domain(bad)


def test_input_dedupes_and_keeps_invalid_rows():
    p = validate_input({"domains": ["example.com", "https://www.example.com", "not a domain!", "b.io, c.net"]})
    assert [r["domain"] for r in p["rows"]] == ["example.com", "b.io", "c.net"]
    assert [i["input"] for i in p["invalid"]] == ["not", "a", "domain!"]
    assert p["maxResults"] == 1000 and p["maxConcurrency"] == 5 and p["dnsFallback"] is True


def test_input_names_times_tlds():
    p = validate_input({"names": ["Acme"], "tlds": [".com", "io", "co.uk"]})
    assert [r["domain"] for r in p["rows"]] == ["acme.com", "acme.io", "acme.co.uk"]
    default = validate_input({"names": ["acme"]})
    assert len(default["rows"]) == 8 and default["rows"][0]["domain"] == "acme.com"


def test_input_name_with_dot_is_invalid_not_fatal():
    p = validate_input({"names": ["acme.com"], "domains": ["ok.com"]})
    assert [r["domain"] for r in p["rows"]] == ["ok.com"]
    assert "dots" in p["invalid"][0]["error"]


def test_input_requires_something_and_bounds():
    with pytest.raises(InputError):
        validate_input({})
    with pytest.raises(InputError):
        validate_input({"domains": ["a.com"], "maxResults": 0})
    with pytest.raises(InputError):
        validate_input({"domains": ["a.com"], "maxConcurrency": 50})
    with pytest.raises(InputError):
        validate_input({"domains": ["a.com"], "requestTimeoutSecs": 1})


def test_max_results_cuts_rows():
    p = validate_input({"domains": [f"d{i}.com" for i in range(10)], "maxResults": 3})
    assert len(p["rows"]) == 3


# ------------------------------------------------------------ bootstrap

def test_bootstrap_prefers_https_and_adds_slash():
    t = parse_bootstrap(BOOTSTRAP)
    assert t["com"] == "https://rdap.verisign.example/com/v1/"
    assert t["io"] == "https://rdap.identitydigital.example/rdap/"


def test_rdap_base_uses_longest_suffix():
    t = parse_bootstrap(BOOTSTRAP)
    assert rdap_base_for("acme.co.uk", t) == "https://rdap.nominet.example/uk/"
    assert rdap_base_for("acme.com", t) == "https://rdap.verisign.example/com/v1/"
    assert rdap_base_for("acme.de", t) is None


# ------------------------------------------------------------ RDAP

def test_parse_rdap_keeps_registrar_and_never_registrant():
    now = dt.datetime(2026, 12, 26, tzinfo=dt.timezone.utc)
    d = parse_rdap_domain(REGISTERED, now=now)
    assert d["registrar"] == "MarkMonitor Inc." and d["registrarIanaId"] == "292"
    assert d["createdAt"] == "1997-09-15T04:00:00Z" and d["expiresAt"] == "2028-09-14T04:00:00Z"
    assert d["updatedAt"] == "2019-09-09T15:39:04Z"
    assert d["daysToExpiry"] == 628
    assert d["nameservers"] == ["ns1.google.com", "ns2.google.com"]
    assert d["dnssec"] is False
    flat = json.dumps(d)
    assert "Jane" not in flat and "jane@" not in flat


def test_rdap_lookup_200_404_and_errors():
    def handler(req):
        name = req.url.path.rsplit("/", 1)[-1]
        if name == "google.com":
            return httpx.Response(200, json=REGISTERED)
        if name == "free.com":
            return httpx.Response(404, json={"errorCode": 404})
        if name == "bad.com":
            return httpx.Response(400)
        return httpx.Response(200, text="<html>not json</html>")

    async def go():
        async with client_for(handler) as c:
            base = "https://rdap.verisign.example/com/v1/"
            return [await rdap_lookup(d, base, c, sleep=no_sleep) for d in ("google.com", "free.com", "bad.com", "x.com")]

    reg, free, bad, notjson = run(go())
    assert reg["availability"] == "registered" and reg["registrar"] == "MarkMonitor Inc."
    assert free["availability"] == "available"
    assert bad["availability"] == "unknown" and bad["error"] == "HTTP 400"
    assert notjson["availability"] == "unknown" and "JSON" in notjson["error"]


def test_rdap_lookup_retries_429_then_answers():
    calls = {"n": 0}
    waits = []

    def handler(req):
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(429, headers={"Retry-After": "2"})
        return httpx.Response(404)

    async def sleep(s):
        waits.append(s)

    async def go():
        async with client_for(handler) as c:
            return await rdap_lookup("x.com", "https://r.example/", c, sleep=sleep)

    r = run(go())
    assert r["availability"] == "available" and calls["n"] == 3 and waits == [2.0, 2.0]


def test_rdap_lookup_gives_up_after_retries():
    def handler(req):
        raise httpx.ConnectError("boom")

    async def go():
        async with client_for(handler) as c:
            return await rdap_lookup("x.com", "https://r.example/", c, sleep=no_sleep)

    r = run(go())
    assert r["availability"] == "unknown" and "ConnectError" in r["error"]


# ------------------------------------------------------------ DNS

def test_dns_lookup_outcomes():
    async def resolver(domain):
        return {"gone.de": "NXDOMAIN", "odd.de": "NOANSWER", "boom.de": None}.get(domain, ["NS1.Host.de."])

    async def failing(domain):
        raise TimeoutError()

    assert run(dns_lookup("gone.de", resolver))["availability"] == "likely_available"
    assert run(dns_lookup("odd.de", resolver))["availability"] == "registered"
    r = run(dns_lookup("taken.de", resolver))
    assert r["availability"] == "registered" and r["nameservers"] == ["ns1.host.de"]
    assert run(dns_lookup("t.de", failing))["availability"] == "unknown"


# ------------------------------------------------------------ execução completa

def test_check_domains_end_to_end_keeps_order_and_flags():
    def handler(req):
        if str(req.url) == BOOTSTRAP_URL:
            return httpx.Response(200, json=BOOTSTRAP)
        name = req.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, json=REGISTERED) if name == "google.com" else httpx.Response(404)

    async def resolver(domain):
        return "NXDOMAIN"

    params = validate_input({"domains": ["google.com", "free-123.io", "nada.de"]})
    out = run(collect(params, handler, resolve_ns=resolver))
    assert [r["domain"] for r in out] == ["google.com", "free-123.io", "nada.de"]
    assert [r["availability"] for r in out] == ["registered", "available", "likely_available"]
    assert [r["available"] for r in out] == [False, True, True]
    assert out[0]["source"] == "rdap" and out[2]["source"] == "dns"
    assert out[1]["rdapUrl"] == "https://rdap.identitydigital.example/rdap/domain/free-123.io"
    assert all(r["checkedAt"].endswith("Z") for r in out)


def test_check_domains_without_bootstrap_falls_back_to_dns():
    def handler(req):
        return httpx.Response(503)

    async def resolver(domain):
        return ["ns.example."]

    params = validate_input({"domains": ["a.com"]})
    out = run(collect(params, handler, resolve_ns=resolver))
    assert out[0]["availability"] == "registered" and out[0]["source"] == "dns"


def test_check_domains_dns_off_gives_unknown():
    params = validate_input({"domains": ["a.de"], "dnsFallback": False})
    out = run(collect(params, lambda r: httpx.Response(404), table=parse_bootstrap(BOOTSTRAP)))
    assert out[0]["availability"] == "unknown" and out[0]["available"] is None


def test_invalid_records_are_listed():
    params = validate_input({"domains": ["ok.com", "bad_domain.com"]})
    recs = invalid_records(params)
    assert len(recs) == 1 and recs[0]["availability"] == "invalid" and recs[0]["input"] == "bad_domain.com"

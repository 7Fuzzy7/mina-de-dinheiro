import asyncio
import base64
import json
import socket

import httpx
import pytest

from src.core import (DEFAULT_USER_AGENT, InputError, build_request, ensure_public, fetch_records,
                      is_public_ip, send_request, validate_input, BlockedAddress)


def run(coro):
    return asyncio.run(coro)


async def public_resolver(host):
    if host.endswith("nx.test"):
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
    if host == "evil.test":
        return ["169.254.169.254"]
    if host == "mixed.test":
        return ["93.184.215.14", "10.0.0.5"]
    return ["93.184.215.14"]


async def no_sleep(_secs):
    return None


def params_for(**raw):
    raw.setdefault("requests", raw.pop("reqs", None) or [{"url": "https://api.test/x"}])
    return validate_input(raw)


def collect(params, handler, resolver=public_resolver, sleep=no_sleep):
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return [r async for r in fetch_records(params, client, log=lambda m: None,
                                                    resolver=resolver, sleep=sleep)]
    return run(go())


# ------------------------------------------------------------ entrada

def test_defaults_and_simple_urls():
    p = validate_input({"urls": ["api.test/a", {"url": "https://api.test/b"}]})
    assert [r["url"] for r in p["requests"]] == ["https://api.test/a", "https://api.test/b"]
    assert all(r["method"] == "GET" for r in p["requests"])
    assert p["maxResults"] == 1000 and p["maxConcurrency"] == 5 and p["maxRetries"] == 1
    assert p["requests"][0]["headers"]["User-Agent"] == DEFAULT_USER_AGENT


def test_requires_some_request():
    with pytest.raises(InputError):
        validate_input({})
    with pytest.raises(InputError):
        validate_input({"requests": [], "urls": [""]})


def test_bounds_and_method():
    with pytest.raises(InputError):
        params_for(maxResults=0)
    with pytest.raises(InputError):
        params_for(maxConcurrency=51)
    with pytest.raises(InputError):
        params_for(method="FETCH")
    with pytest.raises(InputError):
        params_for(maxResponseKb="big")


def test_defaults_merge_with_per_request_values():
    p = params_for(
        method="POST",
        headers={"Accept": "application/json", "X-Team": "a"},
        queryParams={"v": 2, "debug": True},
        jsonBody='{"hello": "world"}',
        authorization="Bearer s3cret",
        reqs=[{"url": "https://api.test/1"},
              {"url": "https://api.test/2", "method": "put", "headers": {"X-Team": "b"},
               "params": {"v": 3}, "json": {"n": 2}, "label": "row-2"},
              {"url": "https://api.test/3", "method": "GET"}])
    r1, r2, r3 = p["requests"]
    assert r1["method"] == "POST" and r1["json"] == {"hello": "world"}
    assert r1["headers"]["Authorization"] == "Bearer s3cret"
    assert r1["params"] == {"v": "2", "debug": "true"}
    assert r2["method"] == "PUT" and r2["json"] == {"n": 2} and r2["label"] == "row-2"
    assert r2["headers"]["X-Team"] == "b" and r2["params"]["v"] == "3"
    assert r3["method"] == "GET" and r3["json"] is None  # GET não herda corpo padrão


def test_invalid_rows_do_not_stop_the_batch():
    defaults = {"method": "GET", "headers": {}, "params": {}, "json": None, "authorization": ""}
    assert "invalid" in build_request({"url": "ftp://x.test"}, 0, defaults)
    assert "invalid" in build_request({"url": "https://a.test", "json": {}, "body": "x", "method": "POST"}, 1, defaults)
    assert "invalid" in build_request({"url": "https://a.test", "body": "x"}, 2, defaults)  # GET com corpo
    assert "invalid" in build_request({"url": "https://a.test", "headers": {"Bad\nName": "1"}}, 3, defaults)
    assert "invalid" in build_request(42, 4, defaults)
    ok = build_request({"url": "https://a.test", "method": "post", "body": {"a": 1}}, 5, defaults)
    assert ok["json"] == {"a": 1} and ok["body"] is None


def test_invalid_default_json():
    with pytest.raises(InputError):
        params_for(jsonBody="{not json")


# ------------------------------------------------------------ endereços

def test_public_ip_rules():
    assert is_public_ip("93.184.215.14")
    for ip in ("127.0.0.1", "10.1.2.3", "192.168.0.1", "172.16.5.5", "169.254.169.254", "::1",
               "fd00::1", "0.0.0.0", "100.64.0.1", "::ffff:127.0.0.1", "224.0.0.1"):
        assert not is_public_ip(ip), ip


def test_ensure_public_blocks_internal_hosts():
    for url in ("http://localhost:8080/", "http://127.0.0.1/", "http://evil.test/", "http://mixed.test/",
                "http://metadata.google.internal/"):
        with pytest.raises(BlockedAddress):
            run(ensure_public(url, public_resolver))
    run(ensure_public("https://api.test/", public_resolver))


# ------------------------------------------------------------ envio

def test_json_post_round_trip_and_no_secret_echo():
    seen = {}

    def handler(request):
        seen["method"] = request.method
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content)
        return httpx.Response(201, json={"id": 7, "ok": True}, headers={"X-Rate-Remaining": "99"})

    p = params_for(authorization="Bearer s3cret",
                   reqs=[{"url": "https://api.test/items", "method": "POST", "params": {"q": "a b"},
                          "json": {"name": "x"}, "label": "crm-42"}])
    [rec] = collect(p, handler)
    assert seen == {"method": "POST", "url": "https://api.test/items?q=a+b", "auth": "Bearer s3cret",
                    "body": {"name": "x"}}
    assert rec["statusCode"] == 201 and rec["ok"] is True and rec["error"] is None
    assert rec["json"] == {"id": 7, "ok": True} and rec["body"] is None
    assert rec["label"] == "crm-42" and rec["responseHeaders"]["x-rate-remaining"] == "99"
    assert "Authorization" in rec["sentHeaderNames"]
    assert "s3cret" not in json.dumps(rec)


def test_form_and_text_bodies():
    bodies = []

    def handler(request):
        bodies.append((request.headers.get("content-type", ""), request.content.decode()))
        return httpx.Response(200, text="ok", headers={"content-type": "text/plain"})

    p = params_for(reqs=[{"url": "https://api.test/f", "method": "POST", "form": {"a": 1, "b": "x y"}},
                         {"url": "https://api.test/t", "method": "PATCH", "body": "<x/>",
                          "headers": {"Content-Type": "application/xml"}}])
    recs = collect(p, handler)
    assert bodies[0][0].startswith("application/x-www-form-urlencoded") and bodies[0][1] == "a=1&b=x+y"
    assert bodies[1] == ("application/xml", "<x/>")
    assert [r["body"] for r in recs] == ["ok", "ok"]


def test_http_errors_are_answered_and_charged_but_not_ok():
    p = params_for(reqs=[{"url": "https://api.test/missing"}])
    [rec] = collect(p, lambda r: httpx.Response(404, json={"error": "not found"}))
    assert rec["error"] is None and rec["statusCode"] == 404 and rec["ok"] is False
    assert rec["json"] == {"error": "not found"}


def test_retries_on_503_then_success_and_honors_retry_after():
    calls, waits = [], []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(503, headers={"Retry-After": "3"})
        return httpx.Response(200, json=[1, 2])

    async def sleep(s):
        waits.append(s)

    p = params_for(maxRetries=2)
    [rec] = collect(p, handler, sleep=sleep)
    assert rec["statusCode"] == 200 and rec["attempts"] == 2 and rec["json"] == [1, 2]
    assert waits == [3.0]


def test_retries_exhausted_returns_last_answer():
    p = params_for(maxRetries=1)
    [rec] = collect(p, lambda r: httpx.Response(429, text="slow down"))
    assert rec["statusCode"] == 429 and rec["attempts"] == 2 and rec["error"] is None


def test_network_error_and_dns_failure_are_free():
    def handler(request):
        raise httpx.ConnectError("connection refused")

    p = params_for(maxRetries=1, reqs=[{"url": "https://api.test/down"}, {"url": "https://nx.test/"}])
    down, nx = collect(p, handler)
    assert down["error"].startswith("Connection failed") and down["attempts"] == 2
    assert "DNS lookup failed" in nx["error"] and nx["statusCode"] is None


def test_blocked_address_is_not_sent():
    sent = []
    p = params_for(reqs=[{"url": "http://evil.test/latest/meta-data"}])
    [rec] = collect(p, lambda r: sent.append(1) or httpx.Response(200))
    assert sent == [] and rec["error"].startswith("Blocked") and rec["attempts"] == 1


def test_redirects_followed_rechecked_and_secret_dropped_cross_host():
    seen = []

    def handler(request):
        seen.append((str(request.url), request.headers.get("authorization")))
        if request.url.host == "api.test":
            return httpx.Response(302, headers={"Location": "https://cdn.test/final"})
        return httpx.Response(200, text="done", headers={"content-type": "text/plain"})

    p = params_for(authorization="Bearer s3cret")
    [rec] = collect(p, handler)
    assert seen == [("https://api.test/x", "Bearer s3cret"), ("https://cdn.test/final", None)]
    assert rec["finalUrl"] == "https://cdn.test/final" and rec["redirects"][0]["statusCode"] == 302


def test_redirect_to_internal_address_is_blocked():
    p = params_for()
    [rec] = collect(p, lambda r: httpx.Response(302, headers={"Location": "http://127.0.0.1/admin"}))
    assert rec["error"].startswith("Blocked")


def test_redirects_not_followed_when_disabled():
    p = params_for(followRedirects=False)
    [rec] = collect(p, lambda r: httpx.Response(301, headers={"Location": "https://other.test/"}))
    assert rec["statusCode"] == 301 and rec["redirects"] == []


def test_large_body_truncated_and_binary_base64():
    p = params_for(maxResponseKb=1, reqs=[{"url": "https://api.test/big"}, {"url": "https://api.test/img"}])

    def handler(request):
        if request.url.path == "/big":
            return httpx.Response(200, json={"data": "x" * 5000})
        return httpx.Response(200, content=b"\x89PNG\r\n", headers={"content-type": "image/png"})

    big, img = collect(p, handler)
    assert big["bodyTruncated"] is True and big["bodyBytes"] == 1024 and big["json"] is None
    assert big["body"].startswith('{"data":"x')
    assert base64.b64decode(img["bodyBase64"]) == b"\x89PNG\r\n" and img["body"] is None


def test_head_request_reads_no_body():
    p = params_for(reqs=[{"url": "https://api.test/h", "method": "HEAD"}])
    [rec] = collect(p, lambda r: httpx.Response(200, headers={"content-length": "10"}))
    assert rec["statusCode"] == 200 and rec["bodyBytes"] == 0


def test_order_preserved_and_max_results_and_invalid_rows():
    async def slow_first(request):
        if request.url.path == "/0":
            await asyncio.sleep(0.05)
        return httpx.Response(200, json={"path": request.url.path})

    reqs = [{"url": f"https://api.test/{i}"} for i in range(4)] + [{"url": "ftp://bad"}]
    p = params_for(reqs=reqs, maxConcurrency=4)
    recs = collect(p, slow_first)
    assert [r["index"] for r in recs] == [0, 1, 2, 3, 4]
    assert recs[0]["json"] == {"path": "/0"}
    assert recs[4]["error"].endswith("Not sent, not charged.")

    p2 = params_for(reqs=reqs, maxResults=2)
    assert len(collect(p2, slow_first)) == 2


def test_parse_json_off_returns_text():
    p = params_for(parseJson=False, includeResponseHeaders=False)
    [rec] = collect(p, lambda r: httpx.Response(200, json={"a": 1}))
    assert rec["json"] is None and json.loads(rec["body"]) == {"a": 1} and rec["responseHeaders"] is None


def test_send_request_timeout_is_free():
    async def hang(request):
        await asyncio.sleep(5)
        return httpx.Response(200)

    p = params_for(requestTimeoutSecs=1, maxRetries=0)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(hang)) as client:
            return await send_request(p["requests"][0], client, p, public_resolver, no_sleep)

    rec = run(go())
    assert rec["error"].startswith("Timed out") and rec["statusCode"] is None


# ---------------------------------------------------------------- callback e lookupKey

def test_lookup_key_is_alias_of_label():
    params = params_for(reqs=[{"url": "https://api.test/a", "lookupKey": "row-7"},
                              {"url": "https://api.test/b", "label": "L", "lookupKey": "ignored"},
                              {"url": "ftp://bad", "lookupKey": "row-9"}])
    reqs = params["requests"]
    assert [r["label"] for r in reqs] == ["row-7", "L", "row-9"]
    assert reqs[2]["invalid"]


def test_callback_url_validation():
    assert params_for()["callbackUrl"] is None
    assert params_for(callbackUrl="hooks.test/in")["callbackUrl"] == "https://hooks.test/in"
    with pytest.raises(InputError):
        params_for(callbackUrl="ftp://hooks.test/in")
    with pytest.raises(InputError):
        params_for(callbackAuthorization="Bearer x")
    with pytest.raises(InputError):
        params_for(callbackUrl="https://hooks.test/in", callbackAuthorization="a\nb")


def test_callback_posts_every_row_including_failures():
    seen = []

    def handler(request):
        if request.url.host == "hooks.test":
            seen.append((dict(request.headers), json.loads(request.content)))
            return httpx.Response(200)
        return httpx.Response(200, json={"ok": True})

    params = params_for(reqs=[{"url": "https://api.test/a", "lookupKey": "r1"},
                              {"url": "https://evil.test/meta", "label": "r2"}],
                        callbackUrl="https://hooks.test/in", callbackAuthorization="Bearer cb-secret")
    recs = collect(params, handler)
    assert [r["callbackStatus"] for r in recs] == [200, 200]
    assert all(r["callbackError"] is None for r in recs)
    assert recs[0]["error"] is None and recs[1]["error"]  # a linha bloqueada segue grátis
    labels = sorted(body["label"] for _, body in seen)
    assert labels == ["r1", "r2"]
    assert all(h["authorization"] == "Bearer cb-secret" for h, _ in seen)
    assert all(h["content-type"] == "application/json" for h, _ in seen)
    assert "cb-secret" not in json.dumps(recs)  # o segredo nunca vai para o dataset


def test_callback_retries_once_then_reports_error_without_touching_row():
    calls = {"n": 0}

    def handler(request):
        if request.url.host == "hooks.test":
            calls["n"] += 1
            return httpx.Response(503)
        return httpx.Response(200, json={"v": 1})

    recs = collect(params_for(callbackUrl="https://hooks.test/in"), handler)
    assert calls["n"] == 2
    assert recs[0]["callbackStatus"] == 503 and "503" in recs[0]["callbackError"]
    assert recs[0]["error"] is None and recs[0]["json"] == {"v": 1}  # a requisição segue cobrável


def test_callback_4xx_is_not_retried_and_redirect_not_followed():
    calls = {"n": 0}

    def handler(request):
        if request.url.host == "hooks.test":
            calls["n"] += 1
            if request.url.path == "/moved":
                return httpx.Response(302, headers={"location": "http://169.254.169.254/"})
            return httpx.Response(401)
        return httpx.Response(200, json={})

    recs = collect(params_for(callbackUrl="https://hooks.test/in"), handler)
    assert calls["n"] == 1 and recs[0]["callbackStatus"] == 401
    calls["n"] = 0
    recs = collect(params_for(callbackUrl="https://hooks.test/moved"), handler)
    assert calls["n"] == 1 and recs[0]["callbackStatus"] == 302 and recs[0]["callbackError"]


def test_callback_to_internal_address_is_blocked():
    def handler(request):
        assert request.url.host != "evil.test"
        return httpx.Response(200, json={})

    recs = collect(params_for(callbackUrl="https://evil.test/in"), handler)
    assert recs[0]["callbackStatus"] is None
    assert recs[0]["callbackError"].startswith("Callback blocked")
    assert recs[0]["error"] is None


def test_callback_network_error_is_reported():
    def handler(request):
        if request.url.host == "hooks.test":
            raise httpx.ConnectError("refused")
        return httpx.Response(200, json={})

    recs = collect(params_for(callbackUrl="https://hooks.test/in"), handler)
    assert recs[0]["callbackStatus"] is None and "ConnectError" in recs[0]["callbackError"]


def test_no_callback_fields_without_callback_url():
    recs = collect(params_for(), lambda r: httpx.Response(200, json={}))
    assert "callbackStatus" not in recs[0]

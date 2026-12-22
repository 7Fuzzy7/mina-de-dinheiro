import asyncio
import http.server
import shutil
import threading

import pytest

from src.core import InputError, capture, hide_css, store_key, validate_input

CHROME = shutil.which("google-chrome") or shutil.which("chromium")


def test_defaults_and_dedupe():
    p = validate_input({"urls": ["example.com", {"url": "https://example.com"}]})
    assert p["urls"] == ["https://example.com"]
    assert p["device"] == "desktop" and p["format"] == "png" and p["fullPage"] is True


@pytest.mark.parametrize("raw", [{}, {"urls": ["ftp://x"]}, {"urls": ["a.com"], "device": "watch"},
                                 {"urls": ["a.com"], "format": "gif"}, {"urls": ["a.com"], "delayMs": -1},
                                 {"urls": ["a.com"], "waitUntil": "never"}, {"urls": ["a.com"], "maxResults": 0}])
def test_invalid_input(raw):
    with pytest.raises(InputError):
        validate_input(raw)


def test_store_key_is_safe_and_unique():
    a = store_key("https://ex.com/a?b=1", "png")
    b = store_key("https://ex.com/a?b=2", "png")
    assert a != b and a.endswith(".png") and "?" not in a and "/" not in a


def test_hide_css():
    assert hide_css(["#cookie", ".ad"]) == "#cookie{visibility:hidden !important}.ad{visibility:hidden !important}"


@pytest.fixture(scope="module")
def server():
    class H(http.server.SimpleHTTPRequestHandler):
        def do_GET(self):
            body = b"<html><head><title>Hello</title></head><body style='height:3000px'>" \
                   b"<div id='cookie'>COOKIE</div><h1>Test page</h1></body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/"
    srv.shutdown()


@pytest.mark.skipif(not CHROME, reason="sem Chromium local")
@pytest.mark.parametrize("fmt,device", [("png", "desktop"), ("jpeg", "mobile"), ("pdf", "desktop")])
def test_capture_real_browser(server, fmt, device):
    from playwright.async_api import async_playwright

    async def go():
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(executable_path=CHROME, headless=True)
            try:
                return await capture(browser, server, validate_input(
                    {"urls": [server], "format": fmt, "device": device, "hideSelectors": ["#cookie"]}))
            finally:
                await browser.close()

    rec = asyncio.run(go())
    data = rec["_data"]
    assert rec["title"] == "Hello" and rec["httpStatus"] == 200
    magic = {"png": b"\x89PNG", "jpeg": b"\xff\xd8", "pdf": b"%PDF"}[fmt]
    assert data.startswith(magic) and len(data) > 1000


def test_viewport_width_and_scroll_options():
    p = validate_input({"urls": ["a.com"]})
    assert p["viewportWidth"] is None and p["scrollToBottom"] is False
    p = validate_input({"urls": ["a.com"], "viewportWidth": 1920, "scrollToBottom": True})
    assert p["viewportWidth"] == 1920 and p["scrollToBottom"] is True


@pytest.mark.parametrize("width", [100, 319, 3841])
def test_viewport_width_out_of_range(width):
    with pytest.raises(InputError):
        validate_input({"urls": ["a.com"], "viewportWidth": width})


LAZY_PAGE = """<html><head><title>Lazy</title></head><body style='margin:0'>
<div style='height:4000px'>top</div><div id='lazy' style='height:50px'></div>
<script>
new IntersectionObserver((es) => es.forEach((e) => { if (e.isIntersecting) {
  window.__loaded = true; document.getElementById('lazy').textContent = 'LOADED'; } }))
  .observe(document.getElementById('lazy'));
</script></body></html>"""


@pytest.mark.skipif(not CHROME, reason="sem Chromium local")
def test_scroll_to_bottom_triggers_lazy_content_and_returns_to_top():
    from playwright.async_api import async_playwright

    from src.core import scroll_to_bottom

    async def go():
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(executable_path=CHROME, headless=True)
            try:
                page = await browser.new_page(viewport={"width": 800, "height": 600})
                await page.set_content(LAZY_PAGE)
                before = await page.evaluate("window.__loaded === true")
                steps = await scroll_to_bottom(page, wait_ms=50)
                after = await page.evaluate("window.__loaded === true")
                y = await page.evaluate("window.scrollY")
                return before, steps, after, y
            finally:
                await browser.close()

    before, steps, after, y = asyncio.run(go())
    assert before is False and after is True and steps >= 5 and y == 0


@pytest.mark.skipif(not CHROME, reason="sem Chromium local")
def test_custom_viewport_width_sets_image_width(server):
    import struct

    from playwright.async_api import async_playwright

    async def go():
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(executable_path=CHROME, headless=True)
            try:
                return await capture(browser, server, validate_input(
                    {"urls": [server], "viewportWidth": 1000, "fullPage": False, "scrollToBottom": True}))
            finally:
                await browser.close()

    rec = asyncio.run(go())
    width = struct.unpack(">I", rec["_data"][16:20])[0]  # largura no cabeçalho IHDR do PNG
    assert rec["viewportWidth"] == 1000 and width == 1000


def test_user_data_is_kept_per_url():
    p = validate_input({"urls": [{"url": "a.com", "userData": {"rowId": 7}}, "b.com",
                                 {"url": "https://a.com", "userData": {"rowId": 8}}]})
    assert p["urls"] == ["https://a.com", "https://b.com"]
    assert p["userData"] == {"https://a.com": {"rowId": 7}}  # o primeiro vence, como na deduplicação


def test_wait_for_selector_option():
    assert validate_input({"urls": ["a.com"]})["waitForSelector"] is None
    assert validate_input({"urls": ["a.com"], "waitForSelector": "  #main "})["waitForSelector"] == "#main"
    with pytest.raises(InputError):
        validate_input({"urls": ["a.com"], "waitForSelector": "x" * 501})


@pytest.fixture(scope="module")
def spa_server():
    class H(http.server.SimpleHTTPRequestHandler):
        def do_GET(self):
            body = b"<html><head><title>SPA</title></head><body><div id='root'></div><script>" \
                   b"setTimeout(() => { const d = document.createElement('div'); d.id = 'ready';" \
                   b" d.textContent = 'READY'; document.body.appendChild(d); }, 600);</script></body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/"
    srv.shutdown()


@pytest.mark.skipif(not CHROME, reason="sem Chromium local")
def test_wait_for_selector_waits_for_late_element_and_fails_when_missing(spa_server):
    from playwright.async_api import async_playwright

    async def go():
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(executable_path=CHROME, headless=True)
            try:
                ok = await capture(browser, spa_server, validate_input(
                    {"urls": [spa_server], "waitForSelector": "#ready", "fullPage": False}))
                try:
                    await capture(browser, spa_server, validate_input(
                        {"urls": [spa_server], "waitForSelector": "#never", "pageTimeoutSecs": 5}))
                    missing = "captured"
                except Exception as exc:
                    missing = type(exc).__name__
                return ok, missing
            finally:
                await browser.close()

    ok, missing = asyncio.run(go())
    assert ok["title"] == "SPA" and ok["_data"].startswith(b"\x89PNG")
    assert missing == "TimeoutError"

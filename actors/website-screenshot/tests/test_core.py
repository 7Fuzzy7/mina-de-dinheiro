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

"""Núcleo do Website Screenshot: validação de input e captura com Playwright.

A captura recebe um `browser` já aberto, para poder ser testada localmente
com qualquer Chromium e rodar na Apify com a imagem oficial de Playwright.
"""
import datetime as dt
import hashlib
import re
from urllib.parse import urlparse

DEVICES = {
    "desktop": {"width": 1440, "height": 900, "scale": 1, "mobile": False},
    "laptop": {"width": 1280, "height": 800, "scale": 1, "mobile": False},
    "tablet": {"width": 820, "height": 1180, "scale": 2, "mobile": True},
    "mobile": {"width": 390, "height": 844, "scale": 3, "mobile": True},
}
FORMATS = {"png": "image/png", "jpeg": "image/jpeg", "pdf": "application/pdf"}
WAIT_UNTIL = ("load", "domcontentloaded", "networkidle")
MAX_FULL_PAGE_HEIGHT = 20000  # px, evita imagens gigantes


class InputError(ValueError):
    pass


def validate_input(raw: dict) -> dict:
    urls = [u.get("url") if isinstance(u, dict) else u for u in (raw.get("urls") or raw.get("startUrls") or [])]
    urls = [u.strip() for u in urls if u and str(u).strip()]
    if not urls:
        raise InputError("Informe ao menos uma URL em urls.")
    urls = [u if "://" in u else "https://" + u for u in urls]
    for u in urls:
        if urlparse(u).scheme not in ("http", "https") or not urlparse(u).netloc:
            raise InputError(f"URL inválida: {u}")
    device = raw.get("device", "desktop")
    if device not in DEVICES:
        raise InputError(f"device deve ser um de {', '.join(DEVICES)}")
    fmt = raw.get("format", "png")
    if fmt not in FORMATS:
        raise InputError("format deve ser png, jpeg ou pdf")
    wait_until = raw.get("waitUntil", "load")
    if wait_until not in WAIT_UNTIL:
        raise InputError(f"waitUntil deve ser um de {', '.join(WAIT_UNTIL)}")
    delay = int(raw.get("delayMs", 0))
    if not 0 <= delay <= 30000:
        raise InputError("delayMs deve estar entre 0 e 30000")
    quality = int(raw.get("jpegQuality", 80))
    if not 1 <= quality <= 100:
        raise InputError("jpegQuality deve estar entre 1 e 100")
    timeout = int(raw.get("pageTimeoutSecs", 45))
    if not 5 <= timeout <= 120:
        raise InputError("pageTimeoutSecs deve estar entre 5 e 120")
    max_results = int(raw.get("maxResults", 100))
    if not 1 <= max_results <= 10000:
        raise InputError("maxResults deve estar entre 1 e 10000")
    hide = [s for s in (raw.get("hideSelectors") or []) if s.strip()]
    return {"urls": list(dict.fromkeys(urls)), "device": device, "format": fmt, "fullPage": bool(raw.get("fullPage", True)),
            "waitUntil": wait_until, "delayMs": delay, "jpegQuality": quality, "pageTimeoutSecs": timeout,
            "maxResults": max_results, "hideSelectors": hide}


def store_key(url: str, fmt: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", urlparse(url).netloc + urlparse(url).path).strip("-")[:60] or "page"
    return f"{slug}-{hashlib.sha1(url.encode()).hexdigest()[:10]}.{fmt}"


def hide_css(selectors) -> str:
    return "".join(f"{s}{{visibility:hidden !important}}" for s in selectors)


async def capture(browser, url: str, params: dict) -> dict:
    """Abre a página, espera, captura. Devolve metadados e os bytes do arquivo."""
    d = DEVICES[params["device"]]
    context = await browser.new_context(viewport={"width": d["width"], "height": d["height"]},
                                        device_scale_factor=d["scale"], is_mobile=d["mobile"],
                                        has_touch=d["mobile"])
    page = await context.new_page()
    try:
        try:
            resp = await page.goto(url, wait_until=params["waitUntil"], timeout=params["pageTimeoutSecs"] * 1000)
        except Exception as exc:
            msg = str(exc)
            if "ERR_NAME_NOT_RESOLVED" in msg or params["waitUntil"] == "domcontentloaded":
                raise
            # Páginas pesadas às vezes nunca disparam "load"; tenta de novo com o HTML pronto.
            resp = await page.goto(url, wait_until="domcontentloaded", timeout=params["pageTimeoutSecs"] * 1000)
            await page.wait_for_timeout(2000)
        if params["hideSelectors"]:
            await page.add_style_tag(content=hide_css(params["hideSelectors"]))
        if params["delayMs"]:
            await page.wait_for_timeout(params["delayMs"])
        title = await page.title()
        if params["format"] == "pdf":
            data = await page.pdf(print_background=True, format="A4")
        else:
            full = params["fullPage"]
            if full:
                height = await page.evaluate("document.documentElement.scrollHeight")
                full = height <= MAX_FULL_PAGE_HEIGHT
            kwargs = {"full_page": full, "type": params["format"]}
            if params["format"] == "jpeg":
                kwargs["quality"] = params["jpegQuality"]
            data = await page.screenshot(**kwargs)
        return {
            "url": url,
            "finalUrl": page.url,
            "httpStatus": resp.status if resp else None,
            "title": title,
            "device": params["device"],
            "format": params["format"],
            "fullPage": params["fullPage"],
            "bytes": len(data),
            "takenAt": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "_data": data,
        }
    finally:
        await context.close()

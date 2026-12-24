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
COLOR_SCHEMES = ("no-preference", "light", "dark")
MAX_FULL_PAGE_HEIGHT = 20000  # px, evita imagens gigantes
SCROLL_STEP_WAIT_MS = 250  # espera entre passos da rolagem, para imagens "lazy" carregarem
SCROLL_SETTLE_MS = 3000  # teto da espera por rede ociosa depois da rolagem
# Falhas de rede passageiras (conexão caiu no meio, resposta vazia): tenta de novo
# antes de dar a página como falha. Domínio inexistente e timeout não entram.
TRANSIENT_NAV_ERRORS = ("chrome-error://", "ERR_CONNECTION_RESET", "ERR_CONNECTION_CLOSED",
                        "ERR_EMPTY_RESPONSE", "ERR_NETWORK_CHANGED", "ERR_CONNECTION_TIMED_OUT",
                        "ERR_HTTP2_PROTOCOL_ERROR", "ERR_SSL_PROTOCOL_ERROR")
NAV_RETRIES = 2
NAV_RETRY_WAIT_MS = 1500


class InputError(ValueError):
    pass


class HttpErrorPage(RuntimeError):
    """Página respondeu 4xx/5xx e o usuário pediu para pular (não é capturada nem cobrada)."""


def validate_input(raw: dict) -> dict:
    urls, user_data = [], {}
    for item in (raw.get("urls") or raw.get("startUrls") or []):
        u = item.get("url") if isinstance(item, dict) else item
        if not u or not str(u).strip():
            continue
        u = str(u).strip()
        u = u if "://" in u else "https://" + u
        urls.append(u)
        ud = item.get("userData") if isinstance(item, dict) else None
        if isinstance(ud, dict) and ud and u not in user_data:
            user_data[u] = ud
    if not urls:
        raise InputError("Informe ao menos uma URL em urls.")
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
    width = raw.get("viewportWidth")
    if width in (None, "", 0):
        width = None
    else:
        width = int(width)
        if not 320 <= width <= 3840:
            raise InputError("viewportWidth deve estar entre 320 e 3840")
    selector = (raw.get("waitForSelector") or "").strip() or None
    if selector and len(selector) > 500:
        raise InputError("waitForSelector deve ter no máximo 500 caracteres")
    element = (raw.get("elementSelector") or "").strip() or None
    if element and len(element) > 500:
        raise InputError("elementSelector deve ter no máximo 500 caracteres")
    color = raw.get("colorScheme") or "no-preference"
    if color not in COLOR_SCHEMES:
        raise InputError(f"colorScheme deve ser um de {', '.join(COLOR_SCHEMES)}")
    return {"urls": list(dict.fromkeys(urls)), "userData": user_data, "waitForSelector": selector,
            "elementSelector": element, "colorScheme": color, "skipHttpErrors": bool(raw.get("skipHttpErrors", False)), "device": device, "format": fmt, "fullPage": bool(raw.get("fullPage", True)),
            "waitUntil": wait_until, "delayMs": delay, "jpegQuality": quality, "pageTimeoutSecs": timeout,
            "maxResults": max_results, "hideSelectors": hide, "viewportWidth": width,
            "scrollToBottom": bool(raw.get("scrollToBottom", False))}


def store_key(url: str, fmt: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", urlparse(url).netloc + urlparse(url).path).strip("-")[:60] or "page"
    return f"{slug}-{hashlib.sha1(url.encode()).hexdigest()[:10]}.{fmt}"


SCROLL_JS = """async ([maxHeight, waitMs]) => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const step = Math.max(200, Math.floor(window.innerHeight * 0.9));
  let y = 0, steps = 0;
  while (steps < 200) {
    const height = document.documentElement.scrollHeight;
    if (y >= height || y >= maxHeight) break;
    y += step; steps += 1;
    window.scrollTo(0, y);
    await sleep(waitMs);
  }
  window.scrollTo(0, 0);
  return steps;
}"""


async def scroll_to_bottom(page, max_height: int = MAX_FULL_PAGE_HEIGHT, wait_ms: int = SCROLL_STEP_WAIT_MS) -> int:
    """Rola a página até o fim em passos (no máximo max_height px) e volta ao topo.

    Faz as imagens e seções carregadas sob demanda aparecerem na captura de página inteira.
    """
    steps = await page.evaluate(SCROLL_JS, [max_height, wait_ms])
    try:
        # As imagens que a rolagem disparou terminam de baixar; nunca espera mais que o teto.
        await page.wait_for_load_state("networkidle", timeout=SCROLL_SETTLE_MS)
    except Exception:
        pass
    await page.wait_for_timeout(300)
    return int(steps or 0)


def hide_css(selectors) -> str:
    return "".join(f"{s}{{visibility:hidden !important}}" for s in selectors)


def is_transient_nav_error(message: str) -> bool:
    return any(s in message for s in TRANSIENT_NAV_ERRORS)


async def goto_with_retry(page, url: str, wait_until: str, timeout_ms: int,
                          retries: int = NAV_RETRIES, wait_ms: int = NAV_RETRY_WAIT_MS):
    """page.goto com novas tentativas só para falhas de rede passageiras."""
    for attempt in range(retries + 1):
        try:
            return await page.goto(url, wait_until=wait_until, timeout=timeout_ms)
        except Exception as exc:
            if attempt >= retries or not is_transient_nav_error(str(exc)):
                raise
            await page.wait_for_timeout(wait_ms * (attempt + 1))


async def capture(browser, url: str, params: dict) -> dict:
    """Abre a página, espera, captura. Devolve metadados e os bytes do arquivo."""
    d = DEVICES[params["device"]]
    width = params.get("viewportWidth") or d["width"]
    context = await browser.new_context(viewport={"width": width, "height": d["height"]},
                                        device_scale_factor=d["scale"], is_mobile=d["mobile"],
                                        has_touch=d["mobile"],
                                        color_scheme=params.get("colorScheme") or "no-preference")
    page = await context.new_page()
    try:
        try:
            resp = await goto_with_retry(page, url, params["waitUntil"], params["pageTimeoutSecs"] * 1000)
        except Exception as exc:
            msg = str(exc)
            if ("ERR_NAME_NOT_RESOLVED" in msg or params["waitUntil"] == "domcontentloaded"
                    or is_transient_nav_error(msg)):
                raise
            # Páginas pesadas às vezes nunca disparam "load"; tenta de novo com o HTML pronto.
            resp = await goto_with_retry(page, url, "domcontentloaded", params["pageTimeoutSecs"] * 1000)
            await page.wait_for_timeout(2000)
        if params.get("skipHttpErrors") and resp is not None and resp.status >= 400:
            raise HttpErrorPage(f"HTTP {resp.status}: página de erro pulada, sem cobrança")
        if params.get("waitForSelector"):
            # Se o elemento não aparecer no prazo, a página conta como falha (não cobrada).
            await page.wait_for_selector(params["waitForSelector"], state="visible",
                                         timeout=params["pageTimeoutSecs"] * 1000)
        if params["hideSelectors"]:
            await page.add_style_tag(content=hide_css(params["hideSelectors"]))
        if params.get("scrollToBottom"):
            await scroll_to_bottom(page)
        if params["delayMs"]:
            await page.wait_for_timeout(params["delayMs"])
        title = await page.title()
        element = params.get("elementSelector")
        if params["format"] == "pdf":
            data = await page.pdf(print_background=True, format="A4")
        elif element:
            # O primeiro elemento VISÍVEL que casa (scripts e itens ocultos são pulados);
            # se não houver, a página falha sem cobrança.
            loc = page.locator(f"{element} >> visible=true").first
            try:
                await loc.wait_for(state="visible", timeout=params["pageTimeoutSecs"] * 1000)
                await loc.scroll_into_view_if_needed(timeout=5000)
            except Exception as exc:
                count = await page.locator(element).count()
                raise RuntimeError(f"elementSelector {element!r}: {count} elementos na página, "
                                   f"nenhum visível ({type(exc).__name__})") from exc
            kwargs = {"type": params["format"], "timeout": 15000}
            if params["format"] == "jpeg":
                kwargs["quality"] = params["jpegQuality"]
            data = await loc.screenshot(**kwargs)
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
            "viewportWidth": width,
            "format": params["format"],
            "fullPage": params["fullPage"] and not (element and params["format"] != "pdf"),
            "elementSelector": element if params["format"] != "pdf" else None,
            "colorScheme": params.get("colorScheme") or "no-preference",
            "bytes": len(data),
            "takenAt": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "_data": data,
        }
    finally:
        await context.close()

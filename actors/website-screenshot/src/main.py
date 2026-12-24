"""Entrada na Apify: captura cada URL, salva o arquivo no key-value store e cobra por captura bem-sucedida."""
import asyncio
import os

from apify import Actor
from playwright.async_api import async_playwright

from .core import FORMATS, HttpErrorPage, InputError, capture, store_key, validate_input

CHARGED_EVENT = "screenshot"
CONCURRENCY = 2


async def main() -> None:
    async with Actor:
        raw = await Actor.get_input() or {}
        try:
            params = validate_input(raw)
        except InputError as exc:
            await Actor.fail(status_message=str(exc))
            return

        store = await Actor.open_key_value_store()
        urls = params["urls"][: params["maxResults"]]
        sem = asyncio.Semaphore(CONCURRENCY)
        state = {"ok": 0, "failed": 0, "stop": False}

        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True, args=["--disable-gpu"],
                                              executable_path=os.environ.get("CHROME_PATH") or None)

            async def one(url):
                async with sem:
                    if state["stop"]:
                        return
                    try:
                        rec = await capture(browser, url, params)
                    except Exception as exc:
                        state["failed"] += 1
                        Actor.log.warning(f"Falha em {url}: {type(exc).__name__}")
                        first_line = (str(exc).splitlines() or [""])[0]
                        err = "http_error_skipped" if isinstance(exc, HttpErrorPage) else "capture_failed"
                        item = {"url": url, "error": err, "errorMessage": first_line[:300]}
                        if url in params["userData"]:
                            item["userData"] = params["userData"][url]
                        await Actor.push_data(item)
                        return
                    data = rec.pop("_data")
                    if url in params["userData"]:
                        rec["userData"] = params["userData"][url]
                    key = store_key(url, params["format"])
                    await store.set_value(key, data, content_type=FORMATS[params["format"]])
                    rec["screenshotKey"] = key
                    rec["screenshotUrl"] = await store.get_public_url(key)
                    result = await Actor.push_data(rec, charged_event_name=CHARGED_EVENT)
                    state["ok"] += 1
                    limit_hit = getattr(result, "event_charge_limit_reached", False)
                    if limit_hit is True or (isinstance(limit_hit, dict) and limit_hit.get(CHARGED_EVENT)):
                        state["stop"] = True
                        Actor.log.info("Limite de gasto definido pelo usuário atingido; encerrando.")

            await asyncio.gather(*(one(u) for u in urls))
            await browser.close()

        await Actor.set_status_message(f"{state['ok']} capturas, {state['failed']} falhas (falhas não são cobradas).")

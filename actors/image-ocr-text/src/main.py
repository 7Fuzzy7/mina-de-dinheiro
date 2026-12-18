"""Entrada na Apify: lê o input, roda o OCR e cobra por página com texto.

Páginas sem texto reconhecido e arquivos que falham (download, formato,
tamanho, senha) vão para o dataset com o erro e não são cobrados.
"""
import httpx
from apify import Actor

from .core import InputError, fetch_records, is_billable, validate_input

CHARGED_EVENT = "page-ocr"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; BulkOcr/1.0; +https://apify.com)",
    "Accept": "image/*,application/pdf,*/*;q=0.8",
}


async def main() -> None:
    async with Actor:
        raw = await Actor.get_input() or {}
        try:
            params = validate_input(raw)
        except InputError as exc:
            await Actor.fail(status_message=str(exc))
            return

        charged, free = 0, 0
        limits = httpx.Limits(max_connections=params["maxConcurrency"] * 2)
        async with httpx.AsyncClient(timeout=params["requestTimeoutSecs"], headers=HEADERS,
                                     limits=limits, max_redirects=10) as client:
            async for rec in fetch_records(params, client, log=Actor.log.info):
                if not is_billable(rec):
                    free += 1
                    await Actor.push_data(rec)  # sem cobrança
                    continue
                result = await Actor.push_data(rec, charged_event_name=CHARGED_EVENT)
                charged += 1
                limit_hit = getattr(result, "event_charge_limit_reached", False)
                if limit_hit is True or (isinstance(limit_hit, dict) and limit_hit.get(CHARGED_EVENT)):
                    Actor.log.info("Your maximum charge for this run was reached; stopping.")
                    break
                if charged >= params["maxResults"]:
                    Actor.log.info(f"maxResults ({params['maxResults']}) reached; stopping.")
                    break
        await Actor.set_status_message(
            f"{charged} pages with text, {free} without text or failed (not charged).")

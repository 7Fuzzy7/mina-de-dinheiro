"""Entrada na Apify: lê o input, extrai os PDFs e cobra por PDF com texto.

PDFs que falham (download, não-PDF, senha, escaneado sem texto, grande demais)
vão para o dataset com o erro e não são cobrados.
"""
import httpx
from apify import Actor

from .core import InputError, fetch_records, validate_input

CHARGED_EVENT = "pdf-extracted"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; PdfTextExtractor/1.0; +https://apify.com)",
    "Accept": "application/pdf,*/*;q=0.8",
}


async def main() -> None:
    async with Actor:
        raw = await Actor.get_input() or {}
        try:
            params = validate_input(raw)
        except InputError as exc:
            await Actor.fail(status_message=str(exc))
            return

        charged, failed = 0, 0
        limits = httpx.Limits(max_connections=params["maxConcurrency"] * 2)
        async with httpx.AsyncClient(timeout=params["requestTimeoutSecs"], headers=HEADERS,
                                     limits=limits, max_redirects=10) as client:
            async for rec in fetch_records(params, client, log=Actor.log.info):
                if rec.get("error"):
                    failed += 1
                    await Actor.push_data(rec)  # sem cobrança
                    continue
                result = await Actor.push_data(rec, charged_event_name=CHARGED_EVENT)
                charged += 1
                limit_hit = getattr(result, "event_charge_limit_reached", False)
                if limit_hit is True or (isinstance(limit_hit, dict) and limit_hit.get(CHARGED_EVENT)):
                    Actor.log.info("Your maximum charge for this run was reached; stopping.")
                    break
        await Actor.set_status_message(f"{charged} PDFs extracted, {failed} failed (not charged).")

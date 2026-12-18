"""Entrada na Apify: lê o input, audita as páginas e cobra por página auditada.

Páginas que falham (DNS, timeout, HTTP 4xx/5xx, não-HTML) vão para o dataset
com o erro e não são cobradas.
"""
import httpx
from apify import Actor

from .core import USER_AGENT_TOKEN, InputError, fetch_records, validate_input

CHARGED_EVENT = "page-audited"
HEADERS = {
    "User-Agent": f"Mozilla/5.0 (compatible; {USER_AGENT_TOKEN}/1.0; +https://apify.com)",
    "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.8",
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
        await Actor.set_status_message(f"{charged} pages audited, {failed} failed (not charged).")

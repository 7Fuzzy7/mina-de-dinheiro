"""Entrada na Apify: lê o input, envia as requisições e cobra por requisição respondida.

Requisições sem resposta HTTP (erro de rede, timeout, endereço bloqueado, linha
inválida) vão para o dataset com o erro e não são cobradas.
"""
import httpx
from apify import Actor

from .core import InputError, fetch_records, validate_input

CHARGED_EVENT = "request-answered"


async def main() -> None:
    async with Actor:
        raw = await Actor.get_input() or {}
        try:
            params = validate_input(raw)
        except InputError as exc:
            await Actor.fail(status_message=str(exc))
            return

        charged, failed, non2xx = 0, 0, 0
        limits = httpx.Limits(max_connections=params["maxConcurrency"] * 2)
        async with httpx.AsyncClient(timeout=params["requestTimeoutSecs"], limits=limits,
                                     trust_env=False) as client:
            records = fetch_records(params, client, log=Actor.log.info)
            try:
                async for rec in records:
                    if rec.get("error"):
                        failed += 1
                        await Actor.push_data(rec)  # sem cobrança
                        continue
                    result = await Actor.push_data(rec, charged_event_name=CHARGED_EVENT)
                    charged += 1
                    if not rec.get("ok"):
                        non2xx += 1
                    limit_hit = getattr(result, "event_charge_limit_reached", False)
                    if limit_hit is True or (isinstance(limit_hit, dict) and limit_hit.get(CHARGED_EVENT)):
                        Actor.log.info("Your maximum charge for this run was reached; stopping.")
                        break
            finally:
                await records.aclose()  # cancela as requisições que ainda não foram enviadas
        await Actor.set_status_message(
            f"{charged} requests answered ({non2xx} with a non-2xx status), "
            f"{failed} not sent or not answered (not charged).")

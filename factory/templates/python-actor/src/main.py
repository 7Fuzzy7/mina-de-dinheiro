"""Ponto de entrada na Apify: lê o input, chama o núcleo e cobra por resultado.

A lógica de negócio fica em core.py (sem dependência da Apify, testável offline).
"""
import httpx
from apify import Actor

from .core import fetch_records, validate_input

CHARGED_EVENT = "result"


async def main() -> None:
    async with Actor:
        raw = await Actor.get_input() or {}
        params = validate_input(raw)
        sent = 0
        async with httpx.AsyncClient(timeout=30, headers={"User-Agent": "{{NAME}}/0.1"}) as client:
            async for record in fetch_records(params, client):
                result = await Actor.push_data(record, charged_event_name=CHARGED_EVENT)
                sent += 1
                limit_hit = getattr(result, "event_charge_limit_reached", False)
                if limit_hit is True or (isinstance(limit_hit, dict) and limit_hit.get(CHARGED_EVENT)):
                    Actor.log.info("Limite de gasto definido pelo usuário atingido; encerrando.")
                    break
                if sent >= params["maxResults"]:
                    break
        Actor.log.info(f"{sent} resultados entregues.")

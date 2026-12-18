"""Entrada na Apify: lê o input, extrai URLs e cobra por URL entregue.

Erros de descoberta (site sem sitemap) são gravados no dataset sem cobrança.
No modo onlyNew, as URLs já vistas ficam no key-value store nomeado
"sitemap-seen-<hash do input>", para a próxima execução trazer só as novas.
"""
import hashlib
import json

import httpx
from apify import Actor

from .core import InputError, fetch_records, validate_input

CHARGED_EVENT = "url"
USER_AGENT = "SitemapURLExtractor/1.0 (+https://apify.com)"


async def main() -> None:
    async with Actor:
        raw = await Actor.get_input() or {}
        try:
            params = validate_input(raw)
        except InputError as exc:
            await Actor.fail(status_message=str(exc))
            return

        store, key, seen = None, None, set()
        if params["onlyNew"]:
            digest = hashlib.sha1(json.dumps(sorted(params["startUrls"])).encode()).hexdigest()[:16]
            store = await Actor.open_key_value_store(name=f"sitemap-seen-{digest}")
            key = "SEEN"
            seen = set(await store.get_value(key) or [])

        sent, new_urls = 0, []
        limits = httpx.Limits(max_connections=4)
        async with httpx.AsyncClient(timeout=30, headers={"User-Agent": USER_AGENT}, limits=limits) as client:
            async for rec in fetch_records(params, client, seen=seen, log=Actor.log.info):
                if rec.get("error"):
                    await Actor.push_data(rec)  # sem cobrança
                    continue
                result = await Actor.push_data(rec, charged_event_name=CHARGED_EVENT)
                sent += 1
                new_urls.append(rec["url"])
                limit_hit = getattr(result, "event_charge_limit_reached", False)
                if limit_hit is True or (isinstance(limit_hit, dict) and limit_hit.get(CHARGED_EVENT)):
                    Actor.log.info("Limite de gasto definido pelo usuário atingido; encerrando.")
                    break
                if sent >= params["maxResults"]:
                    Actor.log.info(f"maxResults ({params['maxResults']}) atingido.")
                    break

        if store is not None:
            await store.set_value(key, sorted(seen | set(new_urls)))
        await Actor.set_status_message(f"{sent} URLs extraídas.")

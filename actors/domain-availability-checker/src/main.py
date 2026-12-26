"""Entrada na Apify: lê o input, consulta RDAP/DNS e cobra por domínio respondido.

Linhas 'unknown' (registro sem resposta) e 'invalid' vão para o dataset sem cobrança.
"""
import dns.asyncresolver
import dns.exception
import dns.resolver
import httpx
from apify import Actor

from .core import CHARGED, InputError, check_domains, invalid_records, validate_input

CHARGED_EVENT = "domain-checked"
HEADERS = {"User-Agent": "BulkDomainAvailabilityChecker/1.0 (+https://apify.com)"}


def make_resolver(timeout: float):
    resolver = dns.asyncresolver.Resolver()
    resolver.lifetime = timeout
    resolver.timeout = min(5.0, timeout)

    async def resolve_ns(domain: str):
        try:
            answer = await resolver.resolve(domain, "NS")
        except dns.resolver.NXDOMAIN:
            return "NXDOMAIN"
        except dns.resolver.NoAnswer:
            return "NOANSWER"
        return [r.target.to_text() for r in answer]

    return resolve_ns


async def main() -> None:
    async with Actor:
        raw = await Actor.get_input() or {}
        try:
            params = validate_input(raw)
        except InputError as exc:
            await Actor.fail(status_message=str(exc))
            return

        for rec in invalid_records(params):
            await Actor.push_data(rec)  # sem cobrança

        counts = {"available": 0, "registered": 0, "likely_available": 0, "unknown": 0}
        charged = 0
        async with httpx.AsyncClient(timeout=params["requestTimeoutSecs"], headers=HEADERS,
                                     follow_redirects=True, max_redirects=5) as client:
            async for rec in check_domains(params, client, resolve_ns=make_resolver(params["requestTimeoutSecs"]),
                                           log=Actor.log.info):
                a = rec["availability"]
                counts[a] = counts.get(a, 0) + 1
                if params["onlyAvailable"] and a not in ("available", "likely_available"):
                    continue
                if a not in CHARGED:
                    await Actor.push_data(rec)  # sem cobrança
                    continue
                result = await Actor.push_data(rec, charged_event_name=CHARGED_EVENT)
                charged += 1
                limit_hit = getattr(result, "event_charge_limit_reached", False)
                if limit_hit is True or (isinstance(limit_hit, dict) and limit_hit.get(CHARGED_EVENT)):
                    Actor.log.info("Your maximum charge for this run was reached; stopping.")
                    break
        await Actor.set_status_message(
            f"{counts['available'] + counts['likely_available']} available, {counts['registered']} registered, "
            f"{counts['unknown']} unknown (free), {len(params['invalid'])} invalid (free).")

"""Entrada na Apify: lê o input, analisa os sites e cobra por site analisado.

Sites que falham (DNS, timeout, HTTP 4xx/5xx, não-HTML) vão para o dataset
com o erro e não são cobrados.
"""
import dns.asyncresolver
import dns.resolver
import httpx
from apify import Actor

from .core import InputError, fetch_records, validate_input

CHARGED_EVENT = "site-analyzed"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; TechStackDetector/1.0; +https://apify.com)",
    "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.8",
}


def make_resolver():
    """MX ordenado por preferência e TXT; domínio sem registro devolve lista vazia."""
    resolver = dns.asyncresolver.Resolver()
    resolver.lifetime = 6.0
    resolver.timeout = 3.0

    async def resolve(name: str, rtype: str) -> list:
        try:
            answer = await resolver.resolve(name, rtype)
        except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
            return []
        if rtype == "MX":
            return [r.exchange.to_text() for r in sorted(answer, key=lambda r: r.preference)]
        return [b"".join(r.strings).decode("utf-8", "replace") for r in answer]

    return resolve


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
            resolve = make_resolver() if params["checkEmailDns"] else None
            async for rec in fetch_records(params, client, log=Actor.log.info, resolve=resolve):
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
        await Actor.set_status_message(f"{charged} sites analyzed, {failed} failed (not charged).")

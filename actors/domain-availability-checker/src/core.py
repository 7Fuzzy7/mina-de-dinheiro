"""Núcleo do Bulk Domain Availability Checker (sem dependência da Apify, testável offline).

Para cada domínio pergunta ao servidor RDAP oficial do registro (lista de
servidores publicada pela IANA, RFC 9224): 200 = registrado, 404 = disponível.
Terminações sem RDAP caem no DNS (sem registro NS = provavelmente disponível).
Nunca devolve dados de titular, administrativo ou técnico: só o registrador
(uma empresa), datas, status e nameservers.
"""
import asyncio
import datetime as dt
import email.utils
import re
from typing import Any, AsyncIterator, Awaitable, Callable, Optional
from urllib.parse import urlparse

BOOTSTRAP_URL = "https://data.iana.org/rdap/dns.json"
DEFAULT_TLDS = ["com", "net", "org", "io", "ai", "co", "app", "dev"]
CHARGED = {"available", "registered", "likely_available"}
RETRY_STATUSES = {429, 500, 502, 503, 504}
MAX_RETRIES = 3
MAX_RETRY_WAIT = 30.0
PER_HOST_LIMIT = 4
_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")
# Segundo nível usado como terminação em muitos ccTLDs (acme.co.uk, acme.com.br).
SECOND_LEVEL = {"co", "com", "net", "org", "gov", "edu", "ac", "or", "ne", "go", "gob", "nom", "ltd", "plc"}


class InputError(ValueError):
    pass


# ---------------------------------------------------------------- entrada

def to_ascii(name: str) -> str:
    """Converte nomes com acento (IDN) para punycode; levanta InputError se inválido."""
    try:
        return ".".join(lbl.encode("idna").decode("ascii") if not lbl.isascii() else lbl
                        for lbl in name.split("."))
    except UnicodeError as exc:
        raise InputError(f"Invalid domain: {name}") from exc


def normalize_domain(value: str) -> str:
    """Aceita domínio, URL ou e-mail-like 'site.com/caminho'; devolve 'site.com' em minúsculas.

    Devolve '' para linhas vazias e levanta InputError para domínios inválidos.
    """
    value = (value or "").strip().lower()
    if not value:
        return ""
    if "://" in value:
        value = urlparse(value).hostname or ""
    else:
        value = value.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
        value = value.rsplit("@", 1)[-1].split(":", 1)[0]
    value = value.strip(".")
    if value.startswith("www."):
        value = value[4:]
    if not value:
        raise InputError("Invalid domain: empty")
    ascii_name = to_ascii(value)
    labels = ascii_name.split(".")
    if len(labels) < 2 or len(ascii_name) > 253 or not all(_LABEL.match(lbl) for lbl in labels):
        raise InputError(f"Invalid domain: {value}")
    if labels[-1].isdigit():
        raise InputError(f"Invalid domain: {value}")
    return registrable(ascii_name)


def registrable(domain: str) -> str:
    """Reduz subdomínios ao domínio registrável (shop.acme.com -> acme.com; a.acme.co.uk -> acme.co.uk)."""
    labels = domain.split(".")
    keep = 3 if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in SECOND_LEVEL else 2
    return ".".join(labels[-keep:])


def _items(raw_list) -> list:
    out = []
    for item in raw_list or []:
        if isinstance(item, dict):
            item = item.get("url") or item.get("domain") or ""
        for part in re.split(r"[\s,;]+", str(item)):
            if part:
                out.append(part)
    return out


def validate_input(raw: dict) -> dict:
    """Valida o input. Linhas inválidas não derrubam a execução: viram linhas 'invalid' grátis."""
    rows, seen, invalid = [], set(), []

    def add(original, domain):
        if domain not in seen:
            seen.add(domain)
            rows.append({"input": original, "domain": domain})

    for original in _items(raw.get("domains")):
        try:
            d = normalize_domain(original)
        except InputError as exc:
            invalid.append({"input": original, "error": str(exc)})
            continue
        if d:
            add(original, d)

    names = _items(raw.get("names"))
    tlds = [t.strip().lstrip(".").lower() for t in _items(raw.get("tlds"))] or list(DEFAULT_TLDS)
    for name in names:
        label = name.strip().lower().strip(".")
        if "." in label:
            invalid.append({"input": name, "error": f"Names must not contain dots: {name}. Put full domains in 'domains'."})
            continue
        for tld in tlds:
            original = f"{label}.{tld}"
            try:
                add(original, normalize_domain(original))
            except InputError as exc:
                invalid.append({"input": original, "error": str(exc)})

    if not rows and not invalid:
        raise InputError("Add at least one domain to 'domains', or a name to 'names' (checked across 'tlds').")

    max_results = int(raw.get("maxResults", 1000))
    if not 1 <= max_results <= 100_000:
        raise InputError("maxResults must be between 1 and 100,000.")
    concurrency = int(raw.get("maxConcurrency", 5))
    if not 1 <= concurrency <= 20:
        raise InputError("maxConcurrency must be between 1 and 20.")
    timeout = int(raw.get("requestTimeoutSecs", 15))
    if not 5 <= timeout <= 60:
        raise InputError("requestTimeoutSecs must be between 5 and 60.")
    only = raw.get("onlyAvailable", False)
    return {
        "rows": rows[:max_results],
        "invalid": invalid,
        "maxResults": max_results,
        "maxConcurrency": concurrency,
        "requestTimeoutSecs": timeout,
        "dnsFallback": bool(raw.get("dnsFallback", True)),
        "onlyAvailable": bool(only),
    }


# ---------------------------------------------------------------- bootstrap IANA

def parse_bootstrap(data: dict) -> dict:
    """Mapeia terminação -> URL base RDAP (prefere https)."""
    table = {}
    for entry in (data or {}).get("services") or []:
        if not isinstance(entry, list) or len(entry) < 2:
            continue
        tlds, urls = entry[0], entry[1]
        urls = sorted(urls, key=lambda u: not str(u).startswith("https://"))
        if not urls:
            continue
        base = str(urls[0])
        if not base.endswith("/"):
            base += "/"
        for tld in tlds:
            table[str(tld).lower()] = base
    return table


def rdap_base_for(domain: str, table: dict) -> Optional[str]:
    labels = domain.split(".")
    for i in range(1, len(labels)):  # sufixo mais longo primeiro
        suffix = ".".join(labels[i:])
        if suffix in table:
            return table[suffix]
    return None


# ---------------------------------------------------------------- RDAP

def _vcard_fn(entity: dict) -> Optional[str]:
    vcard = entity.get("vcardArray")
    if isinstance(vcard, list) and len(vcard) > 1 and isinstance(vcard[1], list):
        for prop in vcard[1]:
            if isinstance(prop, list) and len(prop) >= 4 and prop[0] == "fn" and prop[3]:
                return str(prop[3]).strip() or None
    return None


def _registrar(entities) -> tuple:
    """Só a entidade com papel 'registrar' (empresa). Titulares e contatos são ignorados."""
    for ent in entities or []:
        if not isinstance(ent, dict):
            continue
        if "registrar" in [str(r).lower() for r in ent.get("roles") or []]:
            iana = None
            for pid in ent.get("publicIds") or []:
                if "iana" in str(pid.get("type", "")).lower():
                    iana = str(pid.get("identifier") or "") or None
            return _vcard_fn(ent) or ent.get("handle"), iana
    return None, None


def _date(value) -> Optional[str]:
    if not value:
        return None
    try:
        d = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return str(value)
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_rdap_domain(data: dict, now: Optional[dt.datetime] = None) -> dict:
    now = now or dt.datetime.now(dt.timezone.utc)
    events = {}
    for ev in data.get("events") or []:
        action = str(ev.get("eventAction", "")).lower()
        if action and action not in events:
            events[action] = _date(ev.get("eventDate"))
    registrar, iana = _registrar(data.get("entities"))
    expires = events.get("expiration")
    days = None
    if expires:
        try:
            days = (dt.datetime.fromisoformat(expires.replace("Z", "+00:00")) - now).days
        except ValueError:
            days = None
    ns = []
    for n in data.get("nameservers") or []:
        name = (n.get("ldhName") or n.get("unicodeName") or "") if isinstance(n, dict) else ""
        if name:
            ns.append(name.lower().rstrip("."))
    status = [str(s) for s in data.get("status") or []]
    secure = (data.get("secureDNS") or {}).get("delegationSigned")
    return {
        "registrar": registrar,
        "registrarIanaId": iana,
        "createdAt": events.get("registration"),
        "updatedAt": events.get("last changed"),
        "expiresAt": expires,
        "daysToExpiry": days,
        "status": status,
        "nameservers": ns,
        "dnssec": secure if isinstance(secure, bool) else None,
    }


def _retry_after(headers, attempt: int) -> float:
    value = (headers or {}).get("retry-after") if headers is not None else None
    if value:
        try:
            return min(MAX_RETRY_WAIT, max(0.0, float(value)))
        except ValueError:
            try:
                when = email.utils.parsedate_to_datetime(value)
                return min(MAX_RETRY_WAIT, max(0.0, (when - dt.datetime.now(when.tzinfo)).total_seconds()))
            except (TypeError, ValueError):
                pass
    return min(MAX_RETRY_WAIT, 1.5 * (2 ** attempt))


async def rdap_lookup(domain: str, base: str, client, sleep=asyncio.sleep) -> dict:
    """Pergunta ao RDAP do registro. Devolve availability e detalhes, ou 'unknown' com o erro."""
    url = f"{base}domain/{domain}"
    last_error = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            resp = await client.get(url, headers={"Accept": "application/rdap+json, application/json"})
        except Exception as exc:  # rede, timeout, TLS
            last_error = f"{type(exc).__name__}: {exc}".strip(": ")
            if attempt < MAX_RETRIES:
                await sleep(_retry_after(None, attempt))
                continue
            break
        code = resp.status_code
        if code == 404:
            return {"availability": "available", "source": "rdap", "rdapUrl": url}
        if code == 200:
            try:
                data = resp.json()
            except Exception:
                return {"availability": "unknown", "source": "rdap", "rdapUrl": url,
                        "error": "RDAP answer was not valid JSON"}
            if str(data.get("objectClassName", "domain")).lower() != "domain":
                return {"availability": "unknown", "source": "rdap", "rdapUrl": url,
                        "error": "RDAP answer was not a domain object"}
            return {"availability": "registered", "source": "rdap", "rdapUrl": url, **parse_rdap_domain(data)}
        if code in RETRY_STATUSES and attempt < MAX_RETRIES:
            last_error = f"HTTP {code}"
            await sleep(_retry_after(resp.headers, attempt))
            continue
        last_error = f"HTTP {code}"
        break
    return {"availability": "unknown", "source": "rdap", "rdapUrl": url, "error": last_error or "no answer"}


# ---------------------------------------------------------------- DNS (reserva)

async def dns_lookup(domain: str, resolve_ns: Callable[[str], Awaitable[Any]]) -> dict:
    """resolve_ns devolve lista de nameservers, 'NXDOMAIN', 'NOANSWER' ou levanta exceção."""
    try:
        answer = await resolve_ns(domain)
    except Exception as exc:
        return {"availability": "unknown", "source": "dns", "error": f"DNS error: {type(exc).__name__}"}
    if answer == "NXDOMAIN":
        return {"availability": "likely_available", "source": "dns",
                "note": "No DNS records and no RDAP server for this ending; confirm with a registrar before buying."}
    if answer == "NOANSWER":
        return {"availability": "registered", "source": "dns", "nameservers": [],
                "note": "Name exists in DNS but has no NS records."}
    return {"availability": "registered", "source": "dns",
            "nameservers": sorted({str(n).lower().rstrip(".") for n in answer})}


# ---------------------------------------------------------------- execução

def base_record(row: dict) -> dict:
    domain = row["domain"]
    return {
        "domain": domain,
        "input": row.get("input", domain),
        "tld": domain.rsplit(".", 1)[-1],
        "availability": None,
        "available": None,
        "source": None,
        "registrar": None,
        "registrarIanaId": None,
        "createdAt": None,
        "updatedAt": None,
        "expiresAt": None,
        "daysToExpiry": None,
        "status": [],
        "nameservers": [],
        "dnssec": None,
        "rdapUrl": None,
        "note": None,
        "error": None,
    }


def finish(rec: dict, result: dict) -> dict:
    rec.update(result)
    a = rec["availability"]
    rec["available"] = True if a in ("available", "likely_available") else False if a == "registered" else None
    rec["checkedAt"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return rec


def invalid_records(params: dict) -> list:
    out = []
    for item in params.get("invalid") or []:
        rec = base_record({"domain": item["input"], "input": item["input"]})
        rec["tld"] = None
        rec.update({"availability": "invalid", "error": item["error"]})
        out.append(finish(rec, {}))
    return out


async def check_domains(params: dict, client, resolve_ns=None, table: Optional[dict] = None,
                        sleep=asyncio.sleep, log: Callable[[str], None] = lambda m: None) -> AsyncIterator[dict]:
    """Gera um registro por domínio, na ordem do input."""
    if table is None:
        try:
            resp = await client.get(BOOTSTRAP_URL)
            resp.raise_for_status()
            table = parse_bootstrap(resp.json())
            log(f"IANA RDAP bootstrap loaded: {len(table)} endings with RDAP.")
        except Exception as exc:
            log(f"Could not load the IANA RDAP list ({type(exc).__name__}); using DNS only.")
            table = {}

    sem = asyncio.Semaphore(params["maxConcurrency"])
    host_sems: dict = {}

    async def one(row):
        rec = base_record(row)
        base = rdap_base_for(row["domain"], table)
        async with sem:
            if base:
                host = urlparse(base).netloc
                hs = host_sems.setdefault(host, asyncio.Semaphore(min(PER_HOST_LIMIT, params["maxConcurrency"])))
                async with hs:
                    result = await rdap_lookup(row["domain"], base, client, sleep=sleep)
            elif params["dnsFallback"] and resolve_ns is not None:
                result = await dns_lookup(row["domain"], resolve_ns)
            else:
                result = {"availability": "unknown", "error": "No RDAP server for this ending and DNS fallback is off."}
        return finish(rec, result)

    rows = params["rows"]
    tasks = [asyncio.ensure_future(one(r)) for r in rows]
    try:
        for t in tasks:  # mantém a ordem do input
            yield await t
    finally:
        for t in tasks:
            if not t.done():
                t.cancel()

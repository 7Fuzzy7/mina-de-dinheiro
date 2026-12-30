"""Núcleo do Bulk HTTP Request (sem dependência da Apify, testável offline).

Envia as requisições que o usuário descreveu (GET, POST, PUT, PATCH, DELETE,
HEAD, OPTIONS) para as APIs e URLs que ele informou, em paralelo, e devolve
status, cabeçalhos e corpo (JSON já interpretado quando a resposta é JSON).

Regras:
- Cobra só quando a requisição recebeu uma resposta HTTP (qualquer status).
  Erro de rede, timeout, endereço bloqueado ou linha inválida não são cobrados.
- Bloqueia endereços internos (loopback, rede privada, link-local, metadados de
  nuvem) em toda URL, inclusive nos redirecionamentos.
- Nunca devolve os cabeçalhos enviados (podem conter tokens), só os nomes.
- Callback opcional: cada linha do dataset também é enviada por POST (JSON) a uma
  URL do próprio usuário (padrão de Clay e n8n). O envio é grátis, não segue
  redirecionamentos e respeita o mesmo bloqueio de endereços internos.
"""
import asyncio
import base64
import datetime as dt
import ipaddress
import json
import socket
import time
from typing import Any, AsyncIterator, Awaitable, Callable, Optional
from urllib.parse import urljoin, urlparse

METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")
BODY_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
RETRY_STATUSES = {429, 502, 503, 504}
REDIRECT_STATUSES = {301, 302, 303, 307, 308}
MAX_REDIRECTS = 10
MAX_RETRY_AFTER_SECS = 30
DEFAULT_USER_AGENT = "BulkHttpRequest/1.0 (+https://apify.com)"
TEXT_HINTS = ("text/", "json", "xml", "javascript", "x-www-form-urlencoded", "csv", "yaml", "graphql")
SENSITIVE_HEADERS = {"authorization", "proxy-authorization", "cookie", "x-api-key", "api-key",
                     "x-auth-token", "x-access-token"}

Resolver = Callable[[str], Awaitable[list]]


class InputError(ValueError):
    pass


class BlockedAddress(Exception):
    pass


# ---------------------------------------------------------------- entrada

def _check_url(value: Any, where: str) -> str:
    url = str(value or "").strip()
    if not url:
        raise InputError(f"{where}: url is empty.")
    if "://" not in url:
        url = "https://" + url
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname or " " in p.netloc:
        raise InputError(f"{where}: invalid URL '{value}'. Use http:// or https://.")
    return url


def _check_headers(value: Any, where: str) -> dict:
    if value in (None, ""):
        return {}
    if not isinstance(value, dict):
        raise InputError(f"{where}: headers must be an object like {{\"Accept\": \"application/json\"}}.")
    out = {}
    for k, v in value.items():
        k = str(k).strip()
        v = "" if v is None else str(v)
        if not k or any(c in k for c in " \r\n:") or "\r" in v or "\n" in v:
            raise InputError(f"{where}: invalid header '{k}'.")
        out[k] = v
    return out


def _check_params(value: Any, where: str) -> dict:
    if value in (None, ""):
        return {}
    if not isinstance(value, dict):
        raise InputError(f"{where}: params must be an object like {{\"page\": 2}}.")
    out = {}
    for k, v in value.items():
        if isinstance(v, (list, tuple)):
            out[str(k)] = [str(x) for x in v]
        elif isinstance(v, bool):
            out[str(k)] = "true" if v else "false"
        elif v is not None:
            out[str(k)] = str(v)
    return out


def _bounded_int(raw: dict, key: str, default: int, lo: int, hi: int) -> int:
    try:
        value = int(raw.get(key, default) if raw.get(key) is not None else default)
    except (TypeError, ValueError):
        raise InputError(f"{key} must be a whole number.")
    if not lo <= value <= hi:
        raise InputError(f"{key} must be between {lo} and {hi:,}.")
    return value


def build_request(item: Any, index: int, defaults: dict) -> dict:
    """Normaliza uma linha de entrada. Linha inválida vira {'invalid': motivo}."""
    where = f"Request #{index + 1}"
    try:
        if isinstance(item, str):
            item = {"url": item}
        if not isinstance(item, dict):
            raise InputError(f"{where}: each request must be an object with at least a url.")
        url = _check_url(item.get("url"), where)
        method = str(item.get("method") or defaults["method"]).upper().strip()
        if method not in METHODS:
            raise InputError(f"{where}: method must be one of {', '.join(METHODS)}.")
        headers = {**defaults["headers"], **_check_headers(item.get("headers"), where)}
        lower = {k.lower() for k in headers}
        if defaults["authorization"] and "authorization" not in lower:
            headers["Authorization"] = defaults["authorization"]
        if "user-agent" not in {k.lower() for k in headers}:
            headers["User-Agent"] = DEFAULT_USER_AGENT
        params = {**defaults["params"], **_check_params(item.get("params"), where)}

        bodies = [k for k in ("json", "body", "form") if item.get(k) not in (None, "")]
        if len(bodies) > 1:
            raise InputError(f"{where}: use only one of json, body or form.")
        json_body = item.get("json") if bodies == ["json"] else None
        text_body = item.get("body") if bodies == ["body"] else None
        form_body = item.get("form") if bodies == ["form"] else None
        if not bodies and defaults["json"] is not None and method in BODY_METHODS:
            json_body = defaults["json"]
        if text_body is not None and not isinstance(text_body, str):
            json_body, text_body = text_body, None  # objeto em "body" é tratado como JSON
        if form_body is not None:
            if not isinstance(form_body, dict):
                raise InputError(f"{where}: form must be an object of field names and values.")
            form_body = {str(k): "" if v is None else str(v) for k, v in form_body.items()}
        if (json_body is not None or text_body is not None or form_body) and method not in BODY_METHODS:
            raise InputError(f"{where}: {method} requests cannot have a body; use POST, PUT, PATCH or DELETE.")
        label = item.get("label")
        if label is None:
            label = item.get("lookupKey")  # mesmo nome usado por outros Actors de HTTP
        return {
            "index": index,
            "label": None if label is None else str(label)[:200],
            "method": method,
            "url": url,
            "headers": headers,
            "params": params,
            "json": json_body,
            "body": text_body,
            "form": form_body,
        }
    except InputError as exc:
        url = item.get("url") if isinstance(item, dict) else item
        label = (item.get("label") if item.get("label") is not None else item.get("lookupKey")) \
            if isinstance(item, dict) else None
        return {"index": index, "label": None if label is None else str(label)[:200],
                "url": None if url is None else str(url)[:500], "invalid": str(exc)}


def validate_input(raw: dict) -> dict:
    method = str(raw.get("method") or "GET").upper().strip()
    if method not in METHODS:
        raise InputError(f"method must be one of {', '.join(METHODS)}.")
    auth = str(raw.get("authorization") or "").strip()
    if "\r" in auth or "\n" in auth:
        raise InputError("authorization must be a single line.")
    default_json = raw.get("jsonBody")
    if isinstance(default_json, str):
        text = default_json.strip()
        if text:
            try:
                default_json = json.loads(text)
            except json.JSONDecodeError as exc:
                raise InputError(f"jsonBody is not valid JSON: {exc.msg}.")
        else:
            default_json = None
    if default_json == {}:
        default_json = None
    defaults = {
        "method": method,
        "headers": _check_headers(raw.get("headers"), "headers"),
        "params": _check_params(raw.get("queryParams"), "queryParams"),
        "json": default_json,
        "authorization": auth,
    }
    items = list(raw.get("requests") or [])
    for u in raw.get("urls") or []:
        items.append(u.get("url") if isinstance(u, dict) else u)
    items = [i for i in items if i not in (None, "")]
    if not items:
        raise InputError("Add at least one request to 'requests' or one URL to 'urls'.")
    max_results = _bounded_int(raw, "maxResults", 1000, 1, 100_000)
    callback = str(raw.get("callbackUrl") or "").strip()
    if callback:
        callback = _check_url(callback, "callbackUrl")
    callback_auth = str(raw.get("callbackAuthorization") or "").strip()
    if "\r" in callback_auth or "\n" in callback_auth:
        raise InputError("callbackAuthorization must be a single line.")
    if callback_auth and not callback:
        raise InputError("callbackAuthorization needs a callbackUrl.")
    return {
        "requests": [build_request(it, n, defaults) for n, it in enumerate(items)],
        "maxResults": max_results,
        "maxConcurrency": _bounded_int(raw, "maxConcurrency", 5, 1, 50),
        "requestTimeoutSecs": _bounded_int(raw, "requestTimeoutSecs", 30, 1, 300),
        "maxRetries": _bounded_int(raw, "maxRetries", 1, 0, 5),
        "delayBetweenRequestsMs": _bounded_int(raw, "delayBetweenRequestsMs", 0, 0, 60_000),
        "maxResponseKb": _bounded_int(raw, "maxResponseKb", 1024, 1, 8192),
        "followRedirects": bool(raw.get("followRedirects", True)),
        "parseJson": bool(raw.get("parseJson", True)),
        "includeResponseHeaders": bool(raw.get("includeResponseHeaders", True)),
        "callbackUrl": callback or None,
        "callbackAuthorization": callback_auth or None,
    }


# ---------------------------------------------------------------- rede

def is_public_ip(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return addr.is_global and not addr.is_multicast


async def system_resolver(host: str) -> list:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return sorted({i[4][0] for i in infos})


async def ensure_public(url: str, resolver: Resolver) -> None:
    host = urlparse(url).hostname or ""
    try:
        ips = [str(ipaddress.ip_address(host))]
    except ValueError:
        if host.lower() in ("localhost",) or host.lower().endswith((".localhost", ".internal", ".local")):
            raise BlockedAddress(f"{host} is an internal address")
        try:
            ips = await resolver(host)
        except socket.gaierror as exc:
            raise ConnectionError(f"DNS lookup failed for {host} ({exc.strerror or exc})")
    if not ips:
        raise ConnectionError(f"DNS lookup returned no address for {host}")
    bad = [ip for ip in ips if not is_public_ip(ip)]
    if bad:
        raise BlockedAddress(f"{host} resolves to a private or reserved address ({bad[0]})")


def _is_text(ctype: str) -> bool:
    c = (ctype or "").lower()
    return not c or any(h in c for h in TEXT_HINTS)


def _charset(ctype: str) -> str:
    for part in (ctype or "").split(";"):
        part = part.strip()
        if part.lower().startswith("charset="):
            return part.split("=", 1)[1].strip("\"' ") or "utf-8"
    return "utf-8"


def _short(text: Any, n: int = 200) -> str:
    s = " ".join(str(text).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _retry_after(headers: Any) -> Optional[float]:
    value = headers.get("retry-after") if headers is not None else None
    if not value:
        return None
    try:
        return max(0.0, min(float(value), MAX_RETRY_AFTER_SECS))
    except ValueError:
        return None


async def _send_once(req: dict, client: Any, params: dict, resolver: Resolver) -> dict:
    """Uma tentativa (com redirecionamentos). Devolve a resposta ou levanta erro de rede."""
    method, url = req["method"], req["url"]
    query = req["params"] or None
    kwargs: dict = {"headers": req["headers"]}
    if req["json"] is not None:
        kwargs["json"] = req["json"]
    elif req["body"] is not None:
        kwargs["content"] = req["body"].encode("utf-8")
    elif req["form"]:
        kwargs["data"] = req["form"]
    cap = params["maxResponseKb"] * 1024
    redirects = []
    started = time.monotonic()
    for _ in range(MAX_REDIRECTS + 1):
        await ensure_public(url, resolver)
        async with client.stream(method, url, params=query, follow_redirects=False, **kwargs) as resp:
            status = resp.status_code
            location = resp.headers.get("location")
            if params["followRedirects"] and status in REDIRECT_STATUSES and location:
                redirects.append({"statusCode": status, "url": str(resp.url)})
                url = urljoin(str(resp.url), location)
                query = None  # a query já está na URL de destino
                if status == 303 or (status in (301, 302) and method == "POST"):
                    method = "GET"
                    kwargs.pop("json", None), kwargs.pop("content", None), kwargs.pop("data", None)
                if urlparse(url).netloc != urlparse(str(resp.url)).netloc:
                    kwargs["headers"] = {k: v for k, v in kwargs["headers"].items()
                                         if k.lower() not in SENSITIVE_HEADERS}
                continue
            chunks, size, truncated = [], 0, False
            if method != "HEAD":
                async for chunk in resp.aiter_bytes():
                    room = cap - size
                    if len(chunk) > room:
                        chunks.append(chunk[:room])
                        size += room
                        truncated = True
                        break
                    chunks.append(chunk)
                    size += len(chunk)
            return {
                "status": status,
                "finalUrl": str(resp.url),
                "headers": dict(resp.headers.items()),
                "content": b"".join(chunks),
                "truncated": truncated,
                "redirects": redirects,
                "elapsedMs": int((time.monotonic() - started) * 1000),
            }
    raise ConnectionError(f"More than {MAX_REDIRECTS} redirects")


def build_record(req: dict, resp: dict, params: dict, attempts: int) -> dict:
    ctype = resp["headers"].get("content-type", "")
    content: bytes = resp["content"]
    rec = {
        "index": req["index"],
        "label": req["label"],
        "method": req["method"],
        "url": req["url"],
        "finalUrl": resp["finalUrl"],
        "statusCode": resp["status"],
        "ok": 200 <= resp["status"] < 300,
        "contentType": ctype or None,
        "elapsedMs": resp["elapsedMs"],
        "attempts": attempts,
        "redirects": resp["redirects"],
        "bodyBytes": len(content),
        "bodyTruncated": resp["truncated"],
        "json": None,
        "body": None,
        "bodyBase64": None,
        "responseHeaders": resp["headers"] if params["includeResponseHeaders"] else None,
        "sentHeaderNames": sorted(req["headers"]),
        "error": None,
        "requestedAt": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }
    if not content:
        return rec
    if _is_text(ctype):
        text = content.decode(_charset(ctype), errors="replace")
        if params["parseJson"] and not resp["truncated"] and ("json" in ctype.lower() or not ctype):
            try:
                rec["json"] = json.loads(text)
                return rec
            except (json.JSONDecodeError, ValueError):
                pass
        rec["body"] = text
    else:
        rec["bodyBase64"] = base64.b64encode(content).decode("ascii")
    return rec


def error_record(req: dict, message: str, attempts: int = 0) -> dict:
    return {
        "index": req["index"],
        "label": req.get("label"),
        "method": req.get("method"),
        "url": req.get("url"),
        "statusCode": None,
        "ok": False,
        "attempts": attempts,
        "error": message,
        "requestedAt": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }


async def send_request(req: dict, client: Any, params: dict, resolver: Resolver = system_resolver,
                       sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> dict:
    """Envia uma requisição com retentativas. Registro com 'error' não é cobrado."""
    if req.get("invalid"):
        return error_record(req, req["invalid"] + " Not sent, not charged.")
    attempts, last_resp, last_err = 0, None, ""
    for attempt in range(params["maxRetries"] + 1):
        attempts = attempt + 1
        try:
            last_resp = await asyncio.wait_for(_send_once(req, client, params, resolver),
                                               params["requestTimeoutSecs"])
        except BlockedAddress as exc:
            return error_record(req, f"Blocked: {exc}. Only public addresses are allowed; not charged.", attempts)
        except asyncio.TimeoutError:
            last_resp, last_err = None, f"Timed out after {params['requestTimeoutSecs']} s"
        except Exception as exc:  # DNS, TLS, conexão recusada, redirecionamento em loop
            last_resp, last_err = None, f"Connection failed ({type(exc).__name__}: {_short(exc)})"
        if last_resp is not None and last_resp["status"] not in RETRY_STATUSES:
            break
        if attempt < params["maxRetries"]:
            wait = _retry_after(last_resp["headers"]) if last_resp else None
            await sleep(wait if wait is not None else min(2 ** attempt, 8))
    if last_resp is not None:
        return build_record(req, last_resp, params, attempts)
    return error_record(req, f"{last_err}; not charged.", attempts)


CALLBACK_RETRY_STATUSES = RETRY_STATUSES | {500}


async def deliver_callback(rec: dict, client: Any, params: dict, resolver: Resolver = system_resolver,
                           sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> dict:
    """POST da linha (JSON) para a callbackUrl do usuário. Grátis; nunca derruba a linha.

    Devolve {'callbackStatus': int|None, 'callbackError': str|None}. Uma nova tentativa
    em erro de rede, timeout, 429 ou 5xx; sem redirecionamentos.
    """
    url = params["callbackUrl"]
    headers = {"Content-Type": "application/json", "User-Agent": DEFAULT_USER_AGENT}
    if params.get("callbackAuthorization"):
        headers["Authorization"] = params["callbackAuthorization"]
    payload = json.dumps(rec, ensure_ascii=False, default=str).encode("utf-8")
    last = ""
    for attempt in range(2):
        try:
            await ensure_public(url, resolver)
            resp = await asyncio.wait_for(
                client.post(url, content=payload, headers=headers, follow_redirects=False),
                params["requestTimeoutSecs"])
            if resp.status_code < 300:
                return {"callbackStatus": resp.status_code, "callbackError": None}
            last = f"Callback answered HTTP {resp.status_code}"
            if resp.status_code not in CALLBACK_RETRY_STATUSES:
                return {"callbackStatus": resp.status_code, "callbackError": last}
            status = resp.status_code
        except BlockedAddress as exc:
            return {"callbackStatus": None,
                    "callbackError": f"Callback blocked: {exc}. Only public addresses are allowed."}
        except asyncio.TimeoutError:
            last, status = f"Callback timed out after {params['requestTimeoutSecs']} s", None
        except Exception as exc:
            last, status = f"Callback failed ({type(exc).__name__}: {_short(exc)})", None
        if attempt == 0:
            await sleep(1)
    return {"callbackStatus": status, "callbackError": last}


async def fetch_records(params: dict, client: Any, log: Callable = print,
                        resolver: Resolver = system_resolver,
                        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> AsyncIterator[dict]:
    """Envia as requisições em paralelo e devolve os registros na ordem de entrada."""
    reqs = params["requests"][: params["maxResults"]]
    skipped = len(params["requests"]) - len(reqs)
    if skipped:
        log(f"{skipped} requests beyond maxResults were skipped.")
    sem = asyncio.Semaphore(params["maxConcurrency"])
    delay = params["delayBetweenRequestsMs"] / 1000

    async def one(r):
        async with sem:
            rec = await send_request(r, client, params, resolver, sleep)
            if params.get("callbackUrl"):
                rec.update(await deliver_callback(rec, client, params, resolver, sleep))
            if delay and not r.get("invalid"):
                await sleep(delay)
            return rec

    tasks = [asyncio.ensure_future(one(r)) for r in reqs]
    try:
        for t in tasks:
            yield await t
    finally:
        for t in tasks:
            t.cancel()

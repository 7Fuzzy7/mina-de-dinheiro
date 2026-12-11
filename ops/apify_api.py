"""Cliente mínimo da API da Apify. O token vem só da variável APIFY_TOKEN (segredo do GitHub)."""
import json
import os
import urllib.request

API = "https://api.apify.com/v2"


def call(method, path, body=None, token=None):
    token = token or os.environ.get("APIFY_TOKEN")
    if not token:
        raise RuntimeError("APIFY_TOKEN ausente")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method,
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read()
        if not raw:
            return None
        body = json.loads(raw)
        return body.get("data") if isinstance(body, dict) and "data" in body else body

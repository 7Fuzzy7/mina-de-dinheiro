"""Coleta a Apify Store pela API pública (sem login) e grava um retrato compacto.

Saída: data/raw/store-AAAA-MM-DD.jsonl.gz, um Actor por linha, só com os campos
usados na análise (sem README nem imagens). Só biblioteca padrão.

Uso: python intel/collect.py [--max 5000]
"""
import argparse
import datetime as dt
import gzip
import json
import pathlib
import time
import urllib.parse
import urllib.request

API = "https://api.apify.com/v2/store"
ROOT = pathlib.Path(__file__).resolve().parent.parent
PAGE = 100


def fetch_page(offset, sort="popularity", search=None):
    params = {"limit": PAGE, "offset": offset, "sortBy": sort}
    if search:
        params["search"] = search
    url = f"{API}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": "operacao-receita-intel/1.0"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)["data"]
        except Exception:
            if attempt == 3:
                raise
            time.sleep(5 * (attempt + 1))


def primary_price(pricing):
    """Preço do evento principal, no nível FREE (o mais alto) quando é escalonado."""
    pricing = pricing or {}
    events = (pricing.get("pricingPerEvent") or {}).get("actorChargeEvents") or {}
    for name, ev in events.items():
        if ev.get("isPrimaryEvent"):
            price = ev.get("eventPriceUsd")
            if price is None:
                price = ((ev.get("eventTieredPricingUsd") or {}).get("FREE") or {}).get("tieredEventPriceUsd")
            return name, price
    return None, None


def compact(item):
    stats = item.get("stats") or {}
    pricing = item.get("currentPricingInfo") or {}
    event, price = primary_price(pricing)
    return {
        "id": item.get("id"),
        "slug": f"{item.get('username')}/{item.get('name')}",
        "title": item.get("title"),
        "username": item.get("username"),
        "description": (item.get("description") or "")[:400],
        "categories": item.get("categories") or [],
        "verified": bool(item.get("isVerified")),
        "pricing_model": pricing.get("pricingModel"),
        "primary_event": event,
        "primary_price_usd": price,
        "n_events": len(((pricing.get("pricingPerEvent") or {}).get("actorChargeEvents") or {})),
        "users_total": stats.get("totalUsers") or 0,
        "users_7d": stats.get("totalUsers7Days") or 0,
        "users_30d": stats.get("totalUsers30Days") or 0,
        "users_90d": stats.get("totalUsers90Days") or 0,
        "runs_total": stats.get("totalRuns") or 0,
        "rating": stats.get("actorReviewRating") or None,
        "reviews": stats.get("actorReviewCount") or 0,
        "notice": item.get("notice"),
    }


def collect(max_items, fetcher=fetch_page, pause=1.0):
    out, offset = [], 0
    while offset < max_items:
        data = fetcher(offset)
        items = data.get("items", [])
        out.extend(compact(i) for i in items)
        if len(items) < PAGE:
            break
        offset += PAGE
        time.sleep(pause)
    return out


def save(records, out_dir=None, day=None):
    out_dir = pathlib.Path(out_dir) if out_dir else ROOT / "data" / "raw"
    out_dir.mkdir(parents=True, exist_ok=True)
    day = day or dt.date.today().isoformat()
    path = out_dir / f"store-{day}.jsonl.gz"
    with gzip.open(path, "wt", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return path


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--max", type=int, default=5000)
    args = ap.parse_args()
    print(save(collect(args.max)))
# Coleta diária via .github/workflows/intel.yml

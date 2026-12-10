"""Varredura de nichos da Apify Store.

Para cada termo de busca, lê a API pública da loja (sem login) e mede
demanda recente (usuários nos últimos 30 dias) contra oferta (número de
Actors concorrentes). Gera data/scan-AAAA-MM-DD.csv e data/ranking.md.

Uso: python scanner/scan_apify_store.py [arquivo_de_termos]
Só usa a biblioteca padrão, para rodar no GitHub Actions sem instalar nada.
"""
import csv
import datetime as dt
import json
import pathlib
import statistics
import sys
import time
import urllib.parse
import urllib.request

API = "https://api.apify.com/v2/store"
ROOT = pathlib.Path(__file__).resolve().parent.parent
PAGE = 100
MAX_PER_TERM = 300


def fetch(term, offset):
    qs = urllib.parse.urlencode({"search": term, "limit": PAGE, "offset": offset})
    req = urllib.request.Request(f"{API}?{qs}", headers={"User-Agent": "niche-scan/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)["data"]


def actors_for(term, fetcher=fetch):
    items, offset = [], 0
    while offset < MAX_PER_TERM:
        data = fetcher(term, offset)
        batch = data.get("items", [])
        items.extend(batch)
        if len(batch) < PAGE:
            break
        offset += PAGE
        time.sleep(1)  # educado com a API pública
    return items


def price_per_result(item):
    """Preço do evento principal em USD, quando o modelo é pay-per-event."""
    info = item.get("currentPricingInfo") or {}
    events = (info.get("pricingPerEvent") or {}).get("actorChargeEvents") or {}
    for ev in events.values():
        if ev.get("isPrimaryEvent"):
            if "eventPriceUsd" in ev:
                return ev["eventPriceUsd"]
            tiers = ev.get("eventTieredPricingUsd") or {}
            if "FREE" in tiers:
                return tiers["FREE"].get("tieredEventPriceUsd")
    return None


def summarize(term, items):
    users30 = [(i.get("stats") or {}).get("totalUsers30Days", 0) or 0 for i in items]
    ratings = [(i.get("stats") or {}).get("actorReviewRating") for i in items]
    ratings = [r for r in ratings if r]
    total30 = sum(users30)
    top = max(users30, default=0)
    n = len(items)
    # Demanda que NÃO está concentrada no líder, por concorrente: quanto maior, mais espaço.
    room = (total30 - top) / n if n else 0
    # Pontuação: demanda total alta, poucos concorrentes, líder mal avaliado.
    lead_rating = 0
    if items:
        leader = max(items, key=lambda i: (i.get("stats") or {}).get("totalUsers30Days", 0) or 0)
        lead_rating = (leader.get("stats") or {}).get("actorReviewRating") or 0
    score = total30 / (n + 1) * (1.3 if lead_rating and lead_rating < 4 else 1.0)
    prices = [p for p in (price_per_result(i) for i in items) if p]
    return {
        "termo": term,
        "concorrentes": n,
        "usuarios_30d_total": total30,
        "usuarios_30d_lider": top,
        "espaco_por_concorrente": round(room, 1),
        "nota_media": round(statistics.mean(ratings), 2) if ratings else "",
        "nota_lider": lead_rating or "",
        "preco_mediano_usd": round(statistics.median(prices), 5) if prices else "",
        "pontuacao": round(score, 1),
    }


def main(terms_file=None, fetcher=fetch, out_dir=None):
    terms_path = pathlib.Path(terms_file) if terms_file else ROOT / "scanner" / "terms.txt"
    terms = [t.strip() for t in terms_path.read_text(encoding="utf-8").splitlines()
             if t.strip() and not t.startswith("#")]
    rows = []
    for term in terms:
        try:
            rows.append(summarize(term, actors_for(term, fetcher)))
        except Exception as exc:  # um termo com erro não derruba a varredura
            rows.append({"termo": term, "concorrentes": "erro", "pontuacao": 0, "erro": str(exc)})
    rows.sort(key=lambda r: r.get("pontuacao", 0) or 0, reverse=True)

    out = pathlib.Path(out_dir) if out_dir else ROOT / "data"
    out.mkdir(parents=True, exist_ok=True)
    today = dt.date.today().isoformat()
    fields = ["termo", "concorrentes", "usuarios_30d_total", "usuarios_30d_lider",
              "espaco_por_concorrente", "nota_media", "nota_lider", "preco_mediano_usd",
              "pontuacao", "erro"]
    with open(out / f"scan-{today}.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)

    lines = [f"# Ranking de nichos — {today}", "",
             "Pontuação = usuários nos últimos 30 dias / (concorrentes + 1), "
             "+30% se o líder tem nota abaixo de 4.", "",
             "| Termo | Concorrentes | Usuários 30d | Líder 30d | Preço mediano (USD) | Pontuação |",
             "| --- | --- | --- | --- | --- | --- |"]
    for r in rows[:30]:
        lines.append(f"| {r['termo']} | {r.get('concorrentes','')} | {r.get('usuarios_30d_total','')} | "
                     f"{r.get('usuarios_30d_lider','')} | {r.get('preco_mediano_usd','')} | {r.get('pontuacao','')} |")
    (out / "ranking.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return rows


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)

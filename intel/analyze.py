"""Relatórios de inteligência de mercado a partir dos retratos de data/raw/.

Gera data/reports/AAAA-MM-DD.md com:
  1. Actors mais usados (usuários em 30 dias)
  2. Desenvolvedores de maior alcance (mínimo 30)
  3. Categorias por demanda e por crescimento (30d contra a média de 90d)
  4. Oportunidades: demanda por concorrente alta
  5. Líderes mal avaliados (muitos usuários, nota < 4)
  6. Preços praticados por categoria
  7. Agentes de IA e MCP
  8. Receita ESTIMADA dos líderes, com as premissas escritas
  9. Nichos leves em alta: Actors dentro das regras da operação (sem redes
     sociais, dados de pessoas, contatos ou e-commerce) que mais ganharam
     usuários contra o retrato de ~14 dias antes

Limites dos dados: a API pública mostra usuários, não pagantes, nem receita,
nem reclamações em texto. Tudo que depende disso é estimativa e vem marcado.
"""
import collections
import datetime as dt
import gzip
import json
import pathlib
import statistics
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent

# Premissas da estimativa de receita (ajustáveis; ficam impressas no relatório).
ASSUMPTIONS = {
    "paying_share": 0.10,          # fração dos usuários de 30d que gera cobrança relevante
    "results_per_paying_user": 500,  # resultados cobrados por pagante por mês
    "apify_commission": 0.20,
}

AI_MARKERS = ("MCP", "AI_AND_ML", "AGENT", "LLM")

# Fora das regras da operação: redes sociais, dados de pessoas e contatos,
# e-commerce e marketplaces. Filtra por categoria e por palavra no título/slug.
OUT_OF_SCOPE_CATEGORIES = frozenset({
    "SOCIAL_MEDIA", "INSTAGRAM", "TIKTOK", "FACEBOOK", "LINKEDIN", "X_TWITTER", "YOUTUBE",
    "REDDIT", "SOCIAL_POSTS", "PROFILES", "INFLUENCER_AND_CREATOR_OUTREACH",
    "GENERATE_LEADS", "CONTACT_DETAILS", "LEAD_ENRICHMENT_AND_VALIDATION",
    "BUILD_B2B_PROSPECT_LISTS", "JOB_PLATFORMS", "JOB_LISTINGS",
    "ECOMMERCE", "AMAZON", "EBAY", "REAL_ESTATE_LISTINGS", "REVIEWS",
    "SCRAPE_CLASSIFIEDS_AND_P2P_MARKETPLACE_LISTINGS", "CLASSIFIEDS_AND_PEER_TO_PEER",
})
OUT_OF_SCOPE_WORDS = (
    "instagram", "tiktok", "facebook", "linkedin", "twitter", "tweet", "youtube", "reddit",
    "telegram", "whatsapp", "pinterest", "threads", "email", "e-mail", "phone", "leads",
    "people", "person", "face search", "osint", "amazon", "ebay", "shopify", "aliexpress",
    "marketplace", "airbnb", "zillow", "jobs",
)


def load(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def latest_snapshots(raw_dir, n=2):
    files = sorted(pathlib.Path(raw_dir).glob("store-*.jsonl.gz"))
    return files[-n:]


def is_ai(a):
    text = " ".join(a.get("categories") or []) + " " + (a.get("title") or "")
    return any(m in text.upper() for m in AI_MARKERS)


def growth(a):
    """Usuários de 30 dias contra a média mensal dos últimos 90 dias (1.0 = estável)."""
    base = (a.get("users_90d") or 0) / 3
    return round((a.get("users_30d") or 0) / base, 2) if base >= 5 else None


def estimated_revenue(a, assumptions=ASSUMPTIONS):
    price = a.get("primary_price_usd")
    if not price:
        return None
    gross = a["users_30d"] * assumptions["paying_share"] * assumptions["results_per_paying_user"] * price
    return round(gross * (1 - assumptions["apify_commission"]), 2)


def developers(actors, top=40):
    by = collections.defaultdict(list)
    for a in actors:
        by[a["username"]].append(a)
    rows = []
    for user, items in by.items():
        ratings = [i["rating"] for i in items if i.get("rating")]
        cats = collections.Counter(c for i in items for c in i.get("categories") or [])
        models = collections.Counter(i.get("pricing_model") or "?" for i in items)
        rows.append({
            "username": user,
            "actors": len(items),
            "users_30d": sum(i["users_30d"] for i in items),
            "best_actor": max(items, key=lambda i: i["users_30d"])["slug"],
            "avg_rating": round(statistics.mean(ratings), 2) if ratings else None,
            "top_categories": ", ".join(c for c, _ in cats.most_common(3)),
            "pricing_models": ", ".join(f"{m}:{n}" for m, n in models.most_common()),
            "share_ai": round(sum(is_ai(i) for i in items) / len(items), 2),
        })
    rows.sort(key=lambda r: r["users_30d"], reverse=True)
    return rows[:top]


def categories(actors):
    by = collections.defaultdict(list)
    for a in actors:
        for c in a.get("categories") or []:
            by[c].append(a)
    rows = []
    for c, items in by.items():
        users = sum(i["users_30d"] for i in items)
        top = max(i["users_30d"] for i in items)
        g = [growth(i) for i in items if growth(i)]
        prices = [i["primary_price_usd"] for i in items if i.get("primary_price_usd")]
        rows.append({
            "category": c,
            "actors": len(items),
            "users_30d": users,
            "leader_share": round(top / users, 2) if users else None,
            "demand_per_actor": round(users / len(items), 1),
            "median_growth": round(statistics.median(g), 2) if g else None,
            "median_price": round(statistics.median(prices), 5) if prices else None,
        })
    return rows


def opportunities(cats, min_users=300):
    """Muita demanda por concorrente e líder sem monopólio."""
    rows = [c for c in cats if c["users_30d"] >= min_users and (c["leader_share"] or 1) < 0.6]
    return sorted(rows, key=lambda c: c["demand_per_actor"], reverse=True)


def weak_leaders(actors, min_users=500):
    rows = [a for a in actors if a["users_30d"] >= min_users and a.get("rating") and a["rating"] < 4]
    return sorted(rows, key=lambda a: a["users_30d"], reverse=True)


def in_scope(a):
    """True se o Actor está num nicho que a operação pode atacar (regras do doc)."""
    if set(a.get("categories") or []) & OUT_OF_SCOPE_CATEGORIES:
        return False
    text = f"{a.get('title') or ''} {a.get('slug') or ''}".lower()
    return not any(w in text for w in OUT_OF_SCOPE_WORDS)


def rising_in_scope(actors, past, min_users=25, min_gain=0.2, top=30):
    """Actors dentro das regras que ganharam usuários de 30d contra um retrato antigo.

    past: lista de Actors do retrato de comparação (~14 dias antes). Actors que
    não existiam nele entram com base 0 (novos). Ordena pelo ganho absoluto.
    """
    before = {a["slug"]: a.get("users_30d") or 0 for a in past}
    rows = []
    for a in actors:
        now = a.get("users_30d") or 0
        if now < min_users or not in_scope(a):
            continue
        base = before.get(a["slug"], 0)
        if base and (now - base) / base < min_gain:
            continue
        if now <= base:
            continue
        rows.append({
            "slug": a["slug"], "users_30d": now, "users_30d_before": base if a["slug"] in before else None,
            "gain": now - base, "primary_price_usd": a.get("primary_price_usd"),
            "rating": round(a["rating"], 2) if a.get("rating") else None,
            "title": (a.get("title") or "")[:60],
        })
    rows.sort(key=lambda r: r["gain"], reverse=True)
    return rows[:top]


def snapshot_near(raw_dir, day, days_back=14):
    """Retrato mais recente com data <= day - days_back (ou o mais antigo, se faltar)."""
    target = (dt.date.fromisoformat(day) - dt.timedelta(days=days_back)).isoformat()
    files = sorted(pathlib.Path(raw_dir).glob("store-*.jsonl.gz"))
    older = [f for f in files if f.name[6:16] <= target]
    if older:
        return older[-1]
    earlier = [f for f in files if f.name[6:16] < day]
    return earlier[0] if earlier else None


def table(rows, cols):
    if not rows:
        return "_sem dados_\n"
    out = ["| " + " | ".join(cols) + " |", "| " + " | ".join("---" for _ in cols) + " |"]
    for r in rows:
        out.append("| " + " | ".join("" if r.get(c) is None else str(r.get(c)) for c in cols) + " |")
    return "\n".join(out) + "\n"


def report(actors, day=None, past=None, past_day=None):
    day = day or dt.date.today().isoformat()
    for a in actors:
        a["growth"] = growth(a)
        a["est_revenue_month_usd"] = estimated_revenue(a)
    cats = categories(actors)
    top = sorted(actors, key=lambda a: a["users_30d"], reverse=True)
    ai = [a for a in top if is_ai(a)]
    parts = [
        f"# Inteligência de mercado — Apify Store — {day}\n",
        f"Base: {len(actors)} Actors mais populares. Usuários não são pagantes; receita é estimativa.\n",
        "## 1. Actors mais usados (30 dias)\n",
        table(top[:30], ["slug", "users_30d", "growth", "rating", "reviews", "pricing_model", "primary_price_usd"]),
        "## 2. Desenvolvedores de maior alcance\n",
        table(developers(actors), ["username", "actors", "users_30d", "best_actor", "avg_rating",
                                   "top_categories", "pricing_models", "share_ai"]),
        "## 3. Categorias por crescimento (mín. 300 usuários em 30d)\n",
        table(sorted([c for c in cats if c["users_30d"] >= 300 and c["median_growth"]],
                     key=lambda c: c["median_growth"], reverse=True)[:25],
              ["category", "actors", "users_30d", "median_growth", "demand_per_actor", "median_price"]),
        "## 4. Oportunidades: demanda por concorrente, sem monopólio\n",
        table(opportunities(cats)[:25], ["category", "actors", "users_30d", "demand_per_actor",
                                         "leader_share", "median_price"]),
        "## 5. Líderes mal avaliados (≥ 500 usuários em 30d, nota < 4)\n",
        table(weak_leaders(actors)[:25], ["slug", "users_30d", "rating", "reviews", "primary_price_usd"]),
        "## 6. Agentes de IA e MCP\n",
        table(ai[:25], ["slug", "users_30d", "growth", "rating", "primary_price_usd"]),
        "## 7. Receita mensal ESTIMADA dos líderes (não é dado público)\n",
        "Premissas: " + ", ".join(f"{k}={v}" for k, v in ASSUMPTIONS.items()) +
        ". Serve para comparar ordens de grandeza, não para prever receita.\n\n",
        table(sorted([a for a in top[:200] if a["est_revenue_month_usd"]],
                     key=lambda a: a["est_revenue_month_usd"], reverse=True)[:20],
              ["slug", "users_30d", "primary_price_usd", "est_revenue_month_usd"]),
        f"## 9. Nichos leves em alta (dentro das regras; contra {past_day or 'sem retrato antigo'})\n",
        "Sem redes sociais, dados de pessoas, contatos ou e-commerce; mín. 25 usuários em 30d e ganho de 20% ou mais. "
        "É triagem: cada nicho ainda precisa de fonte oficial ou aberta, sem conta nova nem API paga, e margem de 50%.\n\n",
        table(rising_in_scope(actors, past) if past is not None else [],
              ["slug", "users_30d", "users_30d_before", "gain", "primary_price_usd", "rating", "title"]),
        "## Limitações\n",
        "- Reclamações em texto, issues e receita real não estão na API pública: ficam para leitura manual das páginas dos líderes mal avaliados.\n",
        "- Crescimento (seções 1 a 6) compara 30 dias com a média de 90 dias do próprio Actor; a seção 9 compara com o retrato de ~14 dias antes.\n",
    ]
    return "\n".join(parts)


def main(raw_dir=None, out_dir=None):
    raw_dir = pathlib.Path(raw_dir) if raw_dir else ROOT / "data" / "raw"
    snaps = latest_snapshots(raw_dir, 1)
    if not snaps:
        sys.exit("nenhum retrato em data/raw")
    actors = load(snaps[-1])
    day = snaps[-1].name[6:16]
    old = snapshot_near(raw_dir, day)
    past = load(old) if old else None
    past_day = old.name[6:16] if old else None
    out_dir = pathlib.Path(out_dir) if out_dir else ROOT / "data" / "reports"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{day}.md"
    path.write_text(report(actors, day, past, past_day), encoding="utf-8")
    (out_dir / "latest.md").write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    return path


if __name__ == "__main__":
    print(main())
# Atualizado em 2026-12-10

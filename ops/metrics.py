"""Coleta métricas reais dos Actors do Pedro e grava data/ops/metrics.json.

Usuários e execuções vêm da API. Receita e pagamentos não têm endpoint público
documentado; ficam como null até serem lidos no Console (aba Insights).
"""
import datetime as dt
import json
import pathlib

from apify_api import call

ROOT = pathlib.Path(__file__).resolve().parent.parent


def summarize(acts, limits):
    rows = []
    for a in acts:
        st = a.get("stats") or {}
        rows.append({
            "name": a.get("name"),
            "public": a.get("isPublic"),
            "users_total": st.get("totalUsers"),
            "users_30d": st.get("totalUsers30Days"),
            "runs_total": st.get("totalRuns"),
            "last_run": st.get("lastRunStartedAt"),
        })
    return {
        "collected_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "monthly_usage_usd": (limits.get("current") or {}).get("monthlyUsageUsd"),
        "monthly_cap_usd": (limits.get("limits") or {}).get("maxMonthlyUsageUsd"),
        "revenue_usd": None,
        "actors": rows,
    }


def main():
    acts = (call("GET", "/acts?my=1&limit=100") or {}).get("items", [])
    detailed = [call("GET", f"/acts/{a['id']}") for a in acts]
    limits = call("GET", "/users/me/limits") or {}
    out = ROOT / "data" / "ops"
    out.mkdir(parents=True, exist_ok=True)
    (out / "metrics.json").write_text(json.dumps(summarize(detailed, limits), indent=2) + "\n")
    print(f"{len(detailed)} Actors registrados")


if __name__ == "__main__":
    main()

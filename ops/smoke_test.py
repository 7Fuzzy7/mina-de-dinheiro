"""Testes reais na Apify: roda cada Actor da conta com as entradas de ops/smoke_inputs.json.

Grava data/ops/smoke.json com status, itens, erros e custo de cada execução.
Entradas pequenas (poucos resultados) para caber nos créditos gratuitos.
"""
import datetime as dt
import json
import pathlib
import sys
import time
import urllib.error

from apify_api import call

ROOT = pathlib.Path(__file__).resolve().parent.parent
MAX_TOTAL_USD = 0.50  # teto de custo de uma rodada de testes


def refresh_final_costs(results, wait_secs=90):
    """O usageTotalUsd lido logo ao fim da execução ainda não está fechado (vinha até 80x menor).
    Espera e relê cada execução para gravar o custo final."""
    if not any(r.get("run_id") for r in results):
        return
    time.sleep(wait_secs)
    for r in results:
        if not r.get("run_id"):
            continue
        try:
            run = call("GET", f"/actor-runs/{r['run_id']}") or {}
        except urllib.error.HTTPError:
            continue
        if run.get("usageTotalUsd") is not None:
            r["cost_usd"] = round(run["usageTotalUsd"], 5)
            r["cost_final"] = True


def main():
    inputs = json.loads((ROOT / "ops" / "smoke_inputs.json").read_text())
    acts = {a["name"]: a for a in (call("GET", "/acts?my=1&limit=100") or {}).get("items", [])}
    results, spent = [], 0.0
    for name, cases in inputs.items():
        act = acts.get(name)
        if not act:
            results.append({"actor": name, "status": "NOT_DEPLOYED"})
            continue
        for i, case in enumerate(cases, 1):
            if spent >= MAX_TOTAL_USD:
                results.append({"actor": name, "case": i, "status": "SKIPPED_BUDGET"})
                continue
            try:
                run = call("POST", f"/acts/{act['id']}/runs?waitForFinish=240", case) or {}
            except urllib.error.HTTPError as exc:  # entrada recusada etc.: registra e segue
                detail = exc.read().decode("utf-8", "replace")[:300]
                results.append({"actor": name, "case": i, "status": f"START_FAILED_{exc.code}",
                                "status_message": detail})
                continue
            items = call("GET", f"/datasets/{run.get('defaultDatasetId')}/items?clean=1&limit=50") \
                if run.get("defaultDatasetId") else []
            items = items if isinstance(items, list) else []
            cost = run.get("usageTotalUsd") or 0
            spent += cost
            results.append({
                "actor": name, "case": i, "status": run.get("status"), "run_id": run.get("id"),
                "items": len(items), "errors": sum(1 for x in items if x.get("error")),
                "seconds": (run.get("stats") or {}).get("runTimeSecs"),
                "cost_usd": round(cost, 5), "status_message": run.get("statusMessage"),
                "errors_detail": [x.get("errorMessage") or x.get("error") for x in items if x.get("error")][:3],
                "sample": {k: v for k, v in (items[0] if items else {}).items()
                           if k in ("url", "title", "screenshotUrl", "error", "errorMessage", "lastmod", "published",
                                     "emailProvider")},
            })
    refresh_final_costs(results)
    spent = sum(r.get("cost_usd") or 0 for r in results)
    out = {"ran_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
           "total_cost_usd": round(spent, 4), "results": results}
    path = ROOT / "data" / "ops" / "smoke.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({"total_cost_usd": out["total_cost_usd"],
                      "ok": sum(r.get("status") == "SUCCEEDED" for r in results), "runs": len(results)}))
    sys.exit(1 if failed(results) else 0)


def failed(results):
    """Falhas reais. NOT_DEPLOYED não conta: acontece quando a rodada do push roda antes
    do deploy criar um Actor novo (a rodada pós-deploy o testa) ou quando o Actor não
    passou no portão de qualidade e por isso não foi implantado."""
    return [r for r in results if r.get("status") not in ("SUCCEEDED", "NOT_DEPLOYED")]


if __name__ == "__main__":
    main()
# rodada 2

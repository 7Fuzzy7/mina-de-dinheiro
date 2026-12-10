"""Trava de custo: impede passar dos créditos gratuitos da conta Apify do Pedro.

1. Fixa o teto de gasto mensal da conta (maxMonthlyUsageUsd) no valor gratuito.
2. Se o uso do mês passar de ALERT_SHARE do teto, aborta as execuções em andamento
   da conta e sai com erro (o GitHub Actions avisa por e-mail).
Não imprime token nem dados pessoais.
"""
import sys

from apify_api import call

FREE_USD = 5.0
ALERT_SHARE = 0.8


def decide(used_usd, cap_usd=FREE_USD, alert_share=ALERT_SHARE):
    if used_usd >= cap_usd * alert_share:
        return "abort"
    return "ok"


def main():
    limits = call("GET", "/users/me/limits") or {}
    current = (limits.get("current") or {}).get("monthlyUsageUsd", 0) or 0
    cap = (limits.get("limits") or {}).get("maxMonthlyUsageUsd")
    if cap is None or cap > FREE_USD:
        call("PUT", "/users/me/limits", {"maxMonthlyUsageUsd": FREE_USD})
        print(f"Teto mensal ajustado para US$ {FREE_USD:.2f}")
    print(f"Uso do mês: US$ {current:.4f} de US$ {FREE_USD:.2f}")
    if decide(current) == "abort":
        runs = call("GET", "/actor-runs?status=RUNNING&limit=100") or {}
        for run in runs.get("items", []):
            call("POST", f"/actor-runs/{run['id']}/abort")
            print(f"Execução {run['id']} abortada pela trava de custo")
        sys.exit("Uso acima de 80% do limite gratuito: execuções abortadas")


if __name__ == "__main__":
    main()

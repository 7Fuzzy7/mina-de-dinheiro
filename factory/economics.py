"""Unidade econômica de um Actor pago por evento.

Na Apify, com pay-per-event o desenvolvedor recebe a receita menos 20% de
comissão menos o custo de plataforma das execuções (computação, proxy,
armazenamento). APIs externas pagas também saem da margem.

Uso: python factory/economics.py actors/<nome>/pricing.json
"""
import json
import sys
from dataclasses import dataclass, asdict

APIFY_COMMISSION = 0.20
CU_PRICE_USD = 0.20          # 1 CU = 1 GB de RAM por hora (plano gratuito e Creator)
RESIDENTIAL_PROXY_USD_GB = 8.0
STORAGE_USD_PER_1K_WRITES = 0.005  # estimativa conservadora para datasets pequenos


@dataclass
class RunProfile:
    results: int                 # resultados cobrados por execução típica
    price_per_result: float      # USD
    start_fee: float = 0.0       # USD cobrado ao iniciar
    memory_gb: float = 0.25
    seconds: float = 30.0
    proxy_gb: float = 0.0        # proxy residencial
    external_api_usd: float = 0.0


def unit_economics(p: RunProfile):
    revenue = p.results * p.price_per_result + p.start_fee
    commission = revenue * APIFY_COMMISSION
    compute = p.memory_gb * (p.seconds / 3600) * CU_PRICE_USD
    proxy = p.proxy_gb * RESIDENTIAL_PROXY_USD_GB
    storage = p.results / 1000 * STORAGE_USD_PER_1K_WRITES
    cost = compute + proxy + storage + p.external_api_usd
    profit = revenue - commission - cost
    margin = profit / revenue if revenue else 0.0
    # Resultados por execução a partir dos quais a execução dá lucro.
    per_result_net = p.price_per_result * (1 - APIFY_COMMISSION) - STORAGE_USD_PER_1K_WRITES / 1000
    fixed = compute + proxy + p.external_api_usd - p.start_fee * (1 - APIFY_COMMISSION)
    breakeven = max(0, fixed / per_result_net) if per_result_net > 0 else float("inf")
    return {
        "receita_por_execucao": round(revenue, 5),
        "comissao_apify": round(commission, 5),
        "custo_computacao": round(compute, 5),
        "custo_proxy": round(proxy, 5),
        "custo_armazenamento": round(storage, 5),
        "custo_apis_externas": round(p.external_api_usd, 5),
        "lucro_por_execucao": round(profit, 5),
        "margem": round(margin, 3),
        "ponto_equilibrio_resultados": round(breakeven, 1),
    }


def monthly(p: RunProfile, runs_per_month: int):
    u = unit_economics(p)
    return {k: round(v * runs_per_month, 2) for k, v in u.items()
            if k not in ("margem", "ponto_equilibrio_resultados")}


if __name__ == "__main__":
    spec = json.load(open(sys.argv[1], encoding="utf-8"))
    profile = RunProfile(**spec["typical_run"])
    print(json.dumps({"perfil": asdict(profile), "por_execucao": unit_economics(profile)},
                     ensure_ascii=False, indent=2))

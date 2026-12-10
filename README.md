# Operação de Receita — infraestrutura

Ferramentas de pesquisa de mercado, fábrica e operação de Actors para a Apify Store. Repositório público: nenhum token ou dado pessoal fica aqui; credenciais existem só como segredos do GitHub Actions.

| Pasta | O que faz |
| --- | --- |
| `intel/` | Coleta diária da Apify Store (API pública) e relatório de inteligência de mercado em `data/reports/latest.md` |
| `factory/` | Template de Actor em Python, gerador (`new_actor.py`), portão de qualidade e cálculo de rentabilidade |
| `actors/` | Um Actor por pasta, cada um com `spec.json` (fonte, demanda, preço, avaliações) |
| `docs/` | Regras de publicação e de avaliação |
| `.github/workflows/` | `intel.yml` (diário) e `ci.yml` (testes e portão a cada push) |

Criar um Actor: `python factory/new_actor.py nome-do-actor "Título" "Descrição"`, implementar `src/core.py`, completar `spec.json` e o README, rodar `python factory/quality_gate.py actors/nome-do-actor`.

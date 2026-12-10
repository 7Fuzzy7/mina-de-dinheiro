# Operação de Receita — infraestrutura

Repositório privado da operação do Pedro. Controle e estado: doc "Operação de Receita — Central de Controle" no Claude.

- `scanner/`: varredura diária de nichos da Apify Store (API pública, sem login)
- `.github/workflows/scan.yml`: roda a varredura todo dia no GitHub Actions e salva em `data/`
- `tests/`: testes do scanner

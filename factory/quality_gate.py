"""Portão de qualidade: um Actor só é publicável se passar em todas as checagens.

Uso: python factory/quality_gate.py actors/<nome>
Sai com código 1 se alguma checagem obrigatória falhar.
"""
import json
import pathlib
import re
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from economics import RunProfile, unit_economics  # noqa: E402

README_SECTIONS = ["## What it does", "## Input", "## Output", "## Pricing",
                   "## Data source and legal", "## Limits", "## FAQ"]
SECRET_PATTERNS = [r"apify_api_[A-Za-z0-9]{20,}", r"ghp_[A-Za-z0-9]{30,}", r"sk-[A-Za-z0-9]{20,}",
                   r"AKIA[0-9A-Z]{16}", r"-----BEGIN [A-Z ]*PRIVATE KEY-----"]
MIN_MARGIN = 0.50
MIN_README_WORDS = 300


def check(actor_dir, run_tests=True):
    d = pathlib.Path(actor_dir).resolve()
    results = []

    def add(name, ok, detail=""):
        results.append({"check": name, "ok": bool(ok), "detail": detail})

    spec_path = d / "spec.json"
    spec = json.loads(spec_path.read_text(encoding="utf-8")) if spec_path.exists() else {}
    add("spec.json existe", spec_path.exists())

    src = spec.get("data_source", {})
    add("fonte oficial ou aberta", src.get("official_or_open") is True, src.get("url", ""))
    add("sem login nem burlar bloqueio", src.get("requires_login") is False and src.get("bypasses_blocking") is False)
    add("sem dados pessoais", src.get("personal_data") is False)
    add("termos da fonte permitem uso automatizado", src.get("terms_allow_automation") is True, src.get("terms_url", ""))
    add("sem conflito com o emprego do Pedro", spec.get("employer_conflict") is False)
    add("evidência de demanda registrada", bool(spec.get("demand_evidence")), str(spec.get("demand_evidence", ""))[:120])

    actor_json = d / ".actor" / "actor.json"
    try:
        aj = json.loads(actor_json.read_text(encoding="utf-8"))
        add("actor.json válido", aj.get("name") == spec.get("name") and aj.get("actorSpecification") == 1)
    except Exception as exc:
        add("actor.json válido", False, str(exc))

    schema_path = d / ".actor" / "input_schema.json"
    try:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        props = schema.get("properties", {})
        add("input_schema com descrições", props and all(p.get("description") for p in props.values()))
        add("limite de resultados no input", "maxResults" in props)
    except Exception as exc:
        add("input_schema com descrições", False, str(exc))

    readme = (d / "README.md").read_text(encoding="utf-8") if (d / "README.md").exists() else ""
    missing = [s for s in README_SECTIONS if s not in readme]
    add("README com todas as seções", not missing, ", ".join(missing))
    add(f"README com {MIN_README_WORDS}+ palavras", len(readme.split()) >= MIN_README_WORDS, str(len(readme.split())))
    add("README sem marcadores pendentes", "{{" not in readme and "TODO" not in readme)

    pricing = spec.get("pricing", {})
    try:
        econ = unit_economics(RunProfile(**pricing["typical_run"]))
        add(f"margem >= {int(MIN_MARGIN * 100)}%", econ["margem"] >= MIN_MARGIN, str(econ))
    except Exception as exc:
        add(f"margem >= {int(MIN_MARGIN * 100)}%", False, str(exc))

    leaked = []
    for f in d.rglob("*"):
        if f.is_file() and f.suffix in {".py", ".json", ".md", ".txt", ".yml", ".yaml", ""}:
            text = f.read_text(encoding="utf-8", errors="ignore")
            leaked += [f.name for p in SECRET_PATTERNS if re.search(p, text)]
    add("sem segredos no código", not leaked, ", ".join(leaked))

    tests = list((d / "tests").glob("test_*.py"))
    add("testes existem", bool(tests))
    if run_tests and tests:
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", str(d / "tests")],
                           capture_output=True, text=True, cwd=d)
        add("testes passam", r.returncode == 0, r.stdout.strip().splitlines()[-1] if r.stdout.strip() else r.stderr[-200:])
    return results


def main(actor_dir):
    results = check(actor_dir)
    for r in results:
        print(("OK   " if r["ok"] else "FALHA"), r["check"], ("— " + r["detail"]) if r["detail"] and not r["ok"] else "")
    ok = all(r["ok"] for r in results)
    print("\nPUBLICÁVEL" if ok else "\nNÃO PUBLICÁVEL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))

"""Cria um Actor novo a partir do template e de uma ideia aprovada.

Uso: python factory/new_actor.py <nome-kebab> "<Título>" "<Descrição curta>"
Gera actors/<nome>/ com o template preenchido e um spec.json a completar
(fonte de dados, evidência de demanda, preço). O portão de qualidade
(factory/quality_gate.py) recusa a publicação enquanto o spec estiver incompleto.
"""
import json
import pathlib
import re
import shutil
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "factory" / "templates" / "python-actor"


def spec_skeleton(name, title, description):
    return {
        "name": name,
        "title": title,
        "description": description,
        "status": "ideia",
        "conflict_of_interest": None,
        "demand_evidence": "",
        "data_source": {
            "url": "",
            "official_or_open": None,
            "requires_login": None,
            "bypasses_blocking": None,
            "personal_data": None,
            "terms_url": "",
            "terms_allow_automation": None,
        },
        "pricing": {
            "event": "result",
            "typical_run": {"results": 100, "price_per_result": 0.002, "start_fee": 0.0,
                            "memory_gb": 0.25, "seconds": 30, "proxy_gb": 0.0, "external_api_usd": 0.0},
        },
        "reviews": {"d7": None, "d15": None, "d30": None, "d60": None},
    }


def create(name, title, description, actors_dir=None):
    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name) or len(name) > 63:
        raise ValueError("nome deve ser kebab-case, até 63 caracteres")
    actors_dir = pathlib.Path(actors_dir) if actors_dir else ROOT / "actors"
    dest = actors_dir / name
    if dest.exists():
        raise FileExistsError(dest)
    shutil.copytree(TEMPLATE, dest)
    for f in dest.rglob("*"):
        if f.is_file() and f.suffix in {".json", ".md", ".py", ""}:
            text = f.read_text(encoding="utf-8")
            text = (text.replace("{{NAME}}", name).replace("{{TITLE}}", title)
                        .replace("{{DESCRIPTION}}", description.replace('"', "'")))
            f.write_text(text, encoding="utf-8")
    (dest / "spec.json").write_text(json.dumps(spec_skeleton(name, title, description),
                                               ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return dest


if __name__ == "__main__":
    print(create(*sys.argv[1:4]))

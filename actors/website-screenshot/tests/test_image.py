from pathlib import Path

DOCKERFILE = Path(__file__).resolve().parents[1] / "Dockerfile"


def test_base_image_is_chrome_only():
    # O Actor só usa Chromium; a imagem com Firefox e WebKit alonga a partida a frio.
    froms = [l.split()[1] for l in DOCKERFILE.read_text().splitlines() if l.startswith("FROM ")]
    assert froms == ["apify/actor-python-playwright-chrome:3.12"]


def test_launch_uses_chromium_only():
    src = (DOCKERFILE.parent / "src" / "main.py").read_text()
    assert "pw.chromium.launch" in src
    assert "pw.firefox" not in src and "pw.webkit" not in src

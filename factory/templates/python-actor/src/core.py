"""Núcleo do Actor. Substitua fetch_records pela consulta à fonte oficial."""
from typing import Any, AsyncIterator


def validate_input(raw: dict) -> dict:
    max_results = int(raw.get("maxResults", 100))
    if not 1 <= max_results <= 100000:
        raise ValueError("maxResults deve estar entre 1 e 100000")
    return {**raw, "maxResults": max_results}


async def fetch_records(params: dict, client: Any) -> AsyncIterator[dict]:
    raise NotImplementedError("Implemente a consulta à fonte de dados")
    yield {}  # pragma: no cover

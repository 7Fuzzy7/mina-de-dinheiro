"""Entrada na Apify: lê o input, baixa os arquivos, grava no key-value store e cobra.

Cobrança: um evento 'file-downloaded' por arquivo guardado (inclui os primeiros 5 MB) e um
'extra-5mb' por bloco de 5 MB iniciado além disso. Falhas, repetidos, páginas HTML, tipos
filtrados e arquivos acima do limite vão para o dataset com o motivo e não são cobrados.
"""
import json
import os
import tempfile
import zipfile

import httpx
from apify import Actor

from .core import InputError, download_all, targets_from_items, validate_input
from .sources import collect_source_targets

FILE_EVENT = "file-downloaded"
EXTRA_EVENT = "extra-5mb"
PAGE = 1000


def _limit_hit(result) -> bool:
    hit = getattr(result, "event_charge_limit_reached", False)
    return hit is True or (isinstance(hit, dict) and bool(hit.get(FILE_EVENT)))


async def _dataset_targets(params: dict) -> list:
    client = Actor.apify_client.dataset(params["datasetId"])
    items, offset = [], 0
    while len(items) < params["maxDatasetItems"]:
        page = await client.list_items(offset=offset, limit=min(PAGE, params["maxDatasetItems"] - len(items)),
                                       clean=True)
        batch = list(getattr(page, "items", None) or [])
        if not batch:
            break
        items.extend(batch)
        offset += len(batch)
    targets = targets_from_items(items, params["urlFields"], params["fileNameField"])  # sourceItem = linha
    Actor.log.info(f"Read {len(items)} dataset rows with {len(targets)} file URLs "
                   f"(fields: {', '.join(params['urlFields'])}).")
    return targets


async def main() -> None:
    async with Actor:
        raw = await Actor.get_input() or {}
        try:
            params = validate_input(raw)
        except InputError as exc:
            await Actor.fail(status_message=str(exc))
            return
        client = httpx.AsyncClient(timeout=params["requestTimeoutSecs"], trust_env=False,
                                   limits=httpx.Limits(max_connections=params["maxConcurrency"] * 2))
        try:
            await _run(params, client)
        finally:
            await client.aclose()


async def _run(params: dict, client: httpx.AsyncClient) -> None:
    source_failures: list = []
    try:
        targets = list(params["targets"])
        if params["listUrls"] or params["pageUrls"]:
            found, source_failures = await collect_source_targets(params, client, log=Actor.log.info)
            targets += found
        if params["datasetId"]:
            try:
                targets += await _dataset_targets(params)
            except InputError:
                raise
            except Exception as exc:
                raise InputError(f"Could not read dataset '{params['datasetId']}': {exc}")
        if not targets:
            first = source_failures[0]["error"] if source_failures else ""
            raise InputError("No file URLs found. Check urls, listUrls, pageUrls, or datasetId and urlFields."
                             + (f" {first}" if first else ""))
    except InputError as exc:
        for rec in source_failures:
            await Actor.push_data(rec)
        await Actor.fail(status_message=str(exc))
        return

    store = await Actor.open_key_value_store()
    zip_path, zf, zip_bytes, zip_full, manifest = None, None, 0, False, []
    if params["createZip"]:
        fd, zip_path = tempfile.mkstemp(suffix=".zip")
        os.close(fd)
        zf = zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True)
    zip_cap = params["zipMaxMb"] * 1024 * 1024

    stored, total_bytes, not_charged = 0, 0, 0
    for rec in source_failures:  # listas ou páginas que não abriram: sem cobrança
        not_charged += 1
        await Actor.push_data(rec)
    records = download_all(targets, params, client, log=Actor.log.info)
    try:
        async for rec in records:
            content = rec.pop("content", None)
            blocks = rec.pop("blocks", 0)
            if rec["status"] != "downloaded" or content is None:
                not_charged += 1
                await Actor.push_data(rec)
                continue
            await store.set_value(rec["key"], content, content_type=rec["contentType"]
                                  or "application/octet-stream")
            rec["fileUrl"] = await store.get_public_url(rec["key"])
            if zf is not None:
                if not zip_full and zip_bytes + len(content) <= zip_cap:
                    zf.writestr(rec["key"], content)
                    zip_bytes += len(content)
                    manifest.append({k: rec[k] for k in ("key", "url", "contentType", "sizeBytes",
                                                          "sha256", "sourceItem", "sourceUrl")})
                elif not zip_full:
                    zip_full = True
                    Actor.log.warning(f"ZIP reached zipMaxMb ({params['zipMaxMb']} MB); further files are "
                                      "stored only as separate records.")
            result = await Actor.push_data(rec, charged_event_name=FILE_EVENT)
            stored += 1
            total_bytes += len(content)
            stop = _limit_hit(result)
            if blocks > 1 and not stop:
                extra = await Actor.charge(EXTRA_EVENT, count=blocks - 1)
                stop = getattr(extra, "event_charge_limit_reached", False) is True
            if stop:
                Actor.log.info("Your maximum charge for this run was reached; stopping.")
                break
    finally:
        await records.aclose()

    zip_url = None
    if zf is not None:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1))
        zf.close()
        if manifest:
            with open(zip_path, "rb") as fh:
                await store.set_value("files.zip", fh.read(), content_type="application/zip")
            zip_url = await store.get_public_url("files.zip")
        os.remove(zip_path)

    summary = {"filesStored": stored, "bytesStored": total_bytes, "notCharged": not_charged,
               "zipUrl": zip_url, "zipFiles": len(manifest) if zf is not None else None}
    await store.set_value("RUN_SUMMARY", summary)
    msg = (f"{stored} files stored ({total_bytes / 1048576:.1f} MB), "
           f"{not_charged} skipped or failed (not charged).")
    if zip_url:
        msg += f" ZIP with {len(manifest)} files: key files.zip."
    await Actor.set_status_message(msg)

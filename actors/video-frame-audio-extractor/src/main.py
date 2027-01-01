"""Entrada na Apify: lê o input, processa os vídeos, grava frames e áudio e cobra.

Cobrança por vídeo processado ('video-processed', inclui download e metadados), por
frame entregue ('frame-extracted') e por minuto iniciado de áudio entregue
('audio-minute'). Falhas, repetidos, links de plataformas e páginas HTML vão para o
dataset com o motivo e não são cobrados.
"""
import httpx
from apify import Actor

from .core import InputError, ffmpeg_available, process_all, validate_input

VIDEO_EVENT = "video-processed"
FRAME_EVENT = "frame-extracted"
AUDIO_EVENT = "audio-minute"


def _limit_hit(result) -> bool:
    hit = getattr(result, "event_charge_limit_reached", False)
    return hit is True or (isinstance(hit, dict) and any(hit.values()))


async def main() -> None:
    async with Actor:
        raw = await Actor.get_input() or {}
        try:
            params = validate_input(raw)
        except InputError as exc:
            await Actor.fail(status_message=str(exc))
            return
        if not ffmpeg_available():
            await Actor.fail(status_message="FFmpeg is missing in this build; nothing was charged.")
            return
        store = await Actor.open_key_value_store()
        videos, frames, minutes, failed = 0, 0, 0, 0
        async with httpx.AsyncClient(timeout=params["requestTimeoutSecs"], trust_env=False,
                                     limits=httpx.Limits(max_connections=params["maxConcurrency"] * 2)) as client:
            records = process_all(params, client, log=Actor.log.info)
            try:
                async for rec in records:
                    outputs = rec.pop("outputs", [])
                    if rec["status"] != "processed":
                        failed += 1
                        await Actor.push_data(rec)  # sem cobrança
                        continue
                    for key, data, ctype in outputs:
                        await store.set_value(key, data, content_type=ctype)
                    for f in rec["frames"]:
                        f["url"] = await store.get_public_url(f["key"])
                    if rec.get("audio"):
                        rec["audio"]["url"] = await store.get_public_url(rec["audio"]["key"])
                    result = await Actor.push_data(rec, charged_event_name=VIDEO_EVENT)
                    videos += 1
                    stop = _limit_hit(result)
                    if rec["framesExtracted"] and not stop:
                        stop = _limit_hit(await Actor.charge(FRAME_EVENT, count=rec["framesExtracted"]))
                        frames += rec["framesExtracted"]
                    if rec["audioMinutesBilled"] and not stop:
                        stop = _limit_hit(await Actor.charge(AUDIO_EVENT, count=rec["audioMinutesBilled"]))
                        minutes += rec["audioMinutesBilled"]
                    if stop:
                        Actor.log.info("Your maximum charge for this run was reached; stopping.")
                        break
            finally:
                await records.aclose()
        summary = {"videosProcessed": videos, "framesExtracted": frames, "audioMinutes": minutes,
                   "notCharged": failed}
        await store.set_value("RUN_SUMMARY", summary)
        await Actor.set_status_message(f"{videos} videos processed: {frames} frames, {minutes} audio minutes; "
                                       f"{failed} failed or skipped (not charged).")

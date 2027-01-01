"""Núcleo do Video Frame & Audio Extractor (sem dependência da Apify, testável offline).

Recebe URLs de arquivos de vídeo (MP4, WebM, MOV, MKV...) informadas pelo usuário,
baixa cada arquivo para o disco com limite de tamanho, lê os metadados com ffprobe
e, com FFmpeg, extrai frames (N frames espalhados, um a cada X segundos ou em
instantes exatos) e, se pedido, a faixa de áudio (MP3, M4A, WAV ou FLAC).
Quem grava no key-value store e cobra é o main.py.

Regras:
- Só arquivos de mídia diretos. Links de YouTube, TikTok, Instagram, Facebook, X,
  Vimeo e afins são recusados sem cobrança: baixar dessas plataformas vai contra
  os termos delas.
- Bloqueia endereços internos (loopback, rede privada, link-local, metadados de
  nuvem) em toda URL, inclusive nos redirecionamentos.
- Falhas (download, página HTML, arquivo sem vídeo, acima dos limites, repetido)
  vão para o dataset com o motivo e não são cobradas.
"""
import asyncio
import hashlib
import ipaddress
import json
import math
import os
import re
import shutil
import socket
import tempfile
import time
from typing import Any, AsyncIterator, Awaitable, Callable, Optional
from urllib.parse import unquote, urljoin, urlparse

REDIRECT_STATUSES = {301, 302, 303, 307, 308}
RETRY_STATUSES = {408, 425, 429, 500, 502, 503, 504}
MAX_REDIRECTS = 10
HARD_MAX_FILE_MB = 2000
DEFAULT_USER_AGENT = "Mozilla/5.0 (compatible; VideoFrameAudioExtractor/1.0; +https://apify.com)"
FRAME_MODES = ("count", "interval", "timestamps", "none")
FRAME_FORMATS = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}
AUDIO_FORMATS = {
    "mp3": ("audio/mpeg", ["-c:a", "libmp3lame"]),
    "m4a": ("audio/mp4", ["-c:a", "aac"]),
    "wav": ("audio/wav", ["-c:a", "pcm_s16le"]),
    "flac": ("audio/flac", ["-c:a", "flac"]),
}
LOSSY_AUDIO = {"mp3", "m4a"}
# Plataformas cujo conteúdo não é um arquivo direto e cujos termos proíbem baixar.
PLATFORM_HOSTS = ("youtube.com", "youtu.be", "youtube-nocookie.com", "tiktok.com", "instagram.com",
                  "facebook.com", "fb.watch", "fb.com", "x.com", "twitter.com", "vimeo.com",
                  "dailymotion.com", "twitch.tv", "reddit.com", "v.redd.it", "snapchat.com",
                  "linkedin.com", "pinterest.com", "bilibili.com", "douyin.com", "kuaishou.com",
                  "threads.net", "rumble.com", "netflix.com", "spotify.com", "soundcloud.com")
Resolver = Callable[[str], Awaitable[list]]
Runner = Callable[[list, float], Awaitable[tuple]]


class InputError(ValueError):
    pass


class Rejected(Exception):
    """Falha definitiva para esta URL (sem nova tentativa, sem cobrança)."""


class BlockedAddress(Rejected):
    pass


# ---------------------------------------------------------------- input

def _bounded_int(raw: dict, key: str, default: int, lo: int, hi: int) -> int:
    value = raw.get(key, default)
    if value is None or value == "":
        return default
    try:
        value = int(value)
    except (TypeError, ValueError):
        raise InputError(f"{key} must be a whole number between {lo} and {hi}")
    if not lo <= value <= hi:
        raise InputError(f"{key} must be between {lo} and {hi}")
    return value


def _bounded_float(raw: dict, key: str, default: float, lo: float, hi: float) -> float:
    value = raw.get(key, default)
    if value is None or value == "":
        return default
    try:
        value = float(value)
    except (TypeError, ValueError):
        raise InputError(f"{key} must be a number between {lo} and {hi}")
    if not math.isfinite(value) or not lo <= value <= hi:
        raise InputError(f"{key} must be between {lo} and {hi}")
    return value


def parse_timestamp(value: Any) -> float:
    """Aceita 12, 12.5, "12.5", "1:05", "01:02:03.250". Devolve segundos."""
    if isinstance(value, bool):
        raise InputError(f"Invalid timestamp: {value!r}")
    if isinstance(value, (int, float)):
        secs = float(value)
    else:
        text = str(value).strip()
        if not re.fullmatch(r"\d+(\.\d+)?|(\d+:){1,2}\d{1,2}(\.\d+)?", text):
            raise InputError(f"Invalid timestamp: {value!r} (use seconds like 12.5 or hh:mm:ss like 01:02:03)")
        parts = [float(p) for p in text.split(":")]
        if len(parts) > 1 and any(p >= 60 for p in parts[1:]):
            raise InputError(f"Invalid timestamp: {value!r} (minutes and seconds must be below 60)")
        secs = 0.0
        for p in parts:
            secs = secs * 60 + p
    if not math.isfinite(secs) or secs < 0:
        raise InputError(f"Invalid timestamp: {value!r}")
    return secs


def normalize_url(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get("url")
    url = str(value or "").strip()
    if not url:
        return ""
    if "://" not in url:
        url = "https://" + url
    return url


def platform_of(url: str) -> Optional[str]:
    host = (urlparse(url).hostname or "").lower().rstrip(".")
    for p in PLATFORM_HOSTS:
        if host == p or host.endswith("." + p):
            return p
    return None


def validate_input(raw: dict) -> dict:
    raw = raw or {}
    urls_raw = raw.get("videoUrls", raw.get("urls")) or []
    if isinstance(urls_raw, str):
        urls_raw = [u for u in re.split(r"[\s,]+", urls_raw) if u]
    if not isinstance(urls_raw, list):
        raise InputError("videoUrls must be a list of video file URLs")
    urls = [u for u in (normalize_url(v) for v in urls_raw) if u]
    if not urls:
        raise InputError("Add at least one video file URL to videoUrls (for example https://example.com/clip.mp4)")

    mode = str(raw.get("frameMode") or "count").lower()
    if mode not in FRAME_MODES:
        raise InputError(f"frameMode must be one of: {', '.join(FRAME_MODES)}")
    timestamps = []
    if mode == "timestamps":
        ts_raw = raw.get("timestamps") or []
        if isinstance(ts_raw, (str, int, float)):
            ts_raw = [t for t in re.split(r"[\s,;]+", str(ts_raw)) if t]
        timestamps = sorted({round(parse_timestamp(t), 3) for t in ts_raw})
        if not timestamps:
            raise InputError("frameMode 'timestamps' needs at least one value in timestamps (e.g. 5, 00:01:30)")

    fmt = str(raw.get("frameFormat") or "jpg").lower().replace("jpeg", "jpg")
    if fmt not in FRAME_FORMATS:
        raise InputError(f"frameFormat must be one of: {', '.join(FRAME_FORMATS)}")
    audio_fmt = str(raw.get("audioFormat") or "mp3").lower()
    if audio_fmt not in AUDIO_FORMATS:
        raise InputError(f"audioFormat must be one of: {', '.join(AUDIO_FORMATS)}")
    extract_audio = bool(raw.get("extractAudio", False))

    width = _bounded_int(raw, "frameWidth", 0, 0, 3840)
    if 0 < width < 16:
        raise InputError("frameWidth must be 0 (original size) or between 16 and 3840")

    params = {
        "urls": urls,
        "frameMode": mode,
        "frameCount": _bounded_int(raw, "frameCount", 10, 1, 1000),
        "intervalSecs": _bounded_float(raw, "intervalSecs", 10.0, 0.1, 3600.0),
        "timestamps": timestamps,
        "maxFramesPerVideo": _bounded_int(raw, "maxFramesPerVideo", 100, 1, 1000),
        "frameFormat": fmt,
        "frameWidth": width,
        "extractAudio": extract_audio,
        "audioFormat": audio_fmt,
        "audioBitrateKbps": _bounded_int(raw, "audioBitrateKbps", 128, 32, 320),
        "clipStartSecs": parse_timestamp(raw.get("clipStartSecs") or 0),
        "clipDurationSecs": parse_timestamp(raw.get("clipDurationSecs") or 0),
        "maxFileSizeMb": _bounded_int(raw, "maxFileSizeMb", 500, 1, HARD_MAX_FILE_MB),
        "maxDurationMins": _bounded_int(raw, "maxDurationMins", 180, 1, 600),
        "maxResults": _bounded_int(raw, "maxResults", 100, 1, 10000),
        "maxConcurrency": _bounded_int(raw, "maxConcurrency", 2, 1, 4),
        "requestTimeoutSecs": _bounded_int(raw, "requestTimeoutSecs", 120, 10, 900),
        "maxRetries": _bounded_int(raw, "maxRetries", 2, 0, 5),
    }
    if mode == "none" and not extract_audio:
        params["metadataOnly"] = True
    else:
        params["metadataOnly"] = False
    return params


# ---------------------------------------------------------------- plano de frames

def clip_window(duration: float, params: dict) -> tuple:
    """Janela [início, fim) em segundos dentro do vídeo, a partir de clipStart/clipDuration."""
    start = min(params["clipStartSecs"], duration)
    end = duration
    if params["clipDurationSecs"] > 0:
        end = min(duration, start + params["clipDurationSecs"])
    return start, end


def plan_frames(duration: Optional[float], params: dict) -> list:
    """Instantes (segundos) dos frames a extrair, já limitados a maxFramesPerVideo."""
    mode, cap = params["frameMode"], params["maxFramesPerVideo"]
    if mode == "none":
        return []
    if mode == "timestamps":
        ts = params["timestamps"]
        if duration is not None:
            ts = [t for t in ts if t < duration]
        return ts[:cap]
    if not duration or duration <= 0:
        return [0.0] if mode == "count" else []
    start, end = clip_window(duration, params)
    span = end - start
    if span <= 0:
        return []
    if mode == "interval":
        step = params["intervalSecs"]
        n = min(cap, int(math.floor((span - 1e-6) / step)) + 1)
        return [round(start + i * step, 3) for i in range(n)]
    n = min(cap, params["frameCount"])
    # Centro de n fatias iguais: evita o primeiro frame preto e o último cortado.
    return [round(start + span * (i + 0.5) / n, 3) for i in range(n)]


def billed_audio_minutes(seconds: float) -> int:
    """Minutos iniciados de áudio entregue (mínimo 1)."""
    return max(1, math.ceil(max(0.0, seconds) / 60 - 1e-9))


# ---------------------------------------------------------------- ffprobe / ffmpeg

def _num(value: Any) -> Optional[float]:
    try:
        v = float(value)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def _fps(rate: Any) -> Optional[float]:
    if not rate or rate in ("0/0", "0"):
        return None
    try:
        if "/" in str(rate):
            a, b = str(rate).split("/", 1)
            return round(float(a) / float(b), 3) if float(b) else None
        return round(float(rate), 3)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def parse_probe(data: dict) -> dict:
    """Metadados úteis da saída JSON do ffprobe."""
    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not (s.get("disposition") or {}).get("attached_pic")), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    duration = _num(fmt.get("duration"))
    if duration is None:
        durs = [_num(s.get("duration")) for s in streams]
        durs = [d for d in durs if d]
        duration = max(durs) if durs else None
    rotation = None
    if video:
        for side in video.get("side_data_list") or []:
            if "rotation" in side:
                rotation = _num(side.get("rotation"))
        if rotation is None and (video.get("tags") or {}).get("rotate"):
            rotation = _num(video["tags"]["rotate"])
    bitrate = _num(fmt.get("bit_rate"))
    return {
        "durationSecs": round(duration, 3) if duration is not None else None,
        "container": (fmt.get("format_name") or None),
        "bitrateKbps": round(bitrate / 1000) if bitrate else None,
        "hasVideo": video is not None,
        "videoCodec": video.get("codec_name") if video else None,
        "width": video.get("width") if video else None,
        "height": video.get("height") if video else None,
        "fps": _fps(video.get("avg_frame_rate") or video.get("r_frame_rate")) if video else None,
        "rotation": rotation,
        "hasAudio": audio is not None,
        "audioCodec": audio.get("codec_name") if audio else None,
        "audioSampleRate": int(audio["sample_rate"]) if audio and str(audio.get("sample_rate", "")).isdigit() else None,
        "audioChannels": audio.get("channels") if audio else None,
    }


def probe_cmd(path: str) -> list:
    return ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path]


def frame_cmd(src: str, t: float, out: str, fmt: str, width: int) -> list:
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
           "-ss", f"{t:.3f}", "-i", src, "-map", "0:v:0", "-frames:v", "1", "-an", "-sn"]
    if width:
        cmd += ["-vf", f"scale={width}:-2"]
    if fmt == "jpg":
        cmd += ["-q:v", "3"]
    elif fmt == "webp":
        cmd += ["-c:v", "libwebp", "-quality", "85"]
    return cmd + [out]


def audio_cmd(src: str, out: str, fmt: str, start: float, duration: float, bitrate_kbps: int) -> list:
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
    if start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", src]
    if duration > 0:
        cmd += ["-t", f"{duration:.3f}"]
    cmd += ["-map", "0:a:0", "-vn", "-sn"] + AUDIO_FORMATS[fmt][1]
    if fmt in LOSSY_AUDIO:
        cmd += ["-b:a", f"{bitrate_kbps}k"]
    return cmd + [out]


async def run_subprocess(cmd: list, timeout: float) -> tuple:
    proc = await asyncio.create_subprocess_exec(*cmd, stdin=asyncio.subprocess.DEVNULL,
                                                stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return -9, b"", b"timed out"
    return proc.returncode, out, err


def ffmpeg_available() -> bool:
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


# ---------------------------------------------------------------- rede

def is_public_ip(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return addr.is_global and not addr.is_multicast


async def system_resolver(host: str) -> list:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return sorted({i[4][0] for i in infos})


async def ensure_public(url: str, resolver: Resolver) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise Rejected(f"Only http and https URLs are supported (got {parsed.scheme or 'none'})")
    host = parsed.hostname or ""
    if not host:
        raise Rejected("URL has no host")
    try:
        ips = [str(ipaddress.ip_address(host))]
    except ValueError:
        if host.lower() == "localhost" or host.lower().endswith((".localhost", ".internal", ".local")):
            raise BlockedAddress(f"{host} is an internal address")
        try:
            ips = await resolver(host)
        except socket.gaierror as exc:
            raise ConnectionError(f"DNS lookup failed for {host} ({exc.strerror or exc})")
    if not ips:
        raise ConnectionError(f"DNS lookup returned no address for {host}")
    bad = [ip for ip in ips if not is_public_ip(ip)]
    if bad:
        raise BlockedAddress(f"{host} resolves to a private or reserved address ({bad[0]})")


def is_html(content_type: str, head: bytes) -> bool:
    if "html" in (content_type or "").lower():
        return True
    start = head[:512].lstrip().lower()
    return start.startswith((b"<!doctype html", b"<html", b"<head", b"<body"))


def file_name_of(url: str) -> str:
    name = unquote(os.path.basename(urlparse(url).path)) or "video"
    return re.sub(r"[^\w.\-]+", "_", name)[:120] or "video"


class _Retryable(Exception):
    pass


async def download_to_file(url: str, client: Any, params: dict, resolver: Resolver, dest: str) -> dict:
    """Baixa para dest com limite de tamanho, conferindo cada redirecionamento."""
    cap = params["maxFileSizeMb"] * 1024 * 1024
    headers = {"User-Agent": DEFAULT_USER_AGENT, "Accept": "video/*,audio/*,*/*;q=0.8"}
    started = time.monotonic()
    for _ in range(MAX_REDIRECTS + 1):
        await ensure_public(url, resolver)
        if platform_of(url):
            raise Rejected(f"Redirected to {platform_of(url)}, which is a platform page, not a video file")
        async with client.stream("GET", url, headers=headers, follow_redirects=False) as resp:
            status = resp.status_code
            location = resp.headers.get("location")
            if status in REDIRECT_STATUSES and location:
                url = urljoin(str(resp.url), location)
                continue
            if status in RETRY_STATUSES:
                raise _Retryable(f"HTTP {status}")
            if not 200 <= status < 300:
                raise Rejected(f"HTTP {status}")
            ctype = (resp.headers.get("content-type") or "").split(";")[0].strip()
            length = resp.headers.get("content-length")
            if length and length.isdigit() and int(length) > cap:
                raise Rejected(f"File is {int(length) / 1048576:.1f} MB, above maxFileSizeMb "
                               f"({params['maxFileSizeMb']} MB)")
            size, sha, first = 0, hashlib.sha256(), True
            with open(dest, "wb") as fh:
                async for chunk in resp.aiter_bytes():
                    if first and chunk:
                        first = False
                        if is_html(ctype, chunk):
                            raise Rejected("The URL returned a web page (HTML), not a video file. Use the direct "
                                           "link to the .mp4/.webm/.mov file")
                    size += len(chunk)
                    if size > cap:
                        raise Rejected(f"File is larger than maxFileSizeMb ({params['maxFileSizeMb']} MB)")
                    sha.update(chunk)
                    fh.write(chunk)
            if size == 0:
                raise Rejected("The URL returned an empty file")
            return {"finalUrl": str(resp.url), "contentType": ctype or None, "sizeBytes": size,
                    "sha256": sha.hexdigest(), "downloadMs": int((time.monotonic() - started) * 1000)}
    raise Rejected(f"More than {MAX_REDIRECTS} redirects")


# ---------------------------------------------------------------- processamento

def _base_record(url: str, index: int) -> dict:
    return {"index": index, "url": url, "status": None, "fileName": file_name_of(url), "error": None}


def _fail(rec: dict, status: str, message: str) -> dict:
    rec.update({"status": status, "error": message, "framesExtracted": 0, "frames": [], "audio": None,
                "audioMinutesBilled": 0})
    return rec


def _short(text: Any, n: int = 300) -> str:
    s = " ".join(str(text).split())
    return s if len(s) <= n else s[: n - 1] + "…"


async def process_video(url: str, index: int, client: Any, params: dict, workdir: str,
                        resolver: Resolver = system_resolver, runner: Runner = run_subprocess,
                        sleep: Callable = asyncio.sleep) -> dict:
    """Um registro por vídeo; outputs em rec['outputs'] = [(chave, bytes, content-type)]."""
    rec = _base_record(url, index)
    platform = platform_of(url)
    if platform:
        return _fail(rec, "unsupported_url", f"{platform} links are platform pages, not video files. This Actor "
                                             "only processes direct video file URLs (.mp4, .webm, .mov...)")
    src = os.path.join(workdir, f"in-{index}")
    try:
        attempt = 0
        while True:
            try:
                info = await download_to_file(url, client, params, resolver, src)
                break
            except (Rejected, InputError):
                raise
            except Exception as exc:  # rede, timeout, 5xx/429
                attempt += 1
                if attempt > params["maxRetries"]:
                    raise ConnectionError(_short(exc) or type(exc).__name__)
                await sleep(min(2 ** attempt, 10))
    except BlockedAddress as exc:
        return _fail(rec, "blocked", str(exc))
    except Rejected as exc:
        return _fail(rec, "rejected", str(exc))
    except Exception as exc:
        return _fail(rec, "download_failed", _short(exc) or type(exc).__name__)
    rec.update({k: info[k] for k in ("finalUrl", "contentType", "sizeBytes", "sha256")})
    timeout = max(60.0, params["requestTimeoutSecs"] * 2.0)

    rc, out, err = await runner(probe_cmd(src), timeout)
    try:
        meta = parse_probe(json.loads(out or b"{}")) if rc == 0 else None
    except (ValueError, TypeError):
        meta = None
    if not meta or (not meta["hasVideo"] and not meta["hasAudio"]):
        return _fail(rec, "not_media", "The file is not a readable video or audio file"
                     + (f" ({_short(err.decode('utf-8', 'ignore'), 160)})" if err else ""))
    rec.update(meta)
    duration = meta["durationSecs"]
    if duration and duration > params["maxDurationMins"] * 60:
        return _fail(rec, "too_long", f"Video is {duration / 60:.1f} min long, above maxDurationMins "
                                      f"({params['maxDurationMins']} min)")

    outputs, frames, notes = [], [], []
    wants_frames = params["frameMode"] != "none"
    if wants_frames and not meta["hasVideo"]:
        notes.append("No video stream: frames skipped")
    elif wants_frames:
        fmt = params["frameFormat"]
        for n, t in enumerate(plan_frames(duration, params), start=1):
            out_path = os.path.join(workdir, f"f-{index}-{n}.{fmt}")
            rc, _, err = await runner(frame_cmd(src, t, out_path, fmt, params["frameWidth"]), timeout)
            if rc != 0 or not os.path.exists(out_path) or os.path.getsize(out_path) == 0:
                continue  # instante além do último frame decodificável: sem cobrança
            with open(out_path, "rb") as fh:
                data = fh.read()
            os.remove(out_path)
            key = f"video-{index:04d}-frame-{n:04d}-{int(round(t * 1000)):09d}ms.{fmt}"
            outputs.append((key, data, FRAME_FORMATS[fmt]))
            frames.append({"timeSecs": t, "key": key, "sizeBytes": len(data)})
        if not frames:
            notes.append("No frame could be decoded at the requested times")

    audio = None
    if params["extractAudio"] and not meta["hasAudio"]:
        notes.append("No audio stream: audio skipped")
    elif params["extractAudio"]:
        start = params["clipStartSecs"]
        if duration is not None:
            start, _ = clip_window(duration, params)
        afmt = params["audioFormat"]
        out_path = os.path.join(workdir, f"a-{index}.{afmt}")
        budget = max(timeout, (duration or 600.0) * 2)
        rc, _, err = await runner(audio_cmd(src, out_path, afmt, start, params["clipDurationSecs"],
                                            params["audioBitrateKbps"]), budget)
        if rc == 0 and os.path.exists(out_path) and os.path.getsize(out_path) > 0:
            prc, pout, _ = await runner(probe_cmd(out_path), timeout)
            try:
                secs = parse_probe(json.loads(pout or b"{}"))["durationSecs"] if prc == 0 else None
            except (ValueError, TypeError):
                secs = None
            if secs is None:  # sem leitura da saída: cobra pela janela pedida
                end = duration if duration is not None else start + params["clipDurationSecs"]
                if params["clipDurationSecs"] > 0 and duration is not None:
                    end = min(duration, start + params["clipDurationSecs"])
                secs = max(0.0, end - start)
            with open(out_path, "rb") as fh:
                data = fh.read()
            os.remove(out_path)
            key = f"video-{index:04d}-audio.{afmt}"
            outputs.append((key, data, AUDIO_FORMATS[afmt][0]))
            audio = {"key": key, "format": afmt, "durationSecs": round(secs, 3), "sizeBytes": len(data)}
        else:
            notes.append("Audio extraction failed"
                         + (f": {_short(err.decode('utf-8', 'ignore'), 160)}" if err else ""))

    if not params["metadataOnly"] and not outputs:
        return _fail(rec, "no_output", "; ".join(notes) or "Nothing could be extracted")
    rec.update({
        "status": "processed",
        "framesExtracted": len(frames),
        "frames": frames,
        "audio": audio,
        "audioMinutesBilled": billed_audio_minutes(audio["durationSecs"]) if audio else 0,
        "notes": "; ".join(notes) or None,
        "outputs": outputs,
    })
    return rec


async def process_all(params: dict, client: Any, log: Callable = print,
                      resolver: Resolver = system_resolver, runner: Runner = run_subprocess,
                      sleep: Callable = asyncio.sleep) -> AsyncIterator[dict]:
    """Processa os vídeos com concorrência limitada e entrega os registros na ordem da entrada."""
    seen, jobs = set(), []
    for url in params["urls"]:
        if len(jobs) >= params["maxResults"]:
            log(f"maxResults ({params['maxResults']}) reached; remaining URLs ignored.")
            break
        jobs.append((url, url in seen))
        seen.add(url)
    sem = asyncio.Semaphore(params["maxConcurrency"])
    workdir = tempfile.mkdtemp(prefix="vfa-")

    async def one(i: int, url: str, dup: bool) -> dict:
        if dup:
            return _fail(_base_record(url, i), "duplicate", "Same URL already processed in this run")
        async with sem:
            sub = tempfile.mkdtemp(dir=workdir)
            try:
                return await process_video(url, i, client, params, sub, resolver, runner, sleep)
            finally:
                shutil.rmtree(sub, ignore_errors=True)

    window = params["maxConcurrency"] + 1  # limita quantos resultados ficam na memória
    pending: list = []
    it = iter(enumerate(jobs, start=1))
    try:
        while True:
            while len(pending) < window:
                nxt = next(it, None)
                if nxt is None:
                    break
                i, (u, d) = nxt
                pending.append(asyncio.ensure_future(one(i, u, d)))
            if not pending:
                break
            yield await pending.pop(0)
    finally:
        for t in pending:
            t.cancel()
        shutil.rmtree(workdir, ignore_errors=True)

import asyncio
import json
import os
import subprocess
import tempfile

import pytest

from src.core import (InputError, audio_cmd, billed_audio_minutes, clip_window, ensure_public,
                      ffmpeg_available, frame_cmd, parse_probe, parse_timestamp, plan_frames,
                      platform_of, process_all, process_video, validate_input)

needs_ffmpeg = pytest.mark.skipif(not ffmpeg_available(), reason="ffmpeg/ffprobe not installed")


async def public_resolver(host):
    return ["93.184.216.34"]


async def no_sleep(_):
    return None


def run(coro):
    return asyncio.run(coro)


# ------------------------------------------------------------ cliente HTTP falso

class FakeResponse:
    def __init__(self, url, status=200, body=b"", headers=None, chunk=65536):
        self.url, self.status_code, self._body = url, status, body
        self.headers = {k.lower(): v for k, v in (headers or {}).items()}
        self._chunk = chunk

    async def aiter_bytes(self):
        for i in range(0, len(self._body), self._chunk):
            yield self._body[i:i + self._chunk]


class FakeStream:
    def __init__(self, resp):
        self.resp = resp

    async def __aenter__(self):
        if isinstance(self.resp, Exception):
            raise self.resp
        return self.resp

    async def __aexit__(self, *a):
        return False


class FakeClient:
    """routes: url -> (status, body, headers) ou uma lista delas (uma por chamada) ou exceção."""

    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def stream(self, method, url, headers=None, follow_redirects=False):
        self.calls.append(url)
        r = self.routes.get(url, (404, b"", {}))
        if isinstance(r, list):
            r = r.pop(0) if len(r) > 1 else r[0]
        if isinstance(r, Exception):
            return FakeStream(r)
        status, body, hdrs = r
        return FakeStream(FakeResponse(url, status, body, hdrs))


# ------------------------------------------------------------ mídia de teste

def _ffmpeg(args):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"] + args, check=True)


@pytest.fixture(scope="session")
def media():
    if not ffmpeg_available():
        pytest.skip("ffmpeg/ffprobe not installed")
    d = tempfile.mkdtemp()
    video = os.path.join(d, "clip.mp4")
    _ffmpeg(["-f", "lavfi", "-i", "testsrc=size=320x240:rate=25:duration=6",
             "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", video])
    silent = os.path.join(d, "silent.webm")
    _ffmpeg(["-f", "lavfi", "-i", "testsrc=size=160x120:rate=10:duration=3", "-c:v", "libvpx", "-b:v", "200k",
             silent])
    audio = os.path.join(d, "tone.mp3")
    _ffmpeg(["-f", "lavfi", "-i", "sine=frequency=220:duration=75", "-c:a", "libmp3lame", audio])
    out = {}
    for name, path in (("video", video), ("silent", silent), ("audio", audio)):
        with open(path, "rb") as fh:
            out[name] = fh.read()
    return out


def params_for(**over):
    base = {"videoUrls": ["https://cdn.example.com/clip.mp4"], "maxRetries": 0}
    base.update(over)
    return validate_input(base)


def process(client, **over):
    p = params_for(**over)

    async def go():
        return [r async for r in process_all(p, client, log=lambda *_: None, resolver=public_resolver,
                                             sleep=no_sleep)]
    return run(go())


# ------------------------------------------------------------ input

def test_requires_urls():
    with pytest.raises(InputError):
        validate_input({})
    with pytest.raises(InputError):
        validate_input({"videoUrls": ["  "]})


def test_defaults_and_url_normalization():
    p = validate_input({"videoUrls": ["cdn.example.com/a.mp4", {"url": "https://x.org/b.webm"}]})
    assert p["urls"] == ["https://cdn.example.com/a.mp4", "https://x.org/b.webm"]
    assert p["frameMode"] == "count" and p["frameCount"] == 10 and p["frameFormat"] == "jpg"
    assert p["maxResults"] == 100 and p["extractAudio"] is False and p["metadataOnly"] is False


def test_string_urls_split():
    p = validate_input({"urls": "https://a.com/1.mp4, https://a.com/2.mp4\nhttps://a.com/3.mp4"})
    assert len(p["urls"]) == 3


@pytest.mark.parametrize("field,value", [("frameMode", "random"), ("frameFormat", "gif"), ("audioFormat", "ogg"),
                                         ("frameCount", 0), ("maxResults", 0), ("intervalSecs", 0),
                                         ("frameWidth", 8), ("maxFileSizeMb", 5000), ("maxConcurrency", 9)])
def test_invalid_values(field, value):
    with pytest.raises(InputError):
        validate_input({"videoUrls": ["https://a.com/x.mp4"], field: value})


def test_timestamps_mode_needs_values_and_parses():
    with pytest.raises(InputError):
        validate_input({"videoUrls": ["https://a.com/x.mp4"], "frameMode": "timestamps"})
    p = validate_input({"videoUrls": ["https://a.com/x.mp4"], "frameMode": "timestamps",
                        "timestamps": ["00:01:30", "5", 2.5, "5"]})
    assert p["timestamps"] == [2.5, 5.0, 90.0]


def test_metadata_only_flag():
    assert validate_input({"videoUrls": ["https://a.com/x.mp4"], "frameMode": "none"})["metadataOnly"] is True
    assert validate_input({"videoUrls": ["https://a.com/x.mp4"], "frameMode": "none",
                           "extractAudio": True})["metadataOnly"] is False


@pytest.mark.parametrize("value,expected", [(12, 12.0), ("12.5", 12.5), ("1:05", 65.0), ("01:02:03.5", 3723.5)])
def test_parse_timestamp(value, expected):
    assert parse_timestamp(value) == expected


@pytest.mark.parametrize("value", ["abc", "-3", "1:75", True, "1:2:3:4"])
def test_parse_timestamp_invalid(value):
    with pytest.raises(InputError):
        parse_timestamp(value)


@pytest.mark.parametrize("url,platform", [("https://www.youtube.com/watch?v=x", "youtube.com"),
                                          ("https://youtu.be/x", "youtu.be"),
                                          ("https://m.tiktok.com/@a/video/1", "tiktok.com"),
                                          ("https://vimeo.com/123", "vimeo.com"),
                                          ("https://cdn.example.com/a.mp4", None),
                                          ("https://notyoutube.com/a.mp4", None)])
def test_platform_detection(url, platform):
    assert platform_of(url) == platform


# ------------------------------------------------------------ plano de frames

def test_plan_count_centres_slices():
    p = params_for(frameCount=4)
    assert plan_frames(8.0, p) == [1.0, 3.0, 5.0, 7.0]


def test_plan_interval_and_cap():
    p = params_for(frameMode="interval", intervalSecs=2, maxFramesPerVideo=100)
    assert plan_frames(7.0, p) == [0.0, 2.0, 4.0, 6.0]
    p = params_for(frameMode="interval", intervalSecs=1, maxFramesPerVideo=3)
    assert plan_frames(60.0, p) == [0.0, 1.0, 2.0]


def test_plan_interval_exact_end_not_included():
    p = params_for(frameMode="interval", intervalSecs=2)
    assert plan_frames(6.0, p) == [0.0, 2.0, 4.0]


def test_plan_timestamps_past_end_dropped():
    p = params_for(frameMode="timestamps", timestamps=[1, 4, 30])
    assert plan_frames(10.0, p) == [1.0, 4.0]


def test_plan_clip_window():
    p = params_for(frameCount=2, clipStartSecs=10, clipDurationSecs=4)
    assert clip_window(100.0, p) == (10, 14)
    assert plan_frames(100.0, p) == [11.0, 13.0]
    p = params_for(clipStartSecs=200)
    assert plan_frames(100.0, p) == []


def test_plan_unknown_duration():
    assert plan_frames(None, params_for()) == [0.0]
    assert plan_frames(None, params_for(frameMode="interval")) == []
    assert plan_frames(None, params_for(frameMode="none")) == []


@pytest.mark.parametrize("secs,minutes", [(0, 1), (1, 1), (60, 1), (60.5, 2), (75, 2), (3600, 60)])
def test_billed_audio_minutes(secs, minutes):
    assert billed_audio_minutes(secs) == minutes


# ------------------------------------------------------------ comandos e ffprobe

def test_frame_cmd_seeks_before_input_and_scales():
    cmd = frame_cmd("/in.mp4", 12.5, "/out.jpg", "jpg", 640)
    assert cmd.index("-ss") < cmd.index("-i")
    assert "scale=640:-2" in cmd and cmd[-1] == "/out.jpg" and "-q:v" in cmd
    assert "-vf" not in frame_cmd("/in.mp4", 0, "/o.png", "png", 0)


def test_audio_cmd_bitrate_only_for_lossy():
    mp3 = audio_cmd("/in.mp4", "/o.mp3", "mp3", 5, 10, 192)
    assert "192k" in mp3 and "libmp3lame" in mp3 and "-t" in mp3 and "-ss" in mp3
    wav = audio_cmd("/in.mp4", "/o.wav", "wav", 0, 0, 192)
    assert "-b:a" not in wav and "-t" not in wav and "-ss" not in wav


def test_parse_probe_fields():
    data = {"format": {"duration": "6.02", "format_name": "mov,mp4", "bit_rate": "350000"},
            "streams": [{"codec_type": "video", "codec_name": "h264", "width": 320, "height": 240,
                         "avg_frame_rate": "25/1", "side_data_list": [{"rotation": -90}]},
                        {"codec_type": "audio", "codec_name": "aac", "sample_rate": "44100", "channels": 1}]}
    m = parse_probe(data)
    assert m["durationSecs"] == 6.02 and m["fps"] == 25.0 and m["bitrateKbps"] == 350
    assert m["videoCodec"] == "h264" and m["rotation"] == -90 and m["audioSampleRate"] == 44100


def test_parse_probe_cover_art_is_not_video():
    m = parse_probe({"format": {"duration": "10"}, "streams": [
        {"codec_type": "video", "codec_name": "mjpeg", "disposition": {"attached_pic": 1}},
        {"codec_type": "audio", "codec_name": "mp3"}]})
    assert m["hasVideo"] is False and m["hasAudio"] is True


# ------------------------------------------------------------ rede

def test_ensure_public_blocks_private():
    async def private(host):
        return ["10.0.0.5"]
    for url, resolver in (("http://127.0.0.1/a.mp4", public_resolver), ("http://localhost/a.mp4", public_resolver),
                          ("http://169.254.169.254/latest", public_resolver), ("https://evil.test/a.mp4", private)):
        with pytest.raises(Exception) as exc:
            run(ensure_public(url, resolver))
        assert "private" in str(exc.value) or "internal" in str(exc.value) or "reserved" in str(exc.value)


def test_platform_url_not_downloaded():
    client = FakeClient({})
    recs = process(client, videoUrls=["https://www.youtube.com/watch?v=abc"])
    assert recs[0]["status"] == "unsupported_url" and client.calls == []


def test_html_page_rejected():
    client = FakeClient({"https://cdn.example.com/clip.mp4": (200, b"<!DOCTYPE html><html></html>",
                                                              {"content-type": "text/html"})})
    rec = process(client)[0]
    assert rec["status"] == "rejected" and "HTML" in rec["error"]


def test_size_limit_by_header_and_stream():
    big = {"content-length": str(3 * 1024 * 1024)}
    client = FakeClient({"https://cdn.example.com/clip.mp4": (200, b"x" * 10, big)})
    assert process(client, maxFileSizeMb=1)[0]["status"] == "rejected"
    client = FakeClient({"https://cdn.example.com/clip.mp4": (200, b"\0" * (2 * 1024 * 1024), {})})
    assert "larger" in process(client, maxFileSizeMb=1)[0]["error"]


def test_redirect_to_private_blocked():
    client = FakeClient({"https://cdn.example.com/clip.mp4": (302, b"", {"location": "http://127.0.0.1/x.mp4"})})
    assert process(client)[0]["status"] == "blocked"


def test_redirect_to_platform_rejected():
    client = FakeClient({"https://cdn.example.com/clip.mp4": (302, b"", {"location": "https://youtu.be/x"})})
    rec = process(client)[0]
    assert rec["status"] == "rejected" and "platform" in rec["error"]


def test_retry_then_fail_is_free():
    client = FakeClient({"https://cdn.example.com/clip.mp4": [(503, b"", {})]})
    rec = process(client, maxRetries=2)[0]
    assert rec["status"] == "download_failed" and len(client.calls) == 3
    assert rec["framesExtracted"] == 0 and rec["audioMinutesBilled"] == 0


def test_not_media_file():
    if not ffmpeg_available():
        pytest.skip("ffmpeg not installed")
    client = FakeClient({"https://cdn.example.com/clip.mp4": (200, b"%PDF-1.4 not a video" * 50, {})})
    assert process(client)[0]["status"] == "not_media"


def test_duplicates_not_processed_twice():
    client = FakeClient({})
    recs = process(client, videoUrls=["https://cdn.example.com/a.mp4", "https://cdn.example.com/a.mp4"])
    assert [r["status"] for r in recs] == ["rejected", "duplicate"]
    assert client.calls == ["https://cdn.example.com/a.mp4"]


def test_max_results_caps_urls():
    client = FakeClient({})
    recs = process(client, videoUrls=[f"https://cdn.example.com/{i}.mp4" for i in range(5)], maxResults=2)
    assert len(recs) == 2


# ------------------------------------------------------------ ponta a ponta com FFmpeg real

@needs_ffmpeg
def test_frames_count_mode_real(media):
    client = FakeClient({"https://cdn.example.com/clip.mp4": (200, media["video"], {"content-type": "video/mp4"})})
    rec = process(client, frameCount=3)[0]
    assert rec["status"] == "processed", rec["error"]
    assert rec["framesExtracted"] == 3 and [f["timeSecs"] for f in rec["frames"]] == [1.0, 3.0, 5.0]
    assert rec["width"] == 320 and rec["height"] == 240 and rec["videoCodec"] == "h264" and rec["hasAudio"]
    key, data, ctype = rec["outputs"][0]
    assert data[:3] == b"\xff\xd8\xff" and ctype == "image/jpeg" and key.startswith("video-0001-frame-0001")
    assert rec["audio"] is None and rec["audioMinutesBilled"] == 0 and len(rec["sha256"]) == 64


@needs_ffmpeg
def test_frames_resized_png_and_past_end_skipped(media):
    client = FakeClient({"https://cdn.example.com/clip.mp4": (200, media["video"], {})})
    rec = process(client, frameMode="timestamps", timestamps=["0:02", 4, 50], frameFormat="png", frameWidth=160)[0]
    assert rec["framesExtracted"] == 2
    data = rec["outputs"][0][1]
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    width = int.from_bytes(data[16:20], "big")
    assert width == 160


@needs_ffmpeg
def test_audio_extraction_real_and_billing(media):
    client = FakeClient({"https://cdn.example.com/clip.mp4": (200, media["video"], {})})
    rec = process(client, frameMode="none", extractAudio=True)[0]
    assert rec["status"] == "processed" and rec["framesExtracted"] == 0
    assert rec["audio"]["format"] == "mp3" and 5.5 <= rec["audio"]["durationSecs"] <= 6.5
    assert rec["audioMinutesBilled"] == 1
    assert rec["outputs"][0][2] == "audio/mpeg"


@needs_ffmpeg
def test_audio_clip_window_and_minutes(media):
    client = FakeClient({"https://cdn.example.com/tone.mp3": (200, media["audio"], {})})
    rec = process(client, videoUrls=["https://cdn.example.com/tone.mp3"], frameMode="none", extractAudio=True,
                  audioFormat="wav")[0]
    assert rec["hasVideo"] is False and rec["audioMinutesBilled"] == 2
    rec = process(client, videoUrls=["https://cdn.example.com/tone.mp3"], frameMode="none", extractAudio=True,
                  clipStartSecs=10, clipDurationSecs=30)[0]
    assert 29 <= rec["audio"]["durationSecs"] <= 31 and rec["audioMinutesBilled"] == 1


@needs_ffmpeg
def test_audio_only_file_with_frames_requested_is_free(media):
    client = FakeClient({"https://cdn.example.com/tone.mp3": (200, media["audio"], {})})
    rec = process(client, videoUrls=["https://cdn.example.com/tone.mp3"])[0]
    assert rec["status"] == "no_output" and "No video stream" in rec["error"]


@needs_ffmpeg
def test_silent_video_audio_skipped_frames_kept(media):
    client = FakeClient({"https://cdn.example.com/s.webm": (200, media["silent"], {})})
    rec = process(client, videoUrls=["https://cdn.example.com/s.webm"], frameCount=2, extractAudio=True)[0]
    assert rec["status"] == "processed" and rec["framesExtracted"] == 2 and rec["audio"] is None
    assert "No audio stream" in rec["notes"] and rec["audioMinutesBilled"] == 0


@needs_ffmpeg
def test_metadata_only(media):
    client = FakeClient({"https://cdn.example.com/clip.mp4": (200, media["video"], {})})
    rec = process(client, frameMode="none")[0]
    assert rec["status"] == "processed" and rec["outputs"] == [] and 5.9 <= rec["durationSecs"] <= 6.1
    assert rec["fps"] == 25.0


@needs_ffmpeg
def test_too_long_is_free(media):
    client = FakeClient({"https://cdn.example.com/tone.mp3": (200, media["audio"], {})})
    rec = process(client, videoUrls=["https://cdn.example.com/tone.mp3"], frameMode="none", extractAudio=True,
                  maxDurationMins=1)[0]
    assert rec["status"] == "too_long"


@needs_ffmpeg
def test_order_kept_with_concurrency(media):
    routes = {f"https://cdn.example.com/{i}.mp4": (200, media["video"], {}) for i in range(4)}
    routes["https://cdn.example.com/1.mp4"] = (404, b"", {})
    client = FakeClient(routes)
    recs = process(client, videoUrls=list(routes), frameCount=1, maxConcurrency=3)
    assert [r["index"] for r in recs] == [1, 2, 3, 4]
    assert [r["status"] for r in recs] == ["processed", "rejected", "processed", "processed"]
    assert json.dumps([{k: v for k, v in r.items() if k != "outputs"} for r in recs])

# Video Frame & Audio Extractor - MP4 URLs to Images & MP3

Video frame extractor and audio extractor for Apify: paste direct links to video files (MP4, WebM, MOV, MKV, AVI, M4V) and get still frames as JPG, PNG or WebP (N frames evenly spaced, one every X seconds, or at exact timestamps), the audio track as MP3, M4A, WAV or FLAC, and the video metadata (duration, resolution, frame rate, codecs, bitrate), each with a public download link. It runs FFmpeg on Apify, costs **$0.50 per 1,000 frames plus $0.002 per video**, and broken links, web pages, oversized files and files without a readable video are free.

## What it does

- **Three ways to pick frames**: `count` takes N frames spread evenly over the video (taken at the centre of equal slices, so you don't get a black first frame); `interval` takes one frame every N seconds; `timestamps` takes a frame at each moment you list, in seconds (`12.5`) or `hh:mm:ss` (`00:01:30`).
- **Clip window**: limit `count` and `interval` frames and the audio to part of the video with `clipStartSecs` and `clipDurationSecs`.
- **Resize for AI**: set `frameWidth` (e.g. 512 or 1280) to get frames ready for vision models, keeping the aspect ratio.
- **Audio track**: turn on `extractAudio` to save MP4 to MP3 (or M4A, WAV, FLAC) for speech-to-text, podcasts or archiving.
- **Metadata**: duration, width, height, fps, rotation, video and audio codecs, sample rate, channels, container, bitrate, file size and SHA-256 for every file, at no extra event cost.
- **Public links**: every frame and audio file is saved to the run's key-value store with a direct link in the dataset row of its video.
- **Only pay for output**: moments past the end of the video, silent videos (no audio to extract) and audio files (no frames to take) are not charged for the missing part.
- **Safe by default**: links to private, loopback, link-local and cloud metadata addresses are refused, including after redirects; web pages are detected and skipped.

## Use cases

- Thumbnails and contact sheets for a video library or CMS.
- Frames for AI vision models (GPT, Claude, Gemini) or for labeling and training data, one every few seconds.
- Frames at exact moments listed in a spreadsheet, for QA of ads or product videos.
- MP3 or WAV audio from recorded meetings, webinars or lectures you host, before sending it to a speech-to-text service.
- Quick metadata audit of a batch of video files (length, resolution, codecs) before publishing.

## How to use it

1. Paste direct video file links into **videoUrls** (the link must download the file itself, such as `https://cdn.example.com/clip.mp4`).
2. Pick the **frameMode** and its setting (**frameCount**, **intervalSecs** or **timestamps**), the **frameFormat** and optionally **frameWidth**. Turn on **extractAudio** if you need the audio track.
3. Click **Start**. Each dataset row is one video with its metadata, a `frames` list (time, key and link of each image) and an `audio` object with its link. Export as JSON, CSV or Excel, or read it through the Apify API.

## Input

| Field | Default | Description |
| --- | --- | --- |
| `videoUrls` | — | Direct links to video or audio files. |
| `frameMode` | `count` | `count`, `interval`, `timestamps` or `none`. |
| `frameCount` | 10 | Frames per video in `count` mode (1 to 1,000). |
| `intervalSecs` | 10 | Seconds between frames in `interval` mode (0.1 to 3,600). |
| `timestamps` | — | Moments for `timestamps` mode, e.g. `5`, `12.5`, `00:01:30`. |
| `maxFramesPerVideo` | 100 | Upper limit of frames per video in any mode. |
| `frameFormat` | `jpg` | `jpg`, `png` or `webp`. |
| `frameWidth` | 0 | Resize to this width in pixels; 0 keeps the original. |
| `extractAudio` | false | Also save the audio track. |
| `audioFormat` | `mp3` | `mp3`, `m4a`, `wav` or `flac`. |
| `audioBitrateKbps` | 128 | Bitrate for MP3 and M4A (32 to 320). |
| `clipStartSecs` | 0 | Use the video from this second. |
| `clipDurationSecs` | 0 | Use this many seconds; 0 means until the end. |
| `maxFileSizeMb` | 500 | Larger files are skipped for free (up to 2,000). |
| `maxDurationMins` | 180 | Longer videos are skipped for free (up to 600). |
| `maxResults` | 100 | Maximum videos processed in the run. |
| `maxConcurrency` | 2 | Videos processed in parallel (1 to 4). |
| `requestTimeoutSecs` | 120 | Network timeout for each download. |
| `maxRetries` | 2 | Extra attempts after network errors, HTTP 429 or 5xx. |

Example:

```json
{
  "videoUrls": ["https://cdn.example.com/product-demo.mp4"],
  "frameMode": "interval",
  "intervalSecs": 5,
  "frameWidth": 1280,
  "extractAudio": true,
  "audioFormat": "mp3"
}
```

## Output

One dataset row per video:

```json
{
  "index": 1,
  "url": "https://cdn.example.com/product-demo.mp4",
  "status": "processed",
  "fileName": "product-demo.mp4",
  "sizeBytes": 5242880,
  "sha256": "9f2c...",
  "durationSecs": 30.03,
  "width": 1920,
  "height": 1080,
  "fps": 30.0,
  "videoCodec": "h264",
  "audioCodec": "aac",
  "hasAudio": true,
  "framesExtracted": 6,
  "frames": [
    {"timeSecs": 0.0, "key": "video-0001-frame-0001-000000000ms.jpg", "sizeBytes": 91234, "url": "https://api.apify.com/v2/key-value-stores/.../records/video-0001-frame-0001-000000000ms.jpg"}
  ],
  "audio": {"key": "video-0001-audio.mp3", "format": "mp3", "durationSecs": 30.03, "sizeBytes": 480512, "url": "https://api.apify.com/v2/key-value-stores/.../records/video-0001-audio.mp3"},
  "audioMinutesBilled": 1,
  "error": null
}
```

Rows that could not be processed have a `status` such as `rejected`, `blocked`, `download_failed`, `not_media`, `too_long`, `no_output`, `unsupported_url` or `duplicate`, plus an `error` message, and are not charged. The key-value store also has a `RUN_SUMMARY` record with the totals.

## Pricing

Pay per event, no start fee:

| Event | Price |
| --- | --- |
| Video processed (download, metadata, storage of its outputs) | $0.002 per video |
| Frame extracted | $0.0005 per frame ($0.50 per 1,000) |
| Audio extracted | $0.002 per started minute of audio delivered |

Examples: 100 videos with 10 frames each cost $0.70. One video with a single thumbnail costs $0.0025. A 12-minute recording converted to MP3 costs $0.002 + 12 × $0.002 = $0.026. Metadata only (`frameMode: none`, no audio) costs $0.002 per video. Failed, skipped and repeated files cost nothing. You can set a maximum charge per run in the Apify Console, and the run stops when it is reached.

## Data source and legal

The Actor only downloads the files at the URLs you provide, with one HTTP GET per file, and processes them with FFmpeg inside the run. It does not log in, does not use proxies and does not bypass any protection. Links to YouTube, TikTok, Instagram, Facebook, X, Vimeo and other video platforms are refused, because those are platform pages and their terms do not allow downloading. Use it only for files you own or have the right to process. Author and title tags embedded in the file are not returned.

## Limits

- Direct file URLs only; streaming playlists (HLS `.m3u8`, DASH `.mpd`) and platform pages are not supported.
- No video conversion or compression in this version: the outputs are still images, the audio track and metadata.
- Files up to 2,000 MB and 600 minutes; the default limits are 500 MB and 180 minutes. Very large files need more run memory and take longer to download.
- Frames are taken from the first video stream; the audio from the first audio stream.
- Timestamps are accurate to the decoded frame nearest to the requested moment.

## FAQ

**Can I use a YouTube or TikTok link?** No. Those links are pages of platforms whose terms forbid downloading, so they are refused without charge. Use the direct link to a file you host or are allowed to use.

**How do I get one frame per second?** Set `frameMode` to `interval` and `intervalSecs` to 1, and raise `maxFramesPerVideo` if the video is longer than 100 seconds.

**Why is a frame missing?** Moments after the end of the video are skipped and not charged. The row lists only the frames that were saved.

**Can I get audio from an MP3 or WAV file?** Yes. Audio files work with `extractAudio` to convert between formats or cut a clip; set `frameMode` to `none` because there are no frames to take.

**Where are the files?** In the run's key-value store. Each frame and audio file has a public link in the dataset row, so you can pass it to the next step of a Make, n8n or Zapier flow.

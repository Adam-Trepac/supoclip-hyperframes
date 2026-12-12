"""Shared helpers for the studio engine: transcripts, range maths, ffprobe.

The range maths matches SupoClip's renderer (`backend/src/media/ffmpeg.py`
`output_offsets_for_ranges`, `backend/src/media/timeline.py`), so caption word
timings line up with the audio after cuts. It is copied here (a few lines)
instead of imported, because importing SupoClip's media package pulls in the
whole transcription stack.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

CROSSFADE_MAX_SECONDS = 0.15
MIN_RANGE_SECONDS = 0.05
REPAIRED_WORD_SECONDS = 0.12


def transcript_path(video: Path) -> Path:
    return video.with_suffix(".transcript_cache.json")


def load_words(video: Path, path: Path | None = None) -> list[dict]:
    """Words of a transcript cache (SupoClip's, or an imported one), in seconds: [{text, start, end, speaker}]."""
    path = path or transcript_path(video)
    if not path.exists():
        raise FileNotFoundError(
            f"No transcript for {video.name} yet. Run a SupoClip task on it, import your own transcript "
            "(studio_import_transcript) or transcribe it (studio_transcribe)."
        )
    data = json.loads(path.read_text(encoding="utf-8"))
    words = []
    for w in data.get("words") or []:
        s, e = float(w["start"]), float(w["end"])
        # SupoClip stores milliseconds; very old caches stored seconds
        if s > 10000 or e > 10000 or isinstance(w["start"], int):
            s, e = s / 1000.0, e / 1000.0
        words.append({"text": str(w.get("text", "")).strip(), "start": s, "end": e, "speaker": w.get("speaker")})
    # zero-length ASR words get a short slot (never into the next word)
    for i, w in enumerate(words):
        if w["end"] <= w["start"]:
            nxt = words[i + 1]["start"] if i + 1 < len(words) else w["start"] + REPAIRED_WORD_SECONDS
            w["end"] = max(w["start"] + 0.01, min(w["start"] + REPAIRED_WORD_SECONDS, nxt))
    return [w for w in words if w["text"]]


def normalize_ranges(ranges) -> list[tuple[float, float]]:
    out = []
    for a, b in ranges or []:
        a, b = float(a), float(b)
        if b - a > MIN_RANGE_SECONDS:
            out.append((a, b))
    return out


def crossfade_for(ranges) -> float:
    ranges = normalize_ranges(ranges)
    if len(ranges) < 2:
        return 0.0
    if any(ranges[i + 1][0] < ranges[i][0] for i in range(len(ranges) - 1)):
        return 0.0
    durations = [b - a for a, b in ranges]
    if min(durations) < 0.45:
        return 0.0
    fade = min(CROSSFADE_MAX_SECONDS, min(durations) * 0.5)
    return fade if fade >= 0.06 else 0.0


def output_offsets(ranges) -> list[float]:
    ranges = normalize_ranges(ranges)
    fade = crossfade_for(ranges)
    offsets, cursor = [], 0.0
    for i, (a, b) in enumerate(ranges):
        if i:
            cursor -= fade
        offsets.append(cursor)
        cursor += b - a
    return offsets


def words_for_ranges(words: list[dict], ranges, offsets) -> list[dict]:
    """Project source word timings onto the output timeline."""
    out = []
    for (a, b), off in zip(normalize_ranges(ranges), offsets):
        for w in words:
            s, e = max(w["start"], a), min(w["end"], b)
            if e <= s:
                continue
            out.append({"text": w["text"], "start": round(off + s - a, 3), "end": round(off + e - a, 3)})
    return out


def probe(video: Path) -> dict:
    """Width, height, fps and duration of a video (ffprobe)."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=width,height,r_frame_rate:format=duration", "-of", "json", str(video)],
        capture_output=True, text=True, check=True,
    ).stdout
    data = json.loads(out)
    st = data["streams"][0]
    num, den = (st.get("r_frame_rate") or "30/1").split("/")
    fps = float(num) / float(den or 1) if float(den or 1) else 30.0
    return {
        "width": int(st["width"]), "height": int(st["height"]),
        "fps": round(fps, 3), "duration": float(data.get("format", {}).get("duration") or 0),
    }


def bit_depth(video: Path) -> int:
    """Bits per colour sample of a video's first stream (8 for yuv420p, 10 for yuv422p10le, ...)."""
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=pix_fmt,bits_per_raw_sample", "-of", "json", str(video)],
                         capture_output=True, text=True).stdout
    try:
        st = json.loads(out)["streams"][0]
    except (ValueError, KeyError, IndexError):
        return 8
    raw = str(st.get("bits_per_raw_sample") or "")
    if raw.isdigit() and int(raw) > 8:
        return int(raw)
    m = re.search(r"p(9|10|12|14|16)(le|be)?$", st.get("pix_fmt", ""))
    return int(m.group(1)) if m else 8


def even(n: float) -> int:
    n = int(round(n))
    return n - (n % 2)

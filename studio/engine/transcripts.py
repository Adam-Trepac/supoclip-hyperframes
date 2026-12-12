"""Bring your own transcript, or transcribe a video for the studio directly.

`import_transcript` reads a subtitle or transcript file and returns SupoClip's transcript-cache
format (word timings in ms), so neither SupoClip nor the studio needs a speech-to-text API:

- **JSON with word timings** (best): SupoClip's own cache, an AssemblyAI export (`words`, ms),
  Whisper/WhisperX/faster-whisper output (`segments[].words[]`, seconds), or a plain list of
  `{text|word, start, end}`. Seconds vs milliseconds is detected.
- **SRT / VTT subtitles**: cue timings only, so each cue's words are spread over the cue by
  their length. Captions still land on the right line; single words can be a little early or late.

`assemblyai_transcribe` sends a video to AssemblyAI (for already-edited videos that skip SupoClip).
"""
from __future__ import annotations

import json
import re
import time
import urllib.request
from pathlib import Path

VERSION = 2


def _ms(v: float, in_ms: bool) -> int:
    return int(round(float(v) if in_ms else float(v) * 1000))


def _cache(words: list[dict], utterances: list[dict], language: str | None, approximate: bool) -> dict:
    words = [w for w in words if str(w["text"]).strip()]
    words.sort(key=lambda w: w["start"])
    return {"version": VERSION, "words": words, "utterances": utterances,
            "text": " ".join(w["text"] for w in words), "language_code": language,
            "source": "imported-approximate" if approximate else "imported"}


def _word(text, start_ms, end_ms, speaker=None) -> dict:
    return {"text": str(text).strip(), "start": int(start_ms), "end": int(max(end_ms, start_ms + 10)),
            "confidence": 1.0, "speaker": speaker}


# ----------------------------------------------------------------------------- subtitles

_TS = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})")


def _ts(s: str) -> int:
    m = _TS.search(s)
    if not m:
        raise ValueError(f"bad timestamp: {s}")
    h, mi, se, frac = m.groups()
    return ((int(h or 0) * 60 + int(mi)) * 60 + int(se)) * 1000 + int(frac.ljust(3, "0")[:3])


def _cues(text: str) -> list[tuple[int, int, str]]:
    cues = []
    blocks = re.split(r"\n\s*\n", text.replace("\r\n", "\n").replace("\r", "\n"))
    for b in blocks:
        lines = [l for l in b.strip().split("\n") if l.strip()]
        for i, l in enumerate(lines):
            if "-->" in l:
                a, z = l.split("-->", 1)
                body = " ".join(lines[i + 1:])
                body = re.sub(r"<[^>]+>", "", body)            # <i>, <c.color>, <00:01.000>
                body = re.sub(r"\{\\[^}]*\}", "", body)         # {\an8}
                body = re.sub(r"^\s*-\s*", "", body).strip()
                if body:
                    cues.append((_ts(a), _ts(z.split()[0] if z.split() else z), body))
                break
    return cues


def _spread(cues) -> tuple[list[dict], list[dict]]:
    words, utts = [], []
    for start, end, body in cues:
        toks = body.split()
        if not toks or end <= start:
            continue
        weights = [len(t) + 2 for t in toks]
        total, t0, ws = sum(weights), start, []
        for tok, w in zip(toks, weights):
            d = (end - start) * w / total
            ws.append(_word(tok, t0, t0 + d * 0.92))
            t0 += d
        words += ws
        utts.append({"text": body, "start": start, "end": end, "speaker": None, "words": ws})
    return words, utts


# ----------------------------------------------------------------------------- json


def _from_json(data, duration_s: float | None) -> tuple[list[dict], list[dict], str | None]:
    lang = data.get("language_code") or data.get("language") if isinstance(data, dict) else None
    raw_words, utts_raw = [], []
    if isinstance(data, dict) and isinstance(data.get("words"), list) and data["words"]:
        raw_words = data["words"]
        utts_raw = data.get("utterances") or []
    elif isinstance(data, dict) and isinstance(data.get("segments"), list):
        for seg in data["segments"]:
            ws = seg.get("words") or []
            raw_words += ws
            utts_raw.append(seg)
    elif isinstance(data, list):
        raw_words = data
    if not raw_words:
        raise ValueError("no word timings found in this JSON (expected `words` or `segments[].words`)")

    def val(w, *keys):
        for k in keys:
            if k in w and w[k] is not None:
                return w[k]
        return None

    ends = [float(val(w, "end", "end_time", "stop") or 0) for w in raw_words]
    # milliseconds when values are integers, or larger than the video (or any plausible video) in seconds
    max_end = max(ends) if ends else 0
    in_ms = all(isinstance(val(w, "end", "end_time", "stop"), int) for w in raw_words) and max_end > 1000 \
        or (duration_s and max_end > duration_s * 5) or max_end > 86400
    words = []
    for w in raw_words:
        s, e = val(w, "start", "start_time"), val(w, "end", "end_time", "stop")
        txt = val(w, "text", "word", "punctuated_word")
        if s is None or e is None or txt is None:
            continue  # WhisperX leaves numbers it could not align without times
        words.append(_word(txt, _ms(s, in_ms), _ms(e, in_ms), val(w, "speaker")))
    utts = []
    for u in utts_raw:
        if "start" in u and "end" in u and u.get("text"):
            utts.append({"text": str(u["text"]).strip(), "start": _ms(u["start"], in_ms), "end": _ms(u["end"], in_ms),
                         "speaker": u.get("speaker"), "words": []})
    return words, utts, lang


def import_transcript(path: Path, duration_s: float | None = None, language: str | None = None) -> dict:
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    suffix = path.suffix.lower()
    if suffix in (".srt", ".vtt") or "-->" in text[:2000]:
        cues = _cues(text)
        if not cues:
            raise ValueError("no subtitle cues found")
        words, utts = _spread(cues)
        return _cache(words, utts, language, approximate=True)
    if suffix == ".json" or text.lstrip()[:1] in "[{":
        words, utts, lang = _from_json(json.loads(text), duration_s)
        return _cache(words, utts, language or lang, approximate=False)
    raise ValueError("unsupported transcript: use .srt, .vtt or a .json with word timings. A plain text "
                     "transcript has no timings; transcribe instead (AssemblyAI, or TRANSCRIPTION_PROVIDER=whisper "
                     "for local transcription without an API).")


# ----------------------------------------------------------------------------- AssemblyAI


def assemblyai_transcribe(video: Path, api_key: str, language: str | None = None, log=print) -> dict:
    """Upload a video to AssemblyAI and return the transcript-cache format."""
    base = "https://api.assemblyai.com/v2"
    hdr = {"authorization": api_key}

    def call(url, data=None, headers=None, method=None):
        req = urllib.request.Request(url, data=data, headers={**hdr, **(headers or {})}, method=method)
        with urllib.request.urlopen(req, timeout=600) as r:
            return json.loads(r.read())

    log(f"uploading {video.name} to AssemblyAI")
    with video.open("rb") as f:
        req = urllib.request.Request(f"{base}/upload", data=f, headers={**hdr, "content-type": "application/octet-stream",
                                                                       "content-length": str(video.stat().st_size)},
                                     method="POST")
        with urllib.request.urlopen(req, timeout=3600) as r:
            upload_url = json.loads(r.read())["upload_url"]
    body = {"audio_url": upload_url, "speaker_labels": True, "punctuate": True, "format_text": True,
            "speech_models": ["universal-3-5-pro", "universal-2"]}  # same models as SupoClip
    if language:
        body["language_code"] = language
    else:
        body["language_detection"] = True
    job = call(f"{base}/transcript", json.dumps(body).encode(), {"content-type": "application/json"}, "POST")
    log("transcribing")
    while True:
        t = call(f"{base}/transcript/{job['id']}")
        if t["status"] == "completed":
            break
        if t["status"] == "error":
            raise RuntimeError(f"AssemblyAI: {t.get('error')}")
        time.sleep(4)
    words = [_word(w["text"], w["start"], w["end"], w.get("speaker")) for w in t.get("words") or []]
    utts = [{"text": u["text"], "start": u["start"], "end": u["end"], "speaker": u.get("speaker"), "words": []}
            for u in t.get("utterances") or []]
    data = _cache(words, utts, t.get("language_code"), approximate=False)
    data["source"] = "assemblyai"
    return data

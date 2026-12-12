"""SupoClip Studio: motion graphics + subtitles on top of SupoClip, rendered with HyperFrames.

A small HTTP service inside the Docker stack. The MCP server (mcp/) calls it; you normally never
call it yourself. It reads SupoClip's source videos and transcripts from the shared `uploads`
volume (read-only), keeps jobs in /jobs and writes finished files to /output (the repo's
`output/` folder on your computer).

Flow per job: plan (source blocks -> ranges + word timings) -> crop (smooth 9:16 reframe) ->
build (HyperFrames project from a style) -> preview (PNG stills) / render (MP4 + .txt + .jpg).
"""
from __future__ import annotations

import copy
import json
import os
import queue
import re
import shutil
import subprocess
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, urlparse

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from engine.build import build_clip
from engine.crop import Cropper
from engine.media import bit_depth, load_words, probe
from engine.multicam import IsoCropper, inspect as inspect_folder, load_or_label, prepare_source
from engine.plan import plan_clip, plan_whole, transcript_text
from engine.render import finish, snapshot
from engine.transcripts import assemblyai_transcribe, import_transcript

ROOT = Path(__file__).parent
STYLES = Path(os.getenv("STUDIO_STYLES_DIR", ROOT / "styles"))
FONT_DIRS = [Path(p) for p in os.getenv("STUDIO_FONT_DIRS", f"{ROOT / 'fonts'}:/supoclip-fonts").split(":") if p]
ASSET_DIRS = [Path(os.getenv("STUDIO_ASSETS_DIR", ROOT / "assets"))]
UPLOADS = Path(os.getenv("STUDIO_UPLOADS_DIR", "/supoclip-uploads"))
JOBS = Path(os.getenv("STUDIO_JOBS_DIR", "/jobs"))
OUTPUT = Path(os.getenv("STUDIO_OUTPUT_DIR", "/output"))
INBOX = Path(os.getenv("STUDIO_INBOX_DIR", "/inbox"))

app = FastAPI(title="SupoClip Studio", version="1.0.0")

# --------------------------------------------------------------------------- styles


def deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def safe_name(name: str, what: str = "name") -> str:
    n = re.sub(r"[^a-z0-9_-]+", "-", (name or "").strip().lower()).strip("-")[:60]
    if not n:
        raise HTTPException(400, f"invalid {what}: use letters, digits, - and _")
    return n


def load_style(name: str, overrides: dict | None = None) -> dict:
    defaults = json.loads((STYLES / "_defaults.json").read_text(encoding="utf-8"))
    path = STYLES / f"{safe_name(name, 'style')}.json"
    if not path.exists():
        raise HTTPException(404, f"style '{name}' not found; see GET /styles")
    style = deep_merge(defaults, json.loads(path.read_text(encoding="utf-8")))
    return deep_merge(style, overrides or {})


@app.get("/health")
def health() -> dict:
    return {"ok": True, "uploads": UPLOADS.exists(), "styles": len(list(STYLES.glob("*.json"))) - 1}


@app.get("/styles")
def list_styles() -> list[dict]:
    out = []
    for p in sorted(STYLES.glob("*.json")):
        if p.name.startswith("_"):
            continue
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            out.append({"name": p.stem, "description": d.get("description", "")})
        except Exception as exc:  # a broken user style should not hide the others
            out.append({"name": p.stem, "description": f"(unreadable: {exc})"})
    return out


@app.get("/styles/{name}")
def get_style(name: str) -> dict:
    raw = json.loads((STYLES / f"{safe_name(name, 'style')}.json").read_text(encoding="utf-8")) \
        if (STYLES / f"{safe_name(name, 'style')}.json").exists() else None
    if raw is None:
        raise HTTPException(404, f"style '{name}' not found")
    return {"name": name, "file": raw, "resolved": load_style(name)}


class StyleBody(BaseModel):
    style: dict
    base: Optional[str] = Field(None, description="Start from this style and apply `style` on top")


@app.put("/styles/{name}")
def save_style(name: str, body: StyleBody) -> dict:
    n = safe_name(name, "style")
    if n.startswith("_"):
        raise HTTPException(400, "names starting with _ are reserved")
    data = body.style
    if body.base:
        base = json.loads((STYLES / f"{safe_name(body.base, 'style')}.json").read_text(encoding="utf-8"))
        data = deep_merge(base, data)
    data["name"] = n
    resolved = deep_merge(json.loads((STYLES / "_defaults.json").read_text(encoding="utf-8")), data)
    out = resolved["output"]
    if str(out.get("bitDepth", "auto")).lower() not in ("auto", "8", "10"):
        raise HTTPException(400, "output.bitDepth must be \"auto\" (like the source), 8 or 10")
    if str(out.get("codec") or "auto").lower() not in ("auto", "h264", "hevc", "h265", "prores"):
        raise HTTPException(400, "output.codec must be auto, h264, hevc or prores")
    if int(out["width"]) % 2 or int(out["height"]) % 2:
        raise HTTPException(400, "output width and height must be even numbers")
    for key in ("display", "text"):
        f = resolved["fonts"][key]["file"]
        if not any((d / f).is_file() for d in FONT_DIRS):
            raise HTTPException(400, f"font file {f} not found; put .ttf/.otf files in studio/fonts/ "
                                     f"(available: {', '.join(list_fonts()[:40])})")
    (STYLES / f"{n}.json").write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"saved": f"studio/styles/{n}.json", "resolved": resolved}


@app.get("/fonts")
def list_fonts() -> list[str]:
    names = set()
    for d in FONT_DIRS:
        if d.is_dir():
            names.update(p.name for p in d.iterdir() if p.suffix.lower() in (".ttf", ".otf", ".woff2", ".woff"))
    return sorted(names)


# --------------------------------------------------------------------------- sources


def youtube_id(url: str) -> Optional[str]:
    u = urlparse(url)
    host = (u.hostname or "").lower()
    if host.endswith("youtu.be"):
        return u.path.strip("/").split("/")[0] or None
    if "youtube" in host:
        if u.path == "/watch":
            return (parse_qs(u.query).get("v") or [None])[0]
        m = re.match(r"^/(shorts|live|embed)/([\w-]{6,})", u.path)
        if m:
            return m.group(2)
    return None


def resolve_source(url: str) -> Path:
    """Local path of a SupoClip source video, from the task's source URL."""
    if not url:
        raise HTTPException(400, "source_url is required")
    if url.startswith("upload://"):
        name = url.removeprefix("upload://")
        if name.startswith("s3/") or "/" in name or "\\" in name or name.startswith("."):
            raise HTTPException(400, "the studio needs MEDIA_STORAGE=local uploads")
        for p in (UPLOADS / "uploads" / name, UPLOADS / name):
            if p.is_file():
                return p
        raise HTTPException(404, f"upload {name} not found in the uploads volume")
    vid = youtube_id(url)
    if vid:
        d = UPLOADS / "youtube-cache" / re.sub(r"[^\w-]", "", vid)
        manifest = d / "manifest.json"
        if manifest.is_file():
            full = json.loads(manifest.read_text(encoding="utf-8")).get("full")
            if full and (d / full).is_file():
                return d / full
        raise HTTPException(409, "SupoClip only kept parts of this YouTube video. Download the video "
                                 "yourself, put it in inbox/ and use it from there.")
    if url.startswith("inbox://") or not re.match(r"^[a-z]+://", url):
        return inbox_file(url.removeprefix("inbox://"))
    raise HTTPException(400, "the studio works with uploaded videos (upload://...), YouTube links and "
                             "videos in inbox/ (inbox://<file>)")


def inbox_file(rel: str) -> Path:
    p = (INBOX / rel).resolve()
    if not str(p).startswith(str(INBOX.resolve()) + os.sep) or not p.is_file():
        raise HTTPException(404, f"'{rel}' is not a file in the inbox")
    return p


def transcript_store(video: Path) -> Path:
    """Where a video's transcript cache lives: next to SupoClip's uploads, in the studio's own store for
    inbox videos (the inbox stays yours), next to the audio file for YouTube downloads."""
    if str(video).startswith(str(INBOX.resolve())):
        key = safe_name(str(video.relative_to(INBOX.resolve())).replace(os.sep, "-"), "file")
        return JOBS / "_transcripts" / f"{key}.transcript_cache.json"
    own = video.with_suffix(".transcript_cache.json")
    if not own.exists() and "youtube-cache" in video.parts:
        caches = sorted(video.parent.glob("*.transcript_cache.json"))
        if caches:  # SupoClip transcribed the audio file: same timeline
            return caches[0]
    return own


def words_of(video: Path) -> list[dict]:
    return load_words(video, transcript_store(video))


class SourceBody(BaseModel):
    source_url: str


@app.post("/source")
def source_info(body: SourceBody) -> dict:
    p = resolve_source(body.source_url)
    info = probe(p)
    words = words_of(p)
    return {**info, "words": len(words), "transcript_seconds": round(words[-1]["end"], 1) if words else 0}


class TranscriptBody(BaseModel):
    source_url: str
    start: float = 0
    end: float = 600


@app.post("/transcript")
def transcript(body: TranscriptBody) -> dict:
    p = resolve_source(body.source_url)
    if body.end - body.start > 1800:
        raise HTTPException(400, "ask for at most 30 minutes at a time")
    return {"text": transcript_text(words_of(p), body.start, body.end)}


class ContextBody(BaseModel):
    source_url: str
    clip_files: list[str]
    before: float = 20
    after: float = 30


@app.post("/clip-context")
def clip_context(body: ContextBody) -> dict:
    """Transcript around SupoClip's own clip picks: words inside the clip plain, outside in [brackets]."""
    words = words_of(resolve_source(body.source_url))
    out = []
    for name in body.clip_files:
        if "/" in name or "\\" in name or name.startswith("."):
            raise HTTPException(400, f"bad clip file name {name}")
        sm = None
        for d in (UPLOADS / "clips", UPLOADS):
            if (d / name).with_suffix(".source_map.json").is_file():
                sm = (d / name).with_suffix(".source_map.json")
                break
        if not sm:
            out.append({"clip": name, "error": "no source map (clip made before source maps existed?)"})
            continue
        ranges = [(float(r["start"]), float(r["end"])) for r in json.loads(sm.read_text())["source_ranges"]]
        a, b = ranges[0][0] - body.before, ranges[-1][1] + body.after
        out.append({"clip": name, "ranges": [[round(x, 2), round(y, 2)] for x, y in ranges],
                    "text": transcript_text(words, a, b, inside=ranges)})
    return {"clips": out}


# --------------------------------------------------------------------------- own transcripts


class ImportBody(BaseModel):
    file: str = Field(..., description="Transcript file in inbox/: .srt, .vtt or .json with word timings")
    video: str = Field(..., description="upload://... (before its SupoClip task) or a video in inbox/")
    language: Optional[str] = Field(None, description="Language code, e.g. en, sk (optional)")


@app.post("/transcript/import")
def import_transcript_ep(body: ImportBody) -> dict:
    src = resolve_source(body.video)
    tfile = inbox_file(body.file)
    try:
        data = import_transcript(tfile, probe(src)["duration"], body.language)
    except (ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(400, f"could not read {tfile.name}: {exc}")
    dur = probe(src)["duration"]
    last = data["words"][-1]["end"] / 1000 if data["words"] else 0
    store = transcript_store(src)
    store.parent.mkdir(parents=True, exist_ok=True)
    cache = {k: v for k, v in data.items() if k != "source"}
    store.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    if body.video.startswith("upload://"):
        # SupoClip's worker sees this next to the upload and skips its transcription provider
        src.with_suffix(".transcript_import.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    warn = []
    if data["source"] == "imported-approximate":
        warn.append("subtitle file: word timings are spread over each cue (approximate)")
    if dur and last > dur + 2:
        warn.append(f"the transcript runs to {last:.0f}s but the video is {dur:.0f}s long: wrong file?")
    if dur and last < dur * 0.5:
        warn.append(f"the transcript ends at {last:.0f}s of a {dur:.0f}s video")
    return {"words": len(data["words"]), "until_seconds": round(last, 1), "video_seconds": round(dur, 1),
            "timings": data["source"], "warnings": warn,
            "next": ("create the SupoClip task on this upload now: it will use this transcript"
                     if body.video.startswith("upload://") else "create a studio job with this video")}


class TranscribeBody(BaseModel):
    video: str = Field(..., description="A video in inbox/")
    language: Optional[str] = None


@app.post("/transcribe")
def transcribe_ep(body: TranscribeBody) -> dict:
    key = os.getenv("ASSEMBLY_AI_API_KEY", "").strip()
    if not key:
        raise HTTPException(400, "ASSEMBLY_AI_API_KEY is not set; import a transcript file instead")
    src = resolve_source(body.video)
    if not str(src).startswith(str(INBOX.resolve())):
        raise HTTPException(400, "SupoClip transcribes its own uploads; this is for videos in inbox/")
    store = transcript_store(src)
    if store.exists():
        return {"words": len(load_words(src, store)), "cached": True}
    data = assemblyai_transcribe(src, key, body.language or os.getenv("TRANSCRIPTION_LANGUAGE") or None)
    store.parent.mkdir(parents=True, exist_ok=True)
    store.write_text(json.dumps({k: v for k, v in data.items() if k != "source"}, ensure_ascii=False), encoding="utf-8")
    return {"words": len(data["words"]), "language": data.get("language_code"), "cached": False}


# --------------------------------------------------------------------------- multicam folders


def inbox_folder(folder: str) -> Path:
    p = (INBOX / folder).resolve()
    if not str(p).startswith(str(INBOX.resolve()) + os.sep) or not p.is_dir():
        raise HTTPException(404, f"folder '{folder}' not found in the inbox")
    return p


class FolderBody(BaseModel):
    folder: str = Field(..., description="A folder inside inbox/")


@app.get("/inbox")
def list_inbox() -> dict:
    INBOX.mkdir(parents=True, exist_ok=True)
    return {"folders": sorted(p.name for p in INBOX.iterdir() if p.is_dir()),
            "files": sorted(p.name for p in INBOX.iterdir() if p.is_file() and not p.name.startswith("."))}


@app.post("/multicam/inspect")
def multicam_inspect(body: FolderBody) -> dict:
    folder = inbox_folder(body.folder)
    rel = f"_multicam/{safe_name(body.folder, 'folder')}"
    res = inspect_folder(folder, OUTPUT / rel)
    for v in res["videos"]:
        if v.get("strip"):
            v["strip"] = f"{rel}/{v['strip']}"
    return res


class PrepareBody(BaseModel):
    folder: str
    program: str = Field(..., description="The program (live cut) video, relative to the folder")
    audio: str = Field("", description="Microphone file to use instead of the program's own sound")
    name: str = Field(..., description="Name of the MP4 written to inbox/")


@app.post("/multicam/prepare")
def multicam_prepare(body: PrepareBody) -> dict:
    folder = inbox_folder(body.folder)
    out = INBOX / f"{safe_name(body.name, 'name')}.mp4"
    try:
        prepare_source(folder, body.program, body.audio, out)
    except (FileNotFoundError, subprocess.CalledProcessError) as exc:
        raise HTTPException(400, f"could not prepare the source: {exc}")
    return {"file": out.name, "megabytes": round(out.stat().st_size / 1e6, 1),
            "next": "upload it with supoclip_upload_video and run a SupoClip task on it"}


# --------------------------------------------------------------------------- jobs


def job_dir(name: str) -> Path:
    return JOBS / safe_name(name, "job name")


def read_job(name: str) -> dict:
    p = job_dir(name) / "job.json"
    if not p.exists():
        raise HTTPException(404, f"job '{name}' not found")
    return json.loads(p.read_text(encoding="utf-8"))


def write_job(job: dict) -> None:
    d = job_dir(job["name"])
    (d / "src").mkdir(parents=True, exist_ok=True)
    (d / "job.json").write_text(json.dumps(job, indent=2, ensure_ascii=False), encoding="utf-8")


def plan_path(name: str, cid: str) -> Path:
    return job_dir(name) / "src" / f"{cid}.plan.json"


def plan_job_clips(job: dict, only: Optional[set] = None) -> list[dict]:
    src = resolve_source(job["source_url"])
    whole_only = all(c.get("whole") or not c.get("blocks") for c in job["clips"])
    try:
        words = words_of(src)
    except FileNotFoundError:
        if not whole_only:
            raise
        words = []  # an edited video without a transcript: graphics only, no captions
    style = load_style(job["style"], job.get("overrides"))
    max_s = float(style["output"].get("maxSeconds") or 0)
    end_extra = 0.3 + (min(2.0, float(style["endCard"]["duration"])) if style["endCard"]["enabled"] else -0.3)
    summary = []
    for c in job["clips"]:
        if only and c["id"] not in only:
            continue
        if c.get("whole") or not c.get("blocks"):
            plan = plan_whole(words, probe(src)["duration"], c.get("trim"))
        else:
            plan = plan_clip(words, c["blocks"], float(c.get("maxGap", job.get("maxGap", 1.0))))
        pp = plan_path(job["name"], c["id"])
        old = json.loads(pp.read_text()) if pp.exists() else None
        if not old or old["ranges"] != plan["ranges"]:
            (job_dir(job["name"]) / "src" / f"{c['id']}.crop.mp4").unlink(missing_ok=True)
        else:
            plan["cuts"] = old.get("cuts", [])
        pp.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
        warn = None
        if max_s and plan["duration"] + end_extra > max_s:
            warn = f"too long: {plan['duration']}s of speech + end card > {max_s}s; shorten the blocks"
        summary.append({"id": c["id"], "duration": plan["duration"], "ranges": len(plan["ranges"]),
                        "words": " ".join(f"{i}:{w['text']}@{w['start']:.1f}" for i, w in enumerate(plan["words"])),
                        **({"warning": warn} if warn else {})})
    return summary


class JobBody(BaseModel):
    name: str = Field(..., description="Job name: letters, digits, - and _")
    source_url: str = Field(..., description="The SupoClip task's source (upload://... or a YouTube link)")
    task_id: Optional[str] = None
    style: str = "bold-pop"
    overrides: dict = Field(default_factory=dict, description="Style settings for this job only (same shape as a style)")
    layout: Optional[dict] = Field(None, description="Slide/picture-in-picture composite boxes (see engine/crop.py)")
    multicam: Optional[dict] = Field(None, description="Multicam folder in inbox/ (see engine/multicam.py): folder, "
                                                       "program, cams {key: file}, front, slide, detect")
    clips: list[dict]
    extra: dict = Field(default_factory=dict, description="Job-level texts: tags, endTitle, endSubtitle, endPills, sticker, logo")


@app.post("/jobs")
def create_job(body: JobBody) -> dict:
    name = safe_name(body.name, "job name")
    load_style(body.style, body.overrides)  # fail early on a bad style
    ids = [str(c.get("id", "")) for c in body.clips]
    if not body.clips or any(not i for i in ids) or len(set(ids)) != len(ids):
        raise HTTPException(400, "every clip needs a unique id")
    clips = []
    for c in body.clips:
        c = dict(c)
        c["id"] = safe_name(str(c["id"]), "clip id")
        c.setdefault("file", f"{name}-{c['id']}")
        c["file"] = safe_name(c["file"], "file name")
        clips.append(c)
    if body.multicam:
        mc = body.multicam
        if not mc.get("folder") or not mc.get("program") or not mc.get("cams"):
            raise HTTPException(400, "multicam needs folder, program and cams")
        inbox_folder(mc["folder"])
    job = {"name": name, "source_url": body.source_url, "task_id": body.task_id, "style": body.style,
           "overrides": body.overrides, "layout": body.layout, "multicam": body.multicam, "clips": clips, **body.extra,
           "created": time.strftime("%Y-%m-%d %H:%M:%S")}
    write_job(job)
    try:
        summary = plan_job_clips(job)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(400, str(exc))
    return {"job": name, "clips": summary}


@app.get("/jobs")
def list_jobs() -> list[dict]:
    out = []
    for d in sorted(JOBS.glob("*/job.json")):
        j = json.loads(d.read_text(encoding="utf-8"))
        out.append({"name": j["name"], "style": j["style"], "clips": len(j["clips"]), "created": j.get("created"),
                    "status": status_of(j["name"]).get("state", "idle")})
    return out


@app.get("/jobs/{name}")
def get_job(name: str) -> dict:
    job = read_job(name)
    plans = {}
    for c in job["clips"]:
        pp = plan_path(name, c["id"])
        if pp.exists():
            p = json.loads(pp.read_text(encoding="utf-8"))
            plans[c["id"]] = {"duration": p["duration"], "cuts": p.get("cuts"),
                              "cropped": (job_dir(name) / "src" / f"{c['id']}.crop.mp4").exists(),
                              "words": " ".join(f"{i}:{w['text']}@{w['start']:.1f}" for i, w in enumerate(p["words"]))}
    return {"job": job, "plans": plans, "status": status_of(name),
            "style": load_style(job["style"], job.get("overrides"))}


class JobPatch(BaseModel):
    fields: dict = Field(default_factory=dict, description="Job-level fields to set (style, overrides, layout, tags, endTitle, ...)")
    clips: list[dict] = Field(default_factory=list, description="Per clip: id + the fields to change; remove: true drops the clip")


@app.patch("/jobs/{name}")
def patch_job(name: str, body: JobPatch) -> dict:
    job = read_job(name)
    for k, v in body.fields.items():
        if k in ("name", "clips", "created"):
            continue
        if k == "overrides" and isinstance(v, dict):
            job["overrides"] = deep_merge(job.get("overrides") or {}, v)
        else:
            job[k] = v
    load_style(job["style"], job.get("overrides"))
    replan = set()
    by_id = {c["id"]: c for c in job["clips"]}
    for upd in body.clips:
        cid = safe_name(str(upd.get("id", "")), "clip id")
        if upd.get("remove"):
            job["clips"] = [c for c in job["clips"] if c["id"] != cid]
            continue
        c = by_id.get(cid)
        if c is None:
            c = {"id": cid, "file": f"{name}-{cid}"}
            job["clips"].append(c)
            by_id[cid] = c
        for k, v in upd.items():
            if k == "id":
                continue
            c[k] = safe_name(v, "file name") if k == "file" else v
        if "blocks" in upd or "maxGap" in upd:
            replan.add(cid)
        if "speakerOnlyUntil" in upd:
            (job_dir(name) / "src" / f"{cid}.crop.mp4").unlink(missing_ok=True)
    changed = json.dumps(body.fields)
    if any(k in body.fields for k in ("layout", "multicam", "picture")) or any(
            k in changed for k in ("speakerOnlyUntil", "bitDepth", "\"codec\"")):
        for c in job["clips"]:
            (job_dir(name) / "src" / f"{c['id']}.crop.mp4").unlink(missing_ok=True)
    write_job(job)
    summary = plan_job_clips(job, replan) if replan else []
    return {"job": name, "replanned": summary}


# --------------------------------------------------------------------------- background work

WORK: "queue.Queue[tuple[str, str, dict]]" = queue.Queue()
STATUS_LOCK = threading.Lock()


def status_path(name: str) -> Path:
    return job_dir(name) / "status.json"


def status_of(name: str) -> dict:
    p = status_path(name)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"state": "idle"}


def set_status(name: str, **kw) -> None:
    with STATUS_LOCK:
        s = status_of(name)
        log = s.get("log", [])
        if "log" in kw:
            log = (log + [f"{time.strftime('%H:%M:%S')} {kw.pop('log')}"])[-60:]
        s.update(kw, log=log, updated=time.strftime("%Y-%m-%d %H:%M:%S"))
        status_path(name).write_text(json.dumps(s, indent=2, ensure_ascii=False), encoding="utf-8")


BIG_JUMP = 4.0


def scene_cuts(video: Path) -> list[float]:
    p = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(video), "-vf", "select='gt(scene,0.3)',showinfo",
                        "-an", "-f", "null", "-"], capture_output=True, text=True)
    return [round(float(t), 2) for t in re.findall(r"pts_time:([\d.]+)", p.stderr)]


def picture_source(job: dict, src: Path) -> Path:
    """The file the picture is cut from: the job's `picture` (an original in inbox/, e.g. the 10-bit or 4K file
    SupoClip had to shrink) when given, else SupoClip's source. Both must be the same recording."""
    if not job.get("picture"):
        return src
    pic = inbox_file(job["picture"])
    a, b = probe(pic)["duration"], probe(src)["duration"]
    if a and b and abs(a - b) > 1.5:
        raise ValueError(f"picture {pic.name} is {a:.0f}s long but the source is {b:.0f}s: not the same recording")
    return pic


def wants_deep(style: dict, picture: Path) -> bool:
    """Work in more than 8 bits? output.bitDepth: "auto" follows the picture source, 10 always, 8 never;
    a ProRes output is always 10-bit."""
    o = style["output"]
    if str(o.get("codec", "")).lower() == "prores":
        return True
    depth = str(o.get("bitDepth", "auto")).lower()
    if depth == "auto":
        return bit_depth(picture) > 8
    return int(depth) >= 10


def ensure_crop(job: dict, style: dict, clip: dict, log) -> dict:
    name, cid = job["name"], clip["id"]
    plan = json.loads(plan_path(name, cid).read_text(encoding="utf-8"))
    crop = job_dir(name) / "src" / f"{cid}.crop.mp4"
    if crop.exists():
        return plan
    src = resolve_source(job["source_url"])
    picture = picture_source(job, src)
    so = float(clip.get("speakerOnlyUntil", style["crop"].get("speakerOnlyUntil", 0)))
    if job.get("multicam"):
        mc = job["multicam"]
        folder = inbox_folder(mc["folder"])
        front = inbox_folder(mc["folder"]) / mc["cams"][str(mc.get("front") or next(iter(mc["cams"])))]
        deep = wants_deep(style, front)
        log(f"cropping {cid} ({plan['duration']}s, {'10-bit' if deep else '8-bit'})")
        labels = load_or_label(job_dir(name), folder, mc, log)
        cropper = IsoCropper(folder, mc, labels, src, so, log=log, deep=deep)
    else:
        deep = wants_deep(style, picture)
        log(f"cropping {cid} ({plan['duration']}s, {'10-bit' if deep else '8-bit'})")
        cropper = Cropper(picture, job.get("layout"), so, style["crop"].get("follow", "face"), log=log, deep=deep)
    res = cropper.run(plan["ranges"], crop)
    proxy = job_dir(name) / "src" / f"{cid}.proxy.mp4"
    proxy.unlink(missing_ok=True)
    if deep:
        # the browser that draws the graphics only shows 8-bit video: give it a light copy for layout and
        # previews; the final render lays the graphics over the 10-bit crop itself (engine/render.py)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(crop), "-c:v", "libx264", "-crf", "16", "-preset",
                        "veryfast", "-pix_fmt", "yuv420p", "-c:a", "copy", str(proxy)], check=True)
    plan["deep"] = deep
    # cuts for light leaks: camera/layout switches, hard scene changes and joins that skip more than
    # BIG_JUMP seconds of the source (small joins inside one thought stay quiet), at least 0.6 s apart
    rs = plan["ranges"]
    big = [rs[i]["offset"] for i in range(1, len(rs)) if rs[i]["start"] - rs[i - 1]["end"] > BIG_JUMP]
    if plan.get("whole") and not clip.get("autoCuts"):
        cand = []  # an edited video has its own cuts; leaks only where the clip's `cuts` (or autoCuts) asks
    else:
        cand = big + res["layout_switches"] + scene_cuts(crop)
    cuts = []
    for t in sorted(cand):
        if not cuts or t - cuts[-1] > 0.6:
            cuts.append(round(t, 2))
    plan["cuts"] = cuts
    plan_path(name, cid).write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    return plan


def do_work(name: str, action: str, args: dict) -> None:
    job = read_job(name)
    style = load_style(job["style"], job.get("overrides"))
    only = set(args.get("clip_ids") or [])
    clips = [c for c in job["clips"] if not only or c["id"] in only]
    log = lambda m: set_status(name, log=m)  # noqa: E731
    results = status_of(name).get("results", {})
    for i, c in enumerate(clips, 1):
        set_status(name, state="running", step=f"{action} {c['id']} ({i}/{len(clips)})")
        plan = ensure_crop(job, style, c, log)
        # the output bit depth follows what the crop was made in (output.bitDepth "auto" = like the source)
        cstyle = {**style, "output": {**style["output"], "bitDepth": 10 if plan.get("deep") else 8}}
        project = build_clip(job_dir(name), job, cstyle, c, plan, FONT_DIRS, ASSET_DIRS)
        if action == "preview":
            at = args.get("at") or [1.2, style["hook"]["duration"] + 0.6, plan["duration"] * 0.6,
                                     plan["duration"] + 1.0]
            out = OUTPUT / name / "previews" / c["id"]
            if out.exists():
                shutil.rmtree(out)
            files = snapshot(project, [float(t) for t in at], out)
            results[c["id"]] = {"previews": [f"{name}/previews/{c['id']}/{f}" for f in files]}
            log(f"preview {c['id']}: {len(files)} stills")
        else:
            crop = job_dir(name) / "src" / f"{c['id']}.crop.mp4"
            info = finish(project, OUTPUT / name, c["file"], c, cstyle, log, crop if plan.get("deep") else None)
            results[c["id"]] = {**info, "files": [f"{name}/{f}" for f in info["files"]]}
            log(f"done {c['id']}: {info['seconds']}s, {info['lufs']} LUFS" + (" TOO LONG" if info["too_long"] else ""))
        set_status(name, results=results)
    set_status(name, state="done", step=f"{action} finished")


def worker() -> None:
    while True:
        name, action, args = WORK.get()
        try:
            do_work(name, action, args)
        except Exception as exc:
            traceback.print_exc()
            set_status(name, state="error", step=f"{action} failed", error=str(exc)[-2000:], log=f"error: {exc}")
        finally:
            WORK.task_done()


threading.Thread(target=worker, daemon=True).start()


class WorkBody(BaseModel):
    clip_ids: list[str] = Field(default_factory=list, description="Only these clips (default: all)")
    at: list[float] = Field(default_factory=list, description="Preview: seconds to capture")


def enqueue(name: str, action: str, body: WorkBody) -> dict:
    job = read_job(name)
    ids = {c["id"] for c in job["clips"]}
    bad = [i for i in body.clip_ids if i not in ids]
    if bad:
        raise HTTPException(400, f"unknown clip ids: {bad}")
    if status_of(name).get("state") in ("queued", "running"):
        raise HTTPException(409, "this job is already working; wait for it to finish")
    set_status(name, state="queued", step=f"{action} queued", error=None, results={})
    WORK.put((job["name"], action, body.model_dump()))
    return {"job": name, "state": "queued", "action": action}


@app.post("/jobs/{name}/preview")
def preview(name: str, body: WorkBody) -> dict:
    return enqueue(name, "preview", body)


@app.post("/jobs/{name}/render")
def render(name: str, body: WorkBody) -> dict:
    return enqueue(name, "render", body)


@app.get("/jobs/{name}/status")
def job_status(name: str) -> dict:
    read_job(name)
    return status_of(name)


@app.get("/files/{path:path}")
def get_file(path: str):
    p = (OUTPUT / path).resolve()
    if not str(p).startswith(str(OUTPUT.resolve()) + os.sep) or not p.is_file():
        raise HTTPException(404, "not found")
    return FileResponse(p)


@app.on_event("startup")
def recover() -> None:
    # a restart while working leaves "running"; mark it so the user can start again
    for d in JOBS.glob("*/status.json"):
        s = json.loads(d.read_text(encoding="utf-8"))
        if s.get("state") in ("queued", "running"):
            s.update(state="error", error="the studio restarted while this was running; start it again")
            d.write_text(json.dumps(s, indent=2), encoding="utf-8")

"""Studio tools: motion graphics + subtitles on SupoClip clips (the `studio` service, HyperFrames).

Registered only when ``SUPOCLIP_STUDIO_URL`` is set (the Docker stack sets it). Also registers
the presets in ``SUPOCLIP_PRESETS_DIR`` (``presets/*.md``) as MCP prompts, and the inbox upload
tools when ``SUPOCLIP_INBOX_DIR`` is set.

Typical flow (the presets walk the model through it):
  supoclip_upload_video -> supoclip_create_clip_task -> supoclip_wait_for_task ->
  studio_clip_context / studio_transcript -> studio_create_job -> studio_preview (look at the stills)
  -> studio_update_job (fix) -> studio_render -> studio_job_status (wait) -> files in output/studio/<job>/
"""
from __future__ import annotations

import asyncio
import functools
import json
import os
import re
from pathlib import Path
from typing import Annotated, Any, Awaitable, Callable, Optional

import httpx
from mcp.server.fastmcp import FastMCP, Image
from pydantic import Field

from .client import SupoClipError

VIDEO_SUFFIXES = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"}
TRANSCRIPT_SUFFIXES = {".srt", ".vtt", ".json"}


def _json(data: object) -> str:
    return json.dumps(data, indent=2, default=str, ensure_ascii=False)


class StudioError(Exception):
    pass


class StudioClient:
    def __init__(self, base_url: str):
        self.base = base_url.rstrip("/")

    async def call(self, method: str, path: str, body: Optional[dict] = None, timeout: float = 120) -> Any:
        try:
            async with httpx.AsyncClient(timeout=timeout) as c:
                r = await c.request(method, f"{self.base}{path}", json=body)
        except httpx.HTTPError as exc:
            raise StudioError(f"The studio service is not reachable at {self.base} ({type(exc).__name__}). "
                              "Is the `studio` container running? (docker compose ps studio)") from exc
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail", r.text)
            except ValueError:
                detail = r.text
            raise StudioError(f"Studio error ({r.status_code}): {detail}")
        return r.json()

    async def file(self, rel: str) -> bytes:
        async with httpx.AsyncClient(timeout=60) as c:
            r = await c.get(f"{self.base}/files/{rel}")
        if r.status_code >= 400:
            raise StudioError(f"could not read {rel} ({r.status_code})")
        return r.content


def _errors(func: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
    @functools.wraps(func)
    async def wrapper(*args, **kwargs):
        try:
            return await func(*args, **kwargs)
        except (StudioError, SupoClipError) as exc:
            return f"Error: {exc}"
        except Exception as exc:  # pragma: no cover - defensive
            return f"Error: unexpected {type(exc).__name__}: {exc}"

    return wrapper


def _source_url(task: dict) -> str:
    for key in ("source_url", "url"):
        if isinstance(task.get(key), str) and task[key]:
            return task[key]
    src = task.get("source")
    if isinstance(src, dict) and src.get("url"):
        return src["url"]
    meta = task.get("source_metadata")
    if isinstance(meta, dict) and meta.get("source_url"):
        return meta["source_url"]
    raise StudioError("this task has no source video URL")


def register(mcp: FastMCP, client_factory: Callable[[], Any], output_hint: str = "output/studio") -> None:
    studio_url = os.getenv("SUPOCLIP_STUDIO_URL", "").strip()
    inbox = os.getenv("SUPOCLIP_INBOX_DIR", "").strip()
    presets_dir = os.getenv("SUPOCLIP_PRESETS_DIR", "").strip()

    # ------------------------------------------------------------------ presets
    if presets_dir:
        pdir = Path(presets_dir)

        def preset_files() -> list[Path]:
            return sorted(p for p in pdir.glob("*.md") if not p.name.startswith(("_", ".")) and p.name != "README.md")

        def first_line(p: Path) -> str:
            for line in p.read_text(encoding="utf-8").splitlines():
                m = re.match(r"^description:\s*(.+)$", line.strip())
                if m:
                    return m.group(1).strip().strip('"')
            return p.stem

        def read_preset(name: str) -> str:
            n = re.sub(r"[^\w-]", "", name)
            p = pdir / f"{n}.md"
            if not p.is_file():
                raise StudioError(f"preset '{name}' not found; see studio_list_presets")
            return p.read_text(encoding="utf-8")

        @mcp.tool(name="studio_list_presets", annotations={"title": "List Presets", "readOnlyHint": True})
        @_errors
        async def studio_list_presets() -> str:
            """List the workflow presets (presets/*.md). A preset is a set of instructions for the whole job:
            what to ask the user first, how to pick clips, how to style them. Read one with studio_get_preset
            and follow it. Users can add their own by copying presets/_template.md."""
            return _json([{"name": p.stem, "description": first_line(p)} for p in preset_files()])

        @mcp.tool(name="studio_get_preset", annotations={"title": "Get Preset", "readOnlyHint": True})
        @_errors
        async def studio_get_preset(
            name: Annotated[str, Field(description="Preset name from studio_list_presets, e.g. 'motion-shorts' or 'general'.")],
        ) -> str:
            """Return a preset's full instructions. Follow them step by step: most presets start by asking the
            user questions before doing anything."""
            return read_preset(name)

        for p in preset_files():
            def make(path: Path):
                def prompt() -> str:
                    return path.read_text(encoding="utf-8")
                return prompt
            mcp.prompt(name=p.stem, description=first_line(p))(make(p))

    # ------------------------------------------------------------------ inbox upload
    if inbox:
        ib = Path(inbox)

        @mcp.tool(name="supoclip_list_inbox", annotations={"title": "List Inbox Videos", "readOnlyHint": True})
        @_errors
        async def supoclip_list_inbox() -> str:
            """List video files in the `inbox` folder of the SupoClip repo on the user's computer. The user puts
            videos there; supoclip_upload_video sends one to SupoClip."""
            entries = sorted(p for p in ib.iterdir() if not p.name.startswith("."))
            files = [{"name": p.name, "megabytes": round(p.stat().st_size / 1e6, 1)}
                     for p in entries if p.is_file() and p.suffix.lower() in VIDEO_SUFFIXES]
            transcripts = [p.name for p in entries if p.is_file() and p.suffix.lower() in TRANSCRIPT_SUFFIXES]
            folders = [p.name for p in entries if p.is_dir()]
            return _json({"videos": files, "transcripts": transcripts, "folders": folders,
                          "hint": "Put videos, transcript files (.srt/.vtt/.json) and multicam folders in the repo's "
                                  "inbox/ folder."})

        @mcp.tool(name="supoclip_upload_video", annotations={"title": "Upload Video From Inbox", "readOnlyHint": False})
        @_errors
        async def supoclip_upload_video(
            filename: Annotated[str, Field(description="A file name from supoclip_list_inbox.")],
        ) -> str:
            """Upload a video from the inbox folder to SupoClip. Returns an `upload://...` path: pass it as `url`
            to supoclip_create_clip_task. Large files take a while."""
            name = Path(filename).name
            path = ib / name
            if not path.is_file() or path.suffix.lower() not in VIDEO_SUFFIXES:
                raise StudioError(f"{name} is not a video in the inbox; see supoclip_list_inbox")
            data = await client_factory().upload(path)
            return _json(data)

    if not studio_url:
        return
    studio = StudioClient(studio_url)

    async def task_source(task_id: str) -> tuple[str, dict]:
        task = await client_factory().request("GET", f"/tasks/{task_id}")  # also checks the user owns it
        return _source_url(task), task

    async def job_source(task_id: Optional[str], video: Optional[str]) -> str:
        if task_id:
            return (await task_source(task_id))[0]
        if video:
            return f"inbox://{video}"
        raise StudioError("give task_id (a SupoClip task) or video (a file in inbox/)")

    # ------------------------------------------------------------------ transcripts
    @mcp.tool(name="studio_import_transcript", annotations={"title": "Import Own Transcript", "readOnlyHint": False})
    @_errors
    async def studio_import_transcript(
        file: Annotated[str, Field(description="Transcript file in inbox/: .srt, .vtt, or .json with word timings "
                                               "(SupoClip/AssemblyAI export, Whisper/WhisperX output).")],
        video: Annotated[str, Field(description="Which video it belongs to: the upload://... path from "
                                                "supoclip_upload_video (BEFORE creating its SupoClip task), or a "
                                                "video file in inbox/ for a studio-only job.")],
        language: Annotated[Optional[str], Field(description="Language code, e.g. 'en' or 'sk' (optional).")] = None,
    ) -> str:
        """Use the user's own transcript instead of a speech-to-text API. For an upload, SupoClip's next task on
        it uses this transcript for clip picking and captions (no AssemblyAI/Whisper call). JSON with word timings
        gives exact captions; SRT/VTT gives cue timings, so words inside a cue are spread by length (close, not
        exact). Report the warnings to the user."""
        return _json(await studio.call("POST", "/transcript/import",
                                       {"file": file, "video": video, "language": language}, timeout=300))

    @mcp.tool(name="studio_transcribe", annotations={"title": "Transcribe Inbox Video", "readOnlyHint": False})
    @_errors
    async def studio_transcribe(
        video: Annotated[str, Field(description="A video file in inbox/.")],
        language: Annotated[Optional[str], Field(description="Language code; empty = detect.")] = None,
    ) -> str:
        """Transcribe a video in inbox/ with AssemblyAI (uses the install's ASSEMBLY_AI_API_KEY, costs credits),
        for studio-only jobs on already-edited videos. Videos that go through SupoClip don't need this."""
        return _json(await studio.call("POST", "/transcribe", {"video": video, "language": language}, timeout=3600))

    # ------------------------------------------------------------------ styles
    @mcp.tool(name="studio_list_styles", annotations={"title": "List Studio Styles", "readOnlyHint": True})
    @_errors
    async def studio_list_styles() -> str:
        """List the motion-graphics styles (studio/styles/*.json): fonts, colours, hook, captions, end card,
        effects and output settings (resolution, fps, CRF, bitrate cap, loudness, max length)."""
        return _json(await studio.call("GET", "/styles"))

    @mcp.tool(name="studio_get_style", annotations={"title": "Get Studio Style", "readOnlyHint": True})
    @_errors
    async def studio_get_style(name: Annotated[str, Field(description="Style name.")]) -> str:
        """Show a style: `file` is what the style file sets, `resolved` is every setting after defaults.
        The keys of `resolved` are everything a style can change."""
        return _json(await studio.call("GET", f"/styles/{name}"))

    @mcp.tool(name="studio_list_fonts", annotations={"title": "List Studio Fonts", "readOnlyHint": True})
    @_errors
    async def studio_list_fonts() -> str:
        """Font files a style can use (studio/fonts + SupoClip's backend/fonts). Users add .ttf/.otf files to
        studio/fonts/."""
        return _json(await studio.call("GET", "/fonts"))

    @mcp.tool(name="studio_save_style", annotations={"title": "Save Studio Style", "readOnlyHint": False})
    @_errors
    async def studio_save_style(
        name: Annotated[str, Field(description="New or existing style name (letters, digits, -).")],
        style: Annotated[dict, Field(description="Style settings, same shape as studio_get_style's `resolved`; "
                                                 "only the keys you want to change are needed.")],
        base: Annotated[Optional[str], Field(description="Start from this existing style.")] = None,
    ) -> str:
        """Save a style to studio/styles/<name>.json so it can be reused for later jobs. Include a
        `description` that says when to use it."""
        return _json(await studio.call("PUT", f"/styles/{name}", {"style": style, "base": base}))

    # ------------------------------------------------------------------ reading the source
    @mcp.tool(name="studio_clip_context", annotations={"title": "Transcript Around Clips", "readOnlyHint": True})
    @_errors
    async def studio_clip_context(
        task_id: Annotated[str, Field(description="A completed SupoClip task.")],
        before: Annotated[float, Field(description="Seconds of transcript before each clip.", ge=0, le=300)] = 20,
        after: Annotated[float, Field(description="Seconds after each clip.", ge=0, le=300)] = 30,
    ) -> str:
        """For each clip SupoClip picked, its source ranges and the transcript around it with timestamps
        (source seconds). Words in the clip are plain, words around it are in [brackets]. Use it to choose
        better start/end points (blocks) for studio_create_job."""
        source, task = await task_source(task_id)
        files = [c["filename"] for c in task.get("clips") or [] if c.get("filename")]
        if not files:
            raise StudioError("this task has no clips yet")
        return _json(await studio.call("POST", "/clip-context",
                                       {"source_url": source, "clip_files": files, "before": before, "after": after}))

    @mcp.tool(name="studio_transcript", annotations={"title": "Source Transcript", "readOnlyHint": True})
    @_errors
    async def studio_transcript(
        task_id: Annotated[Optional[str], Field(description="A SupoClip task whose video has been transcribed.")] = None,
        video: Annotated[Optional[str], Field(description="Or a video in inbox/ that has a transcript "
                                                          "(studio_import_transcript / studio_transcribe).")] = None,
        start: Annotated[float, Field(description="From (source seconds).", ge=0)] = 0,
        end: Annotated[float, Field(description="To (source seconds); at most 30 min after start.", ge=0)] = 600,
    ) -> str:
        """The source transcript between start and end, one line per sentence with its start time.
        Also reports the video's size and length."""
        source = await job_source(task_id, video)
        info = await studio.call("POST", "/source", {"source_url": source})
        text = await studio.call("POST", "/transcript", {"source_url": source, "start": start, "end": end})
        return _json({"video": info, "transcript": text["text"]})

    # ------------------------------------------------------------------ jobs
    @mcp.tool(name="studio_create_job", annotations={"title": "Create Studio Job", "readOnlyHint": False})
    @_errors
    async def studio_create_job(
        name: Annotated[str, Field(description="Job name, e.g. 'talk-2026-12-12'. Output goes to output/studio/<name>/.")],
        clips: Annotated[list[dict], Field(description=(
            "One object per clip. Required: id ('01') and either blocks ([[start, end], ...] source seconds; the "
            "clip plays them in order, long pauses are cut) or whole: true (an already-edited video kept exactly "
            "as it is, optional trim: [start, end]; no automatic light leaks unless autoCuts: true; without a "
            "transcript it gets graphics only, no captions). Optional: file (output name without .mp4), hookLines (1-3 short "
            "lines), hookAccent (one punchy word/phrase in the accent box), emph ([[i, j], ...] word index ranges "
            "shown big; indices from the returned word list), punch ([i, ...] zoom on these words), fix "
            "({index: 'corrected word', index: ''} to fix or drop misheard words), tags ([{text, start?, top?, "
            "tone: paper|accent}]), cards ([{quote, ref?, start, dur, top?}]), cuts ([s, ...] to override the "
            "automatic light-leak cuts), speakerOnlyUntil (s), hookTop/capTop (px of 1920), title, description, "
            "hashtags (for the .txt), thumbnailAt (s)."))],
        style: Annotated[str, Field(description="Style name from studio_list_styles.")] = "bold-pop",
        overrides: Annotated[Optional[dict], Field(description="Style settings for this job only (same shape as a style), e.g. "
                                                               "{'output': {'fps': 60}, 'colors': {'accent': '#FF0055'}}.")] = None,
        extra: Annotated[Optional[dict], Field(description="Job-level texts: tags (name tag for every clip, e.g. "
                                                           "[{'text': 'Jane Doe'}]), endTitle, endSubtitle, endPills (max 2), "
                                                           "sticker (small label above the hook), logo (file in studio/assets).")] = None,
        layout: Annotated[Optional[dict], Field(description="Only for videos that mix camera shots with a slide/screen "
                                                            "composite; see docs/studio.md. Usually leave empty.")] = None,
        multicam: Annotated[Optional[dict], Field(description=(
            "Only for multicam folders (see studio_multicam_inspect): {folder, program, cams: {'1': 'Video ISO "
            "Files/CAM 1.mp4', ...}, front: '1', slide: 'Video ISO Files/CAM 8.mp4' (optional), detect: {box: "
            "[x0,y0,x1,y1], max_luma: 45} (optional, marks slide composites in the program)}. The task must have "
            "been run on the file from studio_multicam_prepare."))] = None,
        task_id: Annotated[Optional[str], Field(description="The SupoClip task whose source video is used.")] = None,
        video: Annotated[Optional[str], Field(description="Instead of a task: a video file in inbox/, e.g. an already "
                                                          "edited video that only needs graphics and subtitles.")] = None,
        picture: Annotated[Optional[str], Field(description="The original file in inbox/ that the task's upload came "
                                                            "from. Pass it whenever the video came from the inbox: the "
                                                            "picture is then cut from the original (10-bit, 4K), not from "
                                                            "SupoClip's copy, which is capped at 1080p.")] = None,
    ) -> str:
        """Create (or replace) a studio job and plan every clip: cut the blocks at long pauses and project the
        caption words onto the clip timeline. Returns each clip's length and its numbered word list
        ('index:word@seconds') for emph/punch/fix. Nothing is rendered yet: call studio_preview next.
        The source is a SupoClip task (task_id) or a video in inbox/ (video)."""
        source = await job_source(task_id, video)
        body = {"name": name, "source_url": source, "task_id": task_id, "style": style, "overrides": overrides or {},
                "layout": layout, "multicam": multicam, "clips": clips,
                "extra": {**(extra or {}), **({"picture": picture} if picture else {})}}
        return _json(await studio.call("POST", "/jobs", body))

    # ------------------------------------------------------------------ multicam
    @mcp.tool(name="studio_multicam_inspect", annotations={"title": "Inspect Multicam Folder", "readOnlyHint": True})
    @_errors
    async def studio_multicam_inspect(
        folder: Annotated[str, Field(description="A folder inside inbox/ with a program video, camera files and mic files.")],
    ) -> Any:
        """Look inside a multicam recording folder (e.g. ATEM ISO: program + 'Video ISO Files' + 'Audio Source Files').
        Shows every video's length and three frames, flags empty (black) cameras, and lists each audio file's
        loudness. Use it to ask the user which camera is the front close-up, which (if any) is the slide feed and
        which microphone to use."""
        res = await studio.call("POST", "/multicam/inspect", {"folder": folder}, timeout=900)
        out: list[Any] = [_json(res)]
        for v in res.get("videos", []):
            if v.get("strip") and not v.get("looks_empty"):
                out.append(v["file"])
                out.append(Image(data=await studio.file(v["strip"]), format="jpeg"))
        return out

    @mcp.tool(name="studio_multicam_prepare", annotations={"title": "Prepare Multicam Source", "readOnlyHint": False})
    @_errors
    async def studio_multicam_prepare(
        folder: Annotated[str, Field(description="The multicam folder inside inbox/.")],
        program: Annotated[str, Field(description="The program (live cut) video, path inside the folder.")],
        name: Annotated[str, Field(description="Name for the prepared MP4 (written to inbox/<name>.mp4).")],
        audio: Annotated[str, Field(description="Microphone file to use (path inside the folder); empty keeps the "
                                                "program's own sound.")] = "",
    ) -> str:
        """Combine the program video with the chosen microphone into one MP4 in the inbox. Upload that file
        (supoclip_upload_video) and run the SupoClip task on it: its transcript then matches every camera file."""
        return _json(await studio.call("POST", "/multicam/prepare",
                                       {"folder": folder, "program": program, "audio": audio, "name": name}, timeout=1800))

    @mcp.tool(name="studio_list_jobs", annotations={"title": "List Studio Jobs", "readOnlyHint": True})
    @_errors
    async def studio_list_jobs() -> str:
        """List studio jobs with their style, clip count and state."""
        return _json(await studio.call("GET", "/jobs"))

    @mcp.tool(name="studio_get_job", annotations={"title": "Get Studio Job", "readOnlyHint": True})
    @_errors
    async def studio_get_job(name: Annotated[str, Field(description="Job name.")]) -> str:
        """A job's settings, each clip's plan (length, numbered words, cuts, cropped yet?), the resolved style
        and the current status."""
        return _json(await studio.call("GET", f"/jobs/{name}"))

    @mcp.tool(name="studio_update_job", annotations={"title": "Update Studio Job", "readOnlyHint": False})
    @_errors
    async def studio_update_job(
        name: Annotated[str, Field(description="Job name.")],
        clips: Annotated[Optional[list[dict]], Field(description="Per clip: {id, ...fields to change}. Same fields as "
                                                                 "studio_create_job; {id, remove: true} drops a clip; a new "
                                                                 "id adds one (needs blocks).")] = None,
        fields: Annotated[Optional[dict], Field(description="Job-level changes: style, overrides (merged), tags, endTitle, "
                                                            "endSubtitle, endPills, sticker, logo, layout.")] = None,
    ) -> str:
        """Change a job. New blocks re-plan the clip (and its crop is redone on the next preview/render)."""
        return _json(await studio.call("PATCH", f"/jobs/{name}", {"clips": clips or [], "fields": fields or {}}))

    async def wait(name: str, seconds: float) -> dict:
        deadline = asyncio.get_event_loop().time() + seconds
        while True:
            st = await studio.call("GET", f"/jobs/{name}/status")
            if st.get("state") not in ("queued", "running") or asyncio.get_event_loop().time() >= deadline:
                return st
            await asyncio.sleep(3)

    @mcp.tool(name="studio_preview", annotations={"title": "Preview Studio Clips", "readOnlyHint": False})
    @_errors
    async def studio_preview(
        name: Annotated[str, Field(description="Job name.")],
        clip_ids: Annotated[Optional[list[str]], Field(description="Only these clips (default: all).")] = None,
        at: Annotated[Optional[list[float]], Field(description="Seconds to capture (default: hook, after the hook, "
                                                               "middle, end card).")] = None,
        wait_seconds: Annotated[int, Field(description="Wait this long for the stills (the first preview also crops "
                                                       "the video, which takes about 1-3x the clip length).", ge=0, le=600)] = 240,
    ) -> Any:
        """Build the clips and capture still frames, then show them. Look at every still: is the hook readable
        and clear of the face, do captions sit well, any overlaps? Fix with studio_update_job, preview again,
        and only render when the user is happy."""
        await studio.call("POST", f"/jobs/{name}/preview", {"clip_ids": clip_ids or [], "at": at or []})
        st = await wait(name, wait_seconds)
        if st.get("state") != "done":
            return _json({"state": st.get("state"), "step": st.get("step"), "error": st.get("error"),
                          "hint": "Still working: call studio_show_previews later."})
        return await _previews(name, st, clip_ids)

    async def _previews(name: str, st: dict, clip_ids: Optional[list[str]]) -> Any:
        out: list[Any] = []
        for cid, res in (st.get("results") or {}).items():
            if clip_ids and cid not in clip_ids:
                continue
            for rel in res.get("previews", [])[:6]:
                out.append(f"{cid}: {Path(rel).name}")
                out.append(Image(data=await studio.file(rel), format="jpeg" if rel.endswith(".jpg") else "png"))
        return out or "No previews yet."

    @mcp.tool(name="studio_show_previews", annotations={"title": "Show Studio Previews", "readOnlyHint": True})
    @_errors
    async def studio_show_previews(
        name: Annotated[str, Field(description="Job name.")],
        clip_ids: Annotated[Optional[list[str]], Field(description="Only these clips.")] = None,
    ) -> Any:
        """Show the stills of the last studio_preview."""
        st = await studio.call("GET", f"/jobs/{name}/status")
        return await _previews(name, st, clip_ids)

    @mcp.tool(name="studio_render", annotations={"title": "Render Studio Clips", "readOnlyHint": False})
    @_errors
    async def studio_render(
        name: Annotated[str, Field(description="Job name.")],
        clip_ids: Annotated[Optional[list[str]], Field(description="Only these clips (default: all).")] = None,
    ) -> str:
        """Render the final videos: HyperFrames render at the style's fps/CRF/bitrate cap, loudness to the style's
        LUFS, scaled to its resolution, plus <file>.txt (title/description/hashtags) and <file>.jpg (thumbnail).
        Runs in the background: follow it with studio_job_status. Files land in output/studio/<job>/ on the
        user's computer."""
        res = await studio.call("POST", f"/jobs/{name}/render", {"clip_ids": clip_ids or []})
        return _json({**res, "output_folder": f"{output_hint}/{name}/"})

    @mcp.tool(name="studio_job_status", annotations={"title": "Studio Job Status", "readOnlyHint": True})
    @_errors
    async def studio_job_status(
        name: Annotated[str, Field(description="Job name.")],
        wait_seconds: Annotated[int, Field(description="Wait up to this long for the job to finish.", ge=0, le=600)] = 0,
    ) -> str:
        """State of a job's preview/render (queued, running, done, error), the last log lines and, when done,
        each clip's files, length and loudness. Call again while it is running."""
        st = await wait(name, wait_seconds)
        st["log"] = st.get("log", [])[-12:]
        st["output_folder"] = f"{output_hint}/{name}/"
        return _json(st)

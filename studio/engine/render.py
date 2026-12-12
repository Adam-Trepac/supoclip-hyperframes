"""Render a built clip project to the final MP4 and its side files.

1. `hyperframes render` at the style's fps / CRF / bitrate cap (1080x1920 design space).
2. Two-pass loudness normalisation to the style's LUFS / true peak; scaled to the style's resolution
   when it is not 1080x1920 (the video is then re-encoded once with the same quality settings).
3. Length check against `maxSeconds`.
4. `<file>.txt` (title, description, hashtags) and `<file>.jpg` (thumbnail with the hook fully drawn).
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path


def run(cmd: list[str], log=print, quiet=False) -> str:
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        tail = "\n".join((p.stderr or p.stdout).strip().splitlines()[-25:])
        raise RuntimeError(f"{Path(cmd[0]).name} failed:\n{tail}")
    return p.stdout + p.stderr


def hyperframes_render(project: Path, out: Path, style: dict, log=print) -> None:
    o = style["output"]
    cmd = ["hyperframes", "render", str(project), "-o", str(out), "--fps", str(int(o["fps"])),
           "--crf", str(int(o["crf"])), "--no-browser-gpu", "--quiet"]
    if o.get("maxBitrate"):
        cmd += ["--max-bitrate", str(o["maxBitrate"])]
        if o.get("bufferSize"):
            cmd += ["--buffer-size", str(o["bufferSize"])]
    run(cmd, log)


def loudness_and_scale(src: Path, dst: Path, style: dict) -> None:
    o = style["output"]
    target_i, tp = float(o["loudness"]), float(o["truePeak"])
    measure = run(["ffmpeg", "-hide_banner", "-i", str(src), "-af",
                   f"loudnorm=I={target_i}:TP={tp}:LRA=11:print_format=json", "-f", "null", "-"])
    m = json.loads(measure[measure.rindex("{"): measure.rindex("}") + 1])
    af = (f"loudnorm=I={target_i}:TP={tp}:LRA=11:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
          f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true")
    w, h = int(o["width"]), int(o["height"])
    if (w, h) == (1080, 1920):
        video = ["-c:v", "copy"]
    else:
        video = ["-vf", f"scale={w}:{h}:flags=lanczos", "-c:v", "libx264", "-preset", "slow", "-crf", str(int(o["crf"])),
                 "-pix_fmt", "yuv420p", "-profile:v", "high"]
        if o.get("maxBitrate"):
            video += ["-maxrate", str(o["maxBitrate"]), "-bufsize", str(o.get("bufferSize") or o["maxBitrate"])]
    run(["ffmpeg", "-v", "error", "-y", "-i", str(src), *video, "-af", af, "-ar", "48000", "-c:a", "aac",
         "-b:a", str(o["audioBitrate"]), "-movflags", "+faststart", str(dst)])


def measure(path: Path) -> dict:
    d = float(run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)]).strip())
    eb = run(["ffmpeg", "-hide_banner", "-i", str(path), "-af", "ebur128", "-f", "null", "-"])
    lufs = re.findall(r"I:\s*(-?[\d.]+) LUFS", eb)
    return {"seconds": round(d, 2), "lufs": float(lufs[-1]) if lufs else None}


def thumbnail(video: Path, at: float, out: Path) -> None:
    run(["ffmpeg", "-v", "error", "-y", "-ss", f"{at}", "-i", str(video), "-frames:v", "1", "-q:v", "2", str(out)])


def text_file(clip: dict, out: Path) -> None:
    parts = []
    if clip.get("title"):
        parts.append(clip["title"].strip())
    if clip.get("description"):
        parts.append(clip["description"].strip())
    tags = clip.get("hashtags") or []
    if tags:
        parts.append(" ".join(t if t.startswith("#") else f"#{t}" for t in tags))
    out.write_text("\n\n".join(parts) + "\n", encoding="utf-8")


def finish(project: Path, out_dir: Path, file_stem: str, clip: dict, style: dict, log=print) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    raw = out_dir / f".{file_stem}.raw.mp4"
    final = out_dir / f"{file_stem}.mp4"
    log(f"rendering {file_stem}")
    hyperframes_render(project, raw, style, log)
    loudness_and_scale(raw, final, style)
    raw.unlink(missing_ok=True)
    info = measure(final)
    max_s = float(style["output"].get("maxSeconds") or 0)
    info["too_long"] = bool(max_s and info["seconds"] > max_s + 0.2)
    d = style["deliverables"]
    files = [final.name]
    if d.get("text") and (clip.get("title") or clip.get("description") or clip.get("hashtags")):
        text_file(clip, out_dir / f"{file_stem}.txt")
        files.append(f"{file_stem}.txt")
    if d.get("thumbnail"):
        thumbnail(final, float(clip.get("thumbnailAt", d.get("thumbnailAt", 1.6))), out_dir / f"{file_stem}.jpg")
        files.append(f"{file_stem}.jpg")
    info["files"] = files
    return info


def snapshot(project: Path, at: list[float], out_dir: Path) -> list[str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    run(["hyperframes", "snapshot", str(project), "--at", ",".join(f"{t:g}" for t in at), "--no-end", "--keep",
         "--no-browser-gpu", "-o", str(out_dir)])
    # half-size JPEGs: plenty to judge placement, and light enough to show to an AI app
    for png in out_dir.glob("*.png"):
        run(["ffmpeg", "-v", "error", "-y", "-i", str(png), "-vf", "scale=540:-2", "-q:v", "3",
             str(png.with_suffix(".jpg"))])
        png.unlink()

    def seconds(p: Path) -> float:
        m = re.search(r"([\d.]+)s?\.jpg$", p.name)
        return float(m.group(1).rstrip(".")) if m else 0.0
    return [p.name for p in sorted(out_dir.glob("*.jpg"), key=seconds)]

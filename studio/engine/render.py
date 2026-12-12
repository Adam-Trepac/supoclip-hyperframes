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


# When the final file is re-encoded (H.265, 10-bit or another size), HyperFrames first writes a
# near-lossless H.264 so the one real encode starts from a clean picture.
INTERMEDIATE_CRF = 10


def codec_of(o: dict) -> tuple[str, int]:
    """("h264" | "hevc" | "prores", 8 | 10).

    codec "auto" (default): H.264 for 8-bit, H.265 Main 10 for 10-bit. 10-bit never uses H.264: 10-bit H.264
    plays on almost nothing. "prores" is ProRes 422 HQ (10-bit 4:2:2, .mov) for further editing.
    `bitDepth` is resolved to 8 or 10 before rendering (server.py: "auto" follows the source).
    """
    raw = str(o.get("bitDepth") or 8).lower()
    depth = 10 if raw.isdigit() and int(raw) >= 10 else 8
    codec = str(o.get("codec") or "auto").lower().replace("h265", "hevc").replace("x265", "hevc")
    if codec == "prores":
        return "prores", 10
    if depth == 10 or codec == "hevc":
        return "hevc", depth
    return "h264", 8


def extension(o: dict) -> str:
    return ".mov" if codec_of(o)[0] == "prores" else ".mp4"


TAGS = ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv"]


def codec_args(o: dict) -> list[str]:
    """Video encoder arguments of the final file (BT.709 SDR tags, so players never guess or treat 10-bit as HDR)."""
    codec, depth = codec_of(o)
    if codec == "prores":
        return ["-c:v", "prores_ks", "-profile:v", "3", "-pix_fmt", "yuv422p10le", "-vendor", "apl0", *TAGS]
    if codec == "hevc":
        params = ["log-level=error"]
        if o.get("maxBitrate"):
            params += [f"vbv-maxrate={_kbps(o['maxBitrate'])}",
                       f"vbv-bufsize={_kbps(o.get('bufferSize') or o['maxBitrate'])}"]
        return ["-c:v", "libx265", "-preset", "slow", "-crf", str(int(o["crf"])),
                "-pix_fmt", "yuv420p10le" if depth == 10 else "yuv420p",
                "-profile:v", "main10" if depth == 10 else "main", "-tag:v", "hvc1",
                "-x265-params", ":".join(params), *TAGS]
    args = ["-c:v", "libx264", "-preset", "slow", "-crf", str(int(o["crf"])), "-pix_fmt", "yuv420p",
            "-profile:v", "high", *TAGS]
    if o.get("maxBitrate"):
        args += ["-maxrate", str(o["maxBitrate"]), "-bufsize", str(o.get("bufferSize") or o["maxBitrate"])]
    return args


def audio_args(o: dict) -> list[str]:
    if codec_of(o)[0] == "prores":
        return ["-ar", "48000", "-c:a", "pcm_s24le"]
    return ["-ar", "48000", "-c:a", "aac", "-b:a", str(o["audioBitrate"]), "-movflags", "+faststart"]


def needs_reencode(o: dict) -> bool:
    return codec_of(o) != ("h264", 8) or (int(o["width"]), int(o["height"])) != (1080, 1920)


def _kbps(rate: str) -> int:
    m = re.fullmatch(r"\s*([\d.]+)\s*([kKmM]?)\s*", str(rate))
    if not m:
        raise ValueError(f"bad bitrate {rate!r}; use e.g. 10M or 8000k")
    v = float(m.group(1))
    return int(v * 1000 if m.group(2).lower() == "m" else v if m.group(2) else v / 1000)


def hyperframes_render(project: Path, out: Path, style: dict, log=print) -> None:
    o = style["output"]
    crf = INTERMEDIATE_CRF if needs_reencode(o) else int(o["crf"])
    cmd = ["hyperframes", "render", str(project), "-o", str(out), "--fps", str(int(o["fps"])),
           "--crf", str(crf), "--no-browser-gpu", "--quiet"]
    if o.get("maxBitrate") and not needs_reencode(o):
        cmd += ["--max-bitrate", str(o["maxBitrate"])]
        if o.get("bufferSize"):
            cmd += ["--buffer-size", str(o["bufferSize"])]
    run(cmd, log)


def loudnorm_filter(src: Path, o: dict, extra: str = "") -> str:
    """Two-pass loudness normalisation: measure `src`'s audio, return the second-pass filter."""
    target_i, tp = float(o["loudness"]), float(o["truePeak"])
    pre = f"{extra}," if extra else ""
    measure = run(["ffmpeg", "-hide_banner", "-i", str(src), "-vn", "-af",
                   f"{pre}loudnorm=I={target_i}:TP={tp}:LRA=11:print_format=json", "-f", "null", "-"])
    m = json.loads(measure[measure.rindex("{"): measure.rindex("}") + 1])
    return (f"{pre}loudnorm=I={target_i}:TP={tp}:LRA=11:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
            f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true")


def loudness_and_scale(src: Path, dst: Path, style: dict) -> None:
    """8-bit jobs: the HyperFrames render (graphics + footage) -> final file."""
    o = style["output"]
    af = loudnorm_filter(src, o)
    if not needs_reencode(o):
        video = ["-c:v", "copy"]
    else:
        w, h = int(o["width"]), int(o["height"])
        video = (["-vf", f"scale={w}:{h}:flags=lanczos"] if (w, h) != (1080, 1920) else []) + codec_args(o)
    run(["ffmpeg", "-v", "error", "-y", "-i", str(src), *video, "-af", af, *audio_args(o), str(dst)])


def zoom_expr(events: list[dict]) -> str:
    """Scale factor over time for the zoom punches the page would have done on the footage (template.html:
    cut = 1.08 easing back to 1 over 0.5 s; word = up to 1.07 in 0.12 s, hold, ease back over 0.6 s)."""
    terms = []
    for e in events:
        t = float(e["t"])
        if e["kind"] == "cut":
            terms.append(f"if(between(it,{t:.3f},{t + 0.5:.3f}),0.08*pow(1-(it-{t:.3f})/0.5,3),0)")
        else:
            terms.append(f"if(between(it,{t:.3f},{t + 0.12:.3f}),0.07*(1-pow(1-(it-{t:.3f})/0.12,3)),"
                         f"if(between(it,{t + 0.12:.3f},{t + 0.54:.3f}),0.07,"
                         f"if(between(it,{t + 0.54:.3f},{t + 1.14:.3f}),0.035*(1+cos(PI*(it-{t + 0.54:.3f})/0.6)),0)))")
    return "1+" + "+".join(terms) if terms else "1"


def composite_10bit(project: Path, crop: Path, dst: Path, style: dict, log=print) -> None:
    """10-bit jobs: HyperFrames renders only the graphics (ProRes 4444 with alpha); ffmpeg lays them over the
    10-bit crop in 10-bit 4:2:2, adds grain and zoom punches there, and encodes the final file once."""
    o = style["output"]
    fps = int(o["fps"])
    layer = dst.with_name(f".{dst.stem}.layer.mov")
    run(["hyperframes", "render", str(project), "-c", "overlay.html", "--format", "mov", "--fps", str(fps),
         "--no-browser-gpu", "--quiet", "-o", str(layer)], log)
    motion = json.loads((project / "motion.json").read_text(encoding="utf-8"))
    total, video = float(motion["total"]), float(motion["video"])
    chain = [f"[0:v]fps={fps},format=yuv422p10le"]
    if motion["zoom"]:
        z = zoom_expr(motion["zoom"])
        chain.append(f"zoompan=z='{z}':x='iw/2-iw/zoom/2':y='0.42*(ih-ih/zoom)':d=1:s=1080x1920:fps={fps}")
    if motion["grain"]:
        chain.append("noise=c0s=5:c0f=t+u")
    pad = max(0.0, total - video)
    chain.append(f"trim=0:{video:.3f},setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration={pad + 0.2:.3f}[base]")
    graph = [",".join(chain), "[1:v]format=yuva444p10le[layer]",
             f"[base][layer]overlay=format=yuv422p10:shortest=1,trim=0:{total:.3f},setpts=PTS-STARTPTS[mix]"]
    w, h = int(o["width"]), int(o["height"])
    last = "[mix]"
    if (w, h) != (1080, 1920):
        graph.append(f"[mix]scale={w}:{h}:flags=lanczos[scaled]")
        last = "[scaled]"
    af = loudnorm_filter(crop, o, f"apad=whole_dur={total:.3f},atrim=0:{total:.3f}")
    graph.append(f"[0:a]{af}[a]")
    run(["ffmpeg", "-v", "error", "-y", "-i", str(crop), "-i", str(layer), "-filter_complex", ";".join(graph),
         "-map", last, "-map", "[a]", *codec_args(o), *audio_args(o), "-t", f"{total:.3f}", str(dst)])
    layer.unlink(missing_ok=True)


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


def finish(project: Path, out_dir: Path, file_stem: str, clip: dict, style: dict, log=print,
           crop_10bit: Path | None = None) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    final = out_dir / f"{file_stem}{extension(style['output'])}"
    for old in (out_dir / f"{file_stem}.mp4", out_dir / f"{file_stem}.mov"):
        if old != final:
            old.unlink(missing_ok=True)  # a re-render with another codec replaces the earlier file
    codec, depth = codec_of(style["output"])
    log(f"rendering {file_stem} ({codec}, {depth}-bit)")
    if crop_10bit is not None:
        composite_10bit(project, crop_10bit, final, style, log)
    else:
        raw = out_dir / f".{file_stem}.raw.mp4"
        hyperframes_render(project, raw, style, log)
        loudness_and_scale(raw, final, style)
        raw.unlink(missing_ok=True)
    info = measure(final)
    info["codec"], info["bit_depth"] = codec, depth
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

"""Multicam recordings: a program cut + one file per camera (+ one WAV per microphone), all frame-aligned.

Video switchers with ISO recording (for example Blackmagic ATEM) save such a folder:
    <folder>/Program.mp4                  the live cut
    <folder>/Video ISO Files/CAM n.mp4    every camera, uncut, same length
    <folder>/Audio Source Files/MIC n.wav every input, same length

The studio uses it like this:
1. `inspect`: what is in the folder (lengths, a frame per camera, mic loudness) so the user can say which
   camera is the front close-up, which is the slide feed and which mic to use.
2. `prepare_source`: program video + the chosen mic as one MP4 in the inbox. Upload that to SupoClip, so its
   transcript and word timings are on the same timeline as every camera file.
3. `label_program`: for every program frame, which camera it shows (nearest ISO by a tiny greyscale
   difference) or a slide composite (`detect` box dark and uniform), cached per job.
4. `IsoCropper`: the 9:16 crop is cut from the sharp camera file the program showed at that moment, the speaker
   always in frame; composites become the front camera on top + the clean slide feed below (only the speaker
   while the hook is up).
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import cv2
import numpy as np

from .crop import BOT_OUT_H, OUT_H, OUT_W, TOP_OUT_H, Cropper, _face, _smooth
from .media import probe

THUMB_W, THUMB_H = 48, 27
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".m4v", ".avi"}
AUDIO_EXT = {".wav", ".mp3", ".m4a", ".aac", ".flac"}


def inside(folder: Path, rel: str) -> Path:
    p = (folder / rel).resolve()
    if not str(p).startswith(str(folder.resolve())) or not p.is_file():
        raise FileNotFoundError(f"{rel} is not a file in {folder.name}")
    return p


def inspect(folder: Path, out_dir: Path) -> dict:
    """List the folder's videos (length, size, a 3-frame strip each) and audio files (mean loudness)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    videos, audios = [], []
    for p in sorted(folder.rglob("*")):
        # skip folders and hidden files (macOS copies leave "._name" sidecars next to every file)
        if not p.is_file() or any(part.startswith(".") for part in p.relative_to(folder).parts):
            continue
        rel = str(p.relative_to(folder)).replace("\\", "/")
        if p.suffix.lower() in VIDEO_EXT:
            try:
                info = probe(p)
            except subprocess.CalledProcessError:
                videos.append({"file": rel, "error": "not a readable video"})
                continue
            strip = out_dir / (rel.replace("/", "__") + ".jpg")
            d = info["duration"] or 1
            frames = []
            for k, t in enumerate((0.25, 0.5, 0.75)):
                f = out_dir / f".f{k}.jpg"
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{d * t:.1f}", "-i", str(p), "-frames:v", "1",
                                "-vf", "scale=480:-2", str(f)], check=False)
                if f.exists():
                    frames.append(f)
            if frames:
                args = sum((["-i", str(f)] for f in frames), [])
                subprocess.run(["ffmpeg", "-v", "error", "-y", *args, "-filter_complex",
                                f"hstack=inputs={len(frames)}" if len(frames) > 1 else "null", str(strip)], check=False)
                for f in frames:
                    f.unlink(missing_ok=True)
            # an unplugged input records black: flag it
            mean = 0.0
            if strip.exists():
                img = cv2.imread(str(strip), cv2.IMREAD_GRAYSCALE)
                mean = float(img.mean()) if img is not None else 0.0
            videos.append({"file": rel, "seconds": round(d, 1), "size": f"{info['width']}x{info['height']}",
                           "fps": info["fps"], "strip": strip.name if strip.exists() else None,
                           "looks_empty": mean < 8})
        elif p.suffix.lower() in AUDIO_EXT:
            r = subprocess.run(["ffmpeg", "-hide_banner", "-t", "600", "-i", str(p), "-af", "volumedetect", "-f", "null", "-"],
                               capture_output=True, text=True)
            mv = [ln.split(":")[1].strip() for ln in r.stderr.splitlines() if "mean_volume" in ln]
            audios.append({"file": rel, "mean_volume_first_10min": mv[0] if mv else None})
    return {"videos": videos, "audio": audios}


def prepare_source(folder: Path, program: str, audio: str, out: Path) -> Path:
    """Program video + the chosen microphone as one MP4 (video copied, audio AAC 192k)."""
    prog = inside(folder, program)
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(prog)]
    if audio:
        cmd += ["-i", str(inside(folder, audio)), "-map", "0:v:0", "-map", "1:a:0"]
    else:
        cmd += ["-map", "0:v:0", "-map", "0:a:0"]
    cmd += ["-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", str(out)]
    subprocess.run(cmd, check=True)
    return out


def _gray_frames(path: Path, fps: float) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-r", f"{fps}", "-vf",
                          f"scale={THUMB_W}:{THUMB_H},format=gray", "-f", "rawvideo", "-"],
                         capture_output=True, check=True).stdout
    n = len(raw) // (THUMB_W * THUMB_H)
    return np.frombuffer(raw[: n * THUMB_W * THUMB_H], np.uint8).reshape(n, THUMB_H, THUMB_W)


def _mean_abs_diff(a: np.ndarray, b: np.ndarray, chunk: int = 4096) -> np.ndarray:
    n = min(len(a), len(b))
    out = np.full(len(a), 1e9)
    for s in range(0, n, chunk):
        e = min(n, s + chunk)
        out[s:e] = np.abs(a[s:e].astype(np.int16) - b[s:e].astype(np.int16)).mean(axis=(1, 2))
    return out


def label_program(folder: Path, cfg: dict, log=print) -> list[str]:
    """One label per program frame: a camera key from cfg["cams"], "comp" (slide composite) or "x" (other)."""
    prog = inside(folder, cfg["program"])
    info = probe(prog)
    fps = round(info["fps"] or 25)
    log(f"labelling cameras: reading the program ({info['duration'] / 60:.0f} min)")
    P = _gray_frames(prog, fps)
    C = {}
    for key, rel in cfg["cams"].items():
        log(f"labelling cameras: reading camera {key}")
        C[key] = _gray_frames(inside(folder, rel), fps)
    det = cfg.get("detect")
    box = None
    if det:
        x0, y0, x1, y1 = det["box"]
        sx, sy = THUMB_W / info["width"], THUMB_H / info["height"]
        box = (max(0, int(x0 * sx)), max(0, int(y0 * sy)), max(1, int(round(x1 * sx))), max(1, int(round(y1 * sy))))
    threshold = float(cfg.get("match_threshold", 6))
    keys = list(C)
    diffs = np.stack([_mean_abs_diff(P, C[k]) for k in keys])  # cams x frames
    best = diffs.argmin(axis=0)
    best_d = diffs.min(axis=0)
    labels = []
    for i in range(len(P)):
        lab = keys[best[i]] if best_d[i] < threshold else "x"
        if lab == "x" and box:
            x0, y0, x1, y1 = box
            band = P[i, y0:y1, x0:x1].astype(np.float32)
            if band.mean() < det.get("max_luma", 45) and band.std() < det.get("max_std", 12):
                lab = "comp"
        labels.append(lab)
    counts = {k: labels.count(k) for k in set(labels)}
    log("camera labels: " + ", ".join(f"{k} {v / fps / 60:.1f} min" for k, v in sorted(counts.items())))
    return labels


class IsoCropper(Cropper):
    """9:16 crop from the camera files, following what the program showed."""

    def __init__(self, folder: Path, cfg: dict, labels: list[str], audio_source: Path,
                 speaker_only_until: float = 0.0, log=print):
        self.folder = folder
        self.cams = {k: inside(folder, v) for k, v in cfg["cams"].items()}
        self.front = str(cfg.get("front") or next(iter(self.cams)))
        if self.front not in self.cams:
            raise ValueError(f"front camera {self.front} is not in cams")
        self.slide = inside(folder, cfg["slide"]) if cfg.get("slide") else None
        self.labels = labels
        self._audio = audio_source
        info = probe(self.cams[self.front])
        self.src = self.cams[self.front]
        self.W, self.H = info["width"], info["height"]
        self.fps = int(round(info["fps"] or 25))
        self.layout = None
        self.speaker_only_until = speaker_only_until
        self.follow = "face"
        self.log = log
        self.vertical = False
        self.win_w = min(self.W, int(round(self.H * 9 / 16)) // 2 * 2)
        self.top_h = int(round(self.H * 960 / 1080))
        self.top_w = int(round(self.top_h * OUT_W / TOP_OUT_H))

    @property
    def audio_src(self) -> Path:
        return self._audio

    def frames_of(self, path: Path, start, dur):
        p = subprocess.Popen(["ffmpeg", "-v", "error", "-ss", f"{start}", "-t", f"{dur}", "-i", str(path),
                              "-r", str(self.fps), "-f", "rawvideo", "-pix_fmt", "bgr24",
                              "-vf", f"scale={self.W}:{self.H}", "-"], stdout=subprocess.PIPE)
        size = self.W * self.H * 3
        while True:
            buf = p.stdout.read(size)
            if len(buf) < size:
                break
            yield np.frombuffer(buf, np.uint8).reshape(self.H, self.W, 3)
        p.stdout.close()
        p.wait()

    def label(self, g: int) -> str:
        L = self.labels
        g = min(max(g, 0), len(L) - 1)
        lab = L[g]
        if lab in self.cams or lab == "comp":
            return lab
        for d in (1, -1, 2, -2):  # one-frame glitches inside a camera run: take the neighbour's label
            n = L[min(max(g + d, 0), len(L) - 1)]
            if n in self.cams or n == "comp":
                return n
        return self.front

    def render_range(self, start, end, path, offset, extra):
        dur = end - start + extra + 1.0 / self.fps
        g0 = int(round(start * self.fps))
        n = int(np.ceil(dur * self.fps))
        labs = [self.label(g0 + i) for i in range(n)]
        src = [self.front if l == "comp" else l for l in labs]
        used = sorted(set(src))
        use_slide = self.slide is not None and "comp" in labs

        readers = {c: self.frames_of(self.cams[c], start, dur) for c in used}
        fx, fy = [], []
        for i in range(n):
            fr = {c: next(readers[c], None) for c in used}
            f = fr[src[i]]
            if f is None:
                n = i
                break
            small = cv2.resize(f, (640, max(2, int(round(self.H * 640 / self.W)))))
            c = _face(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), 640 / self.W)
            fx.append(None if c is None else c[0])
            fy.append(None if c is None else c[1])
        for r in readers.values():
            r.close()
        labs, src = labs[:n], src[:n]
        cuts = [0] + [i for i in range(1, n) if src[i] != src[i - 1]] + [n]
        px, py = np.zeros(n), np.zeros(n)
        for a, b in zip(cuts, cuts[1:]):
            if b > a:
                px[a:b] = _smooth(fx[a:b], self.W / 2, 70 * self.W / 1920, self.fps)
                py[a:b] = _smooth(fy[a:b], 0.33 * self.H, 45 * self.H / 1080, self.fps)

        readers = {c: self.frames_of(self.cams[c], start, dur) for c in used}
        slide = self.frames_of(self.slide, start, dur) if use_slide else None
        enc = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24",
                                "-s", f"{OUT_W}x{OUT_H}", "-r", str(self.fps), "-i", "-", "-c:v", "libx264",
                                "-crf", "14", "-preset", "medium", "-pix_fmt", "yuv420p", str(path)],
                               stdin=subprocess.PIPE)
        modes = []
        for i in range(n):
            fr = {c: next(readers[c], None) for c in used}
            sf = next(slide, None) if slide is not None else None
            f = fr[src[i]]
            if f is None:
                break
            stack = labs[i] == "comp" and sf is not None and offset + i / self.fps >= self.speaker_only_until
            modes.append(stack)
            if stack:
                x0 = int(np.clip(px[i] - self.top_w / 2, 0, self.W - self.top_w))
                y0 = int(np.clip(py[i] - 0.36 * self.top_h, 0, self.H - self.top_h))
                top = cv2.resize(f[y0:y0 + self.top_h, x0:x0 + self.top_w], (OUT_W, TOP_OUT_H), interpolation=cv2.INTER_LANCZOS4)
                bot = cv2.resize(sf, (OUT_W, BOT_OUT_H), interpolation=cv2.INTER_AREA)
                out = np.vstack([top, bot])
            else:
                x0 = int(np.clip(px[i] - self.win_w / 2, 0, self.W - self.win_w))
                out = cv2.resize(f[:, x0:x0 + self.win_w], (OUT_W, OUT_H), interpolation=cv2.INTER_LANCZOS4)
            enc.stdin.write(np.ascontiguousarray(out).tobytes())
        for r in list(readers.values()) + ([slide] if slide is not None else []):
            r.close()
        enc.stdin.close()
        enc.wait()
        self.log(f"  range {start:.2f}-{end:.2f}: {len(modes)} frames, cameras {', '.join(used)}, "
                 f"slide {sum(modes) / max(1, len(modes)):.0%}")
        return [i / self.fps for i in range(1, len(modes)) if src[i] != src[i - 1] or modes[i] != modes[i - 1]]


def load_or_label(job_dir: Path, folder: Path, cfg: dict, log=print) -> list[str]:
    key = json.dumps({k: cfg.get(k) for k in ("program", "cams", "detect", "match_threshold")}, sort_keys=True)
    cache = job_dir / "src" / "camera_labels.json"
    if cache.exists():
        data = json.loads(cache.read_text())
        if data.get("key") == key:
            return data["labels"]
    labels = label_program(folder, cfg, log)
    cache.write_text(json.dumps({"key": key, "labels": labels}))
    return labels

"""Smooth 9:16 reframe of planned ranges straight from the source video.

- Camera shots: a full-height 9:16 window that follows the speaker's face. Inside each shot the
  face path is median-filtered, Gaussian-smoothed (~0.8 s) and frozen when it moves less than a
  dead zone, so the frame glides instead of twitching.
- Optional slide/picture-in-picture composites (`layout`): the speaker panel on top and the whole
  slide panel below. Before `speaker_only_until` output seconds (while the hook is up) only the
  speaker is shown, full frame.
- Vertical sources are scaled to cover 1080x1920.
Ranges join with crossfades at the same output offsets as SupoClip, so caption timings hold. The
last range keeps its room-sound tail and fades the audio out (never a hard cut).

layout = {"speaker": [x0,y0,x1,y1], "slide": [x0,y0,x1,y1],
          "detect": {"box": [x0,y0,x1,y1], "max_luma": 40, "max_std": 12}}
`detect` marks a frame as a composite when that box is dark and uniform (the composite's
background). Without `detect` every frame inside the layout is treated as a composite.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

from .media import crossfade_for, even, probe

OUT_W, OUT_H = 1080, 1920
TOP_OUT_H, BOT_OUT_H = 1316, 604

_cascades = None


# ---- bit depth: 8-bit sources are read as bgr24; 10-bit+ sources as bgr48 (16 bits per channel), so the
# crop never rounds the picture to 8 bits. Their intermediate is lossless 10-bit 4:2:2.

def raw_fmt(deep: bool) -> tuple[str, int, type]:
    return ("bgr48le", 6, np.uint16) if deep else ("bgr24", 3, np.uint8)


def enc_args(deep: bool) -> list[str]:
    if deep:
        return ["-c:v", "libx264", "-qp", "0", "-preset", "veryfast", "-pix_fmt", "yuv422p10le"]
    return ["-c:v", "libx264", "-crf", "14", "-preset", "medium", "-pix_fmt", "yuv420p"]


def to8(img):
    """8-bit copy for face detection and shot signatures (never for the picture itself)."""
    return (img >> 8).astype(np.uint8) if img.dtype == np.uint16 else img


def read_frames(path, start, dur, fps, W, H, deep, scale=False):
    pix, bpp, dtype = raw_fmt(deep)
    vf = ["-vf", f"scale={W}:{H}"] if scale else []
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-ss", f"{start}", "-t", f"{dur}", "-i", str(path),
                          "-r", str(fps), *vf, "-f", "rawvideo", "-pix_fmt", pix, "-"], stdout=subprocess.PIPE)
    size = W * H * bpp
    try:
        while True:
            buf = p.stdout.read(size)
            if len(buf) < size:
                break
            yield np.frombuffer(buf, dtype).reshape(H, W, 3)
    finally:
        p.stdout.close()
        p.wait()


def encoder(path, fps, deep):
    pix = raw_fmt(deep)[0]
    return subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", pix,
                             "-s", f"{OUT_W}x{OUT_H}", "-r", str(fps), "-i", "-", *enc_args(deep), str(path)],
                            stdin=subprocess.PIPE)


def _faces():
    global _cascades
    if _cascades is None:
        _cascades = [cv2.CascadeClassifier(cv2.data.haarcascades + n)
                     for n in ("haarcascade_frontalface_default.xml", "haarcascade_profileface.xml")]
    return _cascades


def _face(gray, scale):
    best = None
    for i, c in enumerate(_faces()):
        for flip in ((False, True) if i == 1 else (False,)):
            g = cv2.flip(gray, 1) if flip else gray
            for (x, y, w, h) in c.detectMultiScale(g, 1.1, 5, minSize=(24, 24)):
                if flip:
                    x = g.shape[1] - x - w
                if best is None or w * h > best[2] * best[3]:
                    best = (x, y, w, h)
    if best is None:
        return None
    x, y, w, h = best
    return ((x + w / 2) / scale, (y + h / 2) / scale)


def _smooth(values, default, dead, fps):
    v = np.array([np.nan if x is None else x for x in values], float)
    if len(v) == 0:
        return v
    if np.all(np.isnan(v)):
        return np.full(len(v), default)
    idx = np.arange(len(v))
    ok = ~np.isnan(v)
    v = np.interp(idx, idx[ok], v[ok])
    k = 9
    pad = np.pad(v, k // 2, mode="edge")
    v = np.array([np.median(pad[i:i + k]) for i in range(len(v))])
    if v.max() - v.min() < dead:
        return np.full(len(v), float(np.median(v)))
    sigma = 0.8 * fps
    r = int(3 * sigma)
    kern = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
    kern /= kern.sum()
    return np.convolve(np.pad(v, r, mode="edge"), kern, mode="valid")


def _shots(sigs):
    cuts = [0]
    for i in range(1, len(sigs)):
        if np.abs(sigs[i] - sigs[i - 1]).mean() > 28 or sigs[i][0] != sigs[i - 1][0]:
            cuts.append(i)
    cuts.append(len(sigs))
    return [(a, b) for a, b in zip(cuts, cuts[1:]) if b > a]


class Cropper:
    def __init__(self, src: Path, layout: dict | None = None, speaker_only_until: float = 0.0,
                 follow: str = "face", log=print, deep: bool = False):
        self.deep = deep
        self.src = Path(src)
        info = probe(self.src)
        self.W, self.H = info["width"], info["height"]
        self.fps = int(round(min(60.0, max(1.0, info["fps"] or 30.0))))
        self.layout = layout
        self.speaker_only_until = speaker_only_until
        self.follow = follow
        self.log = log
        self.vertical = self.W / self.H <= 9 / 16 + 0.01
        self.win_w = min(self.W, even(self.H * 9 / 16))
        if layout:
            spk = layout["speaker"]
            self.top_h = int(round((spk[2] - spk[0]) * TOP_OUT_H / OUT_W))
            self.so_w = int(round((spk[3] - spk[1]) * OUT_W / OUT_H))

    def frames(self, start, dur):
        return read_frames(self.src, start, dur, self.fps, self.W, self.H, self.deep)

    def is_composite(self, f):
        if not self.layout:
            return False
        det = self.layout.get("detect")
        if not det:
            return True
        x0, y0, x1, y1 = det["box"]
        band = cv2.cvtColor(to8(f[y0:y1, x0:x1]), cv2.COLOR_BGR2GRAY)
        return band.mean() < det.get("max_luma", 40) and band.std() < det.get("max_std", 12)

    def cover(self, f):
        """Vertical source: scale to cover 1080x1920 and centre-crop."""
        s = max(OUT_W / self.W, OUT_H / self.H)
        big = cv2.resize(f, (max(OUT_W, round(self.W * s)), max(OUT_H, round(self.H * s))), interpolation=cv2.INTER_LANCZOS4)
        y0 = (big.shape[0] - OUT_H) // 2
        x0 = (big.shape[1] - OUT_W) // 2
        return big[y0:y0 + OUT_H, x0:x0 + OUT_W]

    def render_range(self, start, end, path, offset, extra):
        dur = end - start + extra + 1.0 / self.fps
        modes, centers, centers_x, sigs = [], [], [], []
        small_w = 640
        small_h = max(2, int(round(self.H * small_w / self.W)))
        for f in self.frames(start, dur):
            comp = self.is_composite(f)
            modes.append(comp)
            if self.vertical or self.follow != "face":
                small = to8(cv2.resize(f, (small_w, small_h)))
                centers.append(None)
                centers_x.append(None)
            elif comp:
                spk = self.layout["speaker"]
                region = f[spk[1]:spk[3], spk[0]:spk[2]]
                small = to8(cv2.resize(region, None, fx=0.5, fy=0.5))
                c = _face(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), 0.5)
                centers.append(None if c is None else c[1] + spk[1])
                centers_x.append(None if c is None else c[0] + spk[0])
            else:
                small = to8(cv2.resize(f, (small_w, small_h)))
                c = _face(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), small_w / self.W)
                centers.append(None if c is None else c[0])
                centers_x.append(None)
            sig = cv2.resize(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), (32, 18)).astype(float).ravel()
            sigs.append(np.concatenate([[1000.0 if comp else 0.0], sig]))

        path_v = np.zeros(len(modes))
        path_x = np.zeros(len(modes))
        for a, b in _shots(sigs):
            if modes[a]:
                spk = self.layout["speaker"]
                path_v[a:b] = _smooth(centers[a:b], spk[1] + 0.35 * (spk[3] - spk[1]), 45, self.fps)
                path_x[a:b] = _smooth(centers_x[a:b], (spk[0] + spk[2]) / 2, 40, self.fps)
            else:
                path_v[a:b] = _smooth(centers[a:b], self.W / 2, 70 * self.W / 1920, self.fps)

        enc = encoder(path, self.fps, self.deep)
        for i, f in enumerate(self.frames(start, dur)):
            if i >= len(modes):
                break
            if self.vertical:
                out = self.cover(f)
            elif modes[i]:
                spk, sld = self.layout["speaker"], self.layout["slide"]
                if offset + i / self.fps < self.speaker_only_until:
                    x0 = int(np.clip(path_x[i] - self.so_w / 2, spk[0], spk[2] - self.so_w))
                    big = cv2.resize(f[spk[1]:spk[3], x0:x0 + self.so_w], (OUT_W, OUT_H), interpolation=cv2.INTER_LANCZOS4)
                    out = cv2.addWeighted(big, 1.35, cv2.GaussianBlur(big, (0, 0), 2.2), -0.35, 0)
                else:
                    top_y = int(np.clip(path_v[i] - 0.36 * self.top_h, spk[1], spk[3] - self.top_h))
                    top = cv2.resize(f[top_y:top_y + self.top_h, spk[0]:spk[2]], (OUT_W, TOP_OUT_H),
                                     interpolation=cv2.INTER_LANCZOS4)
                    bot = cv2.resize(f[sld[1]:sld[3], sld[0]:sld[2]], (OUT_W, BOT_OUT_H), interpolation=cv2.INTER_AREA)
                    out = np.vstack([top, bot])
            else:
                x0 = int(np.clip(path_v[i] - self.win_w / 2, 0, self.W - self.win_w))
                out = cv2.resize(f[:, x0:x0 + self.win_w], (OUT_W, OUT_H), interpolation=cv2.INTER_LANCZOS4)
            enc.stdin.write(np.ascontiguousarray(out).tobytes())
        enc.stdin.close()
        enc.wait()
        share = sum(modes) / max(1, len(modes))
        self.log(f"  range {start:.2f}-{end:.2f}: {len(modes)} frames" + (f", composite {share:.0%}" if self.layout else ""))
        return [i / self.fps for i in range(1, len(modes)) if modes[i] != modes[i - 1]]

    @property
    def audio_src(self) -> Path:
        return self.src

    def run(self, ranges: list[dict], out: Path) -> dict:
        """Render the ranges to `out`. Returns {"duration": s, "layout_switches": [output seconds]}."""
        xf = crossfade_for([(r["start"], r["end"]) for r in ranges])
        tail = float(ranges[-1].get("tail", 0.0))
        n = len(ranges)
        switches = []
        with tempfile.TemporaryDirectory(prefix="crop-") as tmp:
            parts = []
            for i, r in enumerate(ranges):
                p = Path(tmp) / f"part{i}.mp4"
                for t in self.render_range(r["start"], r["end"], p, r["offset"], xf if i < n - 1 else tail):
                    switches.append(round(r["offset"] + t, 2))
                parts.append(p)

            total = ranges[-1]["offset"] + ranges[-1]["end"] - ranges[-1]["start"] + tail
            inputs = sum((["-i", str(p)] for p in parts), [])
            chain, last = [], "[0:v]"
            for i in range(1, n):
                if xf > 0:
                    chain.append(f"{last}[{i}:v]xfade=transition=fade:duration={xf}:offset={ranges[i]['offset']}[v{i}]")
                else:
                    chain.append(f"{last}[{i}:v]concat=n=2:v=1:a=0[v{i}]")
                last = f"[v{i}]"
            chain.append(f"{last}trim=0:{total:.3f},setpts=PTS-STARTPTS[vout]")
            # audio: each range at exactly its output offset; overlapping fades make the crossfades
            audio_inputs = []
            for i, r in enumerate(ranges):
                d = r["end"] - r["start"] + (xf if i < n - 1 else tail)
                audio_inputs += ["-ss", f"{r['start']:.3f}", "-t", f"{d:.3f}", "-i", str(self.audio_src)]
                f = f"[{n + i}:a]asetpts=PTS-STARTPTS"
                if i > 0 and xf:
                    f += f",afade=t=in:d={xf}"
                if i < n - 1 and xf:
                    f += f",afade=t=out:st={d - xf:.3f}:d={xf}"
                elif i == n - 1 and "fade_from" in r:
                    st = min(max(0.0, r["fade_from"] - r["start"]), d - 0.12)
                    f += f",afade=t=out:st={st:.3f}:d={d - st:.3f}:curve=qsin"
                ms = int(round(r["offset"] * 1000))
                chain.append(f + f",adelay={ms}|{ms}[a{i}]")
            chain.append("".join(f"[a{i}]" for i in range(n))
                         + f"amix=inputs={n}:normalize=0:duration=longest,atrim=0:{total:.3f}[aout]")
            subprocess.run(["ffmpeg", "-v", "error", "-y", *inputs, *audio_inputs, "-filter_complex", ";".join(chain),
                            "-map", "[vout]", "-map", "[aout]", *enc_args(self.deep),
                            "-c:a", "aac", "-b:a", "192k", str(out)], check=True)
        return {"duration": round(total, 3), "layout_switches": switches}


if __name__ == "__main__":  # python -m engine.crop <source> <ranges.json> <out.mp4> [layout.json] [speaker_only_until]
    src, rpath, out = sys.argv[1:4]
    lay = json.load(open(sys.argv[4])) if len(sys.argv) > 4 and sys.argv[4] not in ("", "-") else None
    so = float(sys.argv[5]) if len(sys.argv) > 5 else 0.0
    print(Cropper(Path(src), lay, so).run(json.load(open(rpath)), Path(out)))

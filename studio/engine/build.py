"""Build one HyperFrames project per clip from a style + a job.

A project is `<job>/clips/<id>/index.html` + `assets/` (the cropped clip, fonts, gsap, logo).
HyperFrames then renders it to MP4 (see render.py).
"""
from __future__ import annotations

import html
import json
import shutil
from pathlib import Path

ENGINE = Path(__file__).parent
GSAP_JS = Path("/usr/local/lib/node_modules/gsap/dist/gsap.min.js")


def esc(s) -> str:
    return html.escape(str(s), quote=True)


def r2(n: float) -> float:
    return round(float(n) * 100) / 100


def find_file(name: str, dirs: list[Path]) -> Path:
    for d in dirs:
        p = d / name
        if p.is_file():
            return p
    raise FileNotFoundError(f"{name} not found in " + ", ".join(str(d) for d in dirs))


def end_card_has_content(style: dict, job: dict, clip: dict) -> bool:
    ec = style["endCard"]
    return bool(job.get("endTitle", ec.get("title")) or job.get("endSubtitle", ec.get("subtitle"))
                or job.get("endPills", ec.get("pills")) or clip.get("logo", job.get("logo", ec.get("logo"))))


def timing(style: dict, clip: dict, duration: float, tail: float) -> dict:
    """Where the hook ends, where the end card starts and how long the film is."""
    end = style["endCard"]
    max_s = float(style["output"].get("maxSeconds") or 0)
    hook_end = float(clip.get("hookEnd", style["hook"]["duration"]))
    if end["enabled"]:
        end_start = r2(duration - 0.3)
        end_dur = float(end["duration"])
        if max_s:
            end_dur = max(2.0, min(end_dur, max_s - end_start))
        total = r2(end_start + end_dur)
    else:
        end_start, end_dur = None, 0.0
        total = r2(duration + tail)
        if max_s:
            total = min(total, max_s)
    if max_s and total > max_s + 0.01:
        raise ValueError(f"clip {clip['id']}: {total}s is longer than the style's maxSeconds ({max_s}s); "
                         "shorten its blocks")
    return {"hookEnd": hook_end, "endStart": end_start, "endDur": r2(end_dur), "total": total}


def apply_fixes(raw: list[dict], clip: dict) -> tuple[list[dict], list[list[int]], list[int]]:
    """fix: {index: "new text"}; "" drops the word. emph/punch indices refer to the original list."""
    fixes = {int(k): v for k, v in (clip.get("fix") or {}).items()}
    remap, words = {}, []
    for i, w in enumerate(raw):
        text = fixes.get(i, w["text"])
        if text == "":
            continue
        remap[i] = len(words)
        words.append({**w, "text": text})

    def m(i: int) -> int:
        i = int(i)
        while i not in remap and i > 0:
            i -= 1
        return remap.get(i, 0)

    emph = []
    for e in clip.get("emph") or []:
        e = [e] if isinstance(e, int) else list(e)
        emph.append([m(e[0]), m(e[-1])])
    punch = [m(i) for i in clip.get("punch") or []]
    return words, emph, punch


def build_clip(job_dir: Path, job: dict, style: dict, clip: dict, plan: dict,
               font_dirs: list[Path], asset_dirs: list[Path]) -> Path:
    cid = clip["id"]
    crop = job_dir / "src" / f"{cid}.crop.mp4"
    proxy = job_dir / "src" / f"{cid}.proxy.mp4"
    page_video = proxy if proxy.exists() else crop  # 10-bit jobs: the browser gets an 8-bit copy
    if not crop.exists():
        raise FileNotFoundError(f"clip {cid} has not been cropped yet")
    duration = float(plan["duration"])
    tail = float(plan["ranges"][-1].get("tail", 0.0))
    if style["endCard"]["enabled"] and not end_card_has_content(style, job, clip):
        # an end card with nothing on it is just a dark screen: leave it out
        style = {**style, "endCard": {**style["endCard"], "enabled": False}}
    t = timing(style, clip, duration, tail)
    words, emph, punch = apply_fixes(plan["words"], clip)

    out = job_dir / "clips" / cid
    assets = out / "assets"
    if out.exists():
        shutil.rmtree(out)
    assets.mkdir(parents=True)
    shutil.copyfile(GSAP_JS, assets / "gsap.min.js")
    fd, ft = style["fonts"]["display"], style["fonts"]["text"]
    for f in {fd["file"], ft["file"]}:
        shutil.copyfile(find_file(f, font_dirs), assets / f)
    # hard link the crop when possible (same volume), else copy
    try:
        (assets / "clip.mp4").hardlink_to(page_video)
    except OSError:
        shutil.copyfile(page_video, assets / "clip.mp4")

    hook, ec, fx, cap = style["hook"], style["endCard"], style["effects"], style["captions"]
    colors = style["colors"]
    end_limit = t["endStart"] if t["endStart"] is not None else t["total"]

    # ---- cuts (light leaks + zoom punch) ----
    cuts = [float(c) for c in (clip.get("cuts") if clip.get("cuts") is not None else plan.get("cuts", []))]
    cuts = [c for c in cuts if 0.2 < c < end_limit - 0.2]
    leaks = "\n".join(
        f'  <div id="leak{i}" class="leak clip" data-start="{r2(max(0, c - 0.1))}" data-duration="0.65" data-track-index="3"></div>'
        for i, c in enumerate(cuts)) if fx["lightLeak"] else ""

    # ---- hook ----
    hook_on = bool(hook["enabled"]) and bool(clip.get("hookLines") or clip.get("hookAccent"))
    hook_html = ""
    if hook_on:
        lines = "".join(f'<span class="mask"><span class="line">{esc(l)}</span></span>' for l in clip.get("hookLines") or [])
        scrim = (f'  <div id="hookscrim" class="clip" data-start="0" data-duration="{t["hookEnd"]}" data-track-index="4"></div>\n'
                 if hook.get("scrim", True) else '  <div id="hookscrim"></div>\n')
        hook_html = (scrim +
                     f'  <div id="hook" class="clip" data-start="0" data-duration="{t["hookEnd"]}" data-track-index="5">\n'
                     f'    <div class="sticker">{esc(clip.get("sticker", job.get("sticker", hook.get("sticker", ""))))}</div>\n'
                     f'    <div class="lines">{lines}</div>\n'
                     f'    <div class="accent">{esc(clip.get("hookAccent", ""))}</div>\n  </div>')

    # ---- name tags ----
    nt = style["nameTag"]
    tags = []
    for g in clip.get("tags", job.get("tags", [])) or []:
        g = {"text": g} if isinstance(g, str) else dict(g)
        start = float(g.get("start", nt["start"]))
        tags.append({"text": g["text"], "tone": g.get("tone", nt["tone"]), "top": g.get("top", nt["top"]),
                     "start": start, "dur": r2(min(end_limit - start, float(g.get("dur", nt.get("duration") or 1e9))))})
    tags = [g for g in tags if g["dur"] > 0.6]
    tags_html = "\n".join(
        f'  <div id="tag{i}" class="tag {esc(g["tone"])} clip" style="top: {int(g["top"])}px" data-start="{g["start"]}" '
        f'data-duration="{g["dur"]}" data-track-index="6">{esc(g["text"])}</div>' for i, g in enumerate(tags))

    # ---- cards ----
    cards = clip.get("cards") or []
    cards_html = "\n".join(
        f'  <div id="card{i}" class="stick clip" style="top: {int(k.get("top", 300))}px" data-start="{k["start"]}" '
        f'data-duration="{k["dur"]}" data-track-index="{8 + i}">\n'
        f'    <div class="ref">{esc(k.get("ref", ""))}</div><div class="quote">{esc(k["quote"])}</div>\n  </div>'
        for i, k in enumerate(cards))

    # ---- end card ----
    end_html = ""
    if t["endStart"] is not None:
        logo = clip.get("logo", job.get("logo", ec.get("logo")))
        img = ""
        if logo:
            shutil.copyfile(find_file(logo, asset_dirs), assets / Path(logo).name)
            img = f'<img src="./assets/{esc(Path(logo).name)}" alt="">'
        pills = job.get("endPills", ec.get("pills")) or []
        pills_html = "".join(f'<div class="pill {"w" if i % 2 == 0 else "l"}">{esc(p)}</div>' for i, p in enumerate(pills[:2]))
        end_html = (
            f'  <div id="endwipe" class="clip" data-start="{t["endStart"]}" data-duration="{t["endDur"]}" data-track-index="20"></div>\n'
            f'  <div id="endcard" class="clip" data-start="{t["endStart"]}" data-duration="{t["endDur"]}" data-track-index="21">\n'
            f'    {img}\n    <div class="big">{esc(job.get("endTitle", ec.get("title", "")))}</div>\n'
            f'    <div class="it">{esc(job.get("endSubtitle", ec.get("subtitle", "")))}</div>\n'
            f'    <div class="pills">{pills_html}</div>\n  </div>')

    cfg = {"total": t["total"], "hookEnd": t["hookEnd"], "endStart": t["endStart"], "cuts": cuts,
           "tags": [{"start": g["start"], "dur": g["dur"]} for g in tags],
           "cards": [{"start": k["start"], "dur": k["dur"]} for k in cards],
           "grain": bool(fx["grain"]), "leak": bool(fx["lightLeak"]), "punch": bool(fx["zoomPunch"]),
           "hook": hook_on, "endCard": t["endStart"] is not None}

    captions = ""
    if cap["enabled"] and words:
        c = {"words": words, "emph": emph, "punch": punch if fx["zoomPunch"] else [], "animation": cap["animation"],
             "top": clip.get("capTop", cap["top"]), "clipEnd": min(duration, end_limit),
             "maxWords": int(cap["maxWords"]), "maxChars": int(cap["maxChars"]),
             "emphColor": colors["emphasis"], "captionColor": colors["caption"]}
        captions = (f"<script>window.__CAP = {json.dumps(c, ensure_ascii=False)};</script>\n"
                    + (ENGINE / "captions.html").read_text(encoding="utf-8")
                    .replace("__CLIP_DUR__", str(r2(min(duration, end_limit))))
                    .replace("__CAP_SIZE__", str(int(cap["size"])))
                    .replace("__CAP_EMPH_SIZE__", str(int(cap["emphasisSize"])))
                    .replace("__CAP_WEIGHT__", str(int(cap.get("weight", ft.get("weight", 700)))))
                    .replace("__CAP_CASE__", "uppercase" if cap.get("uppercase") else "none"))

    video_dur = r2(min(t["total"], duration + tail))
    page = (ENGINE / "template.html").read_text(encoding="utf-8")
    repl = {
        "__DISPLAY_FONT__": esc(fd["file"]), "__TEXT_FONT__": esc(ft["file"]),
        "__DISPLAY_WEIGHT__": str(int(fd.get("weight", 800))), "__DISPLAY_STRETCH__": str(fd.get("stretch", "100%")),
        "__DISPLAY_CASE__": "uppercase" if fd.get("uppercase", True) else "none",
        "__ACCENT_CASE__": "uppercase" if hook.get("accentUppercase") else "none",
        "__C_BACKGROUND__": colors["background"], "__C_TEXT__": colors["text"], "__C_ACCENT__": colors["accent"],
        "__C_ON_ACCENT__": colors["onAccent"], "__C_CARD__": colors["card"], "__C_SHADOW__": colors["shadow"],
        "__C_CAPTION__": colors["caption"], "__C_EMPH__": colors["emphasis"],
        "__HOOK_TOP__": str(int(clip.get("hookTop", hook["top"]))),
        "__HOOK_LINE_SIZE__": str(int(hook["lineSize"])), "__HOOK_ACCENT_SIZE__": str(int(hook["accentSize"])),
        "__END_TITLE_SIZE__": str(int(ec.get("titleSize", 150))),
        "__EXTRA_CSS__": style.get("css", ""),
        "__TOTAL__": str(t["total"]), "__FPS__": str(int(style["output"]["fps"])), "__VIDEO_DUR__": str(video_dur),
        "__VIGNETTE__": (f'  <div id="vignette" class="clip" data-start="0" data-duration="{r2(min(duration, end_limit))}" '
                         'data-track-index="1"></div>') if fx["vignette"] else "",
        "__GRAIN__": (f'  <div id="grain" class="clip" data-start="0" data-duration="{t["total"]}" data-track-index="2"></div>'
                      if fx["grain"] else ""),
        "__LEAKS__": leaks, "__HOOK__": hook_html, "__TAGS__": tags_html, "__CARDS__": cards_html, "__ENDCARD__": end_html,
        "__CFG__": json.dumps(cfg), "__CAPTIONS__": captions,
    }
    # Style values first (also inside the caption engine), then the blocks that carry user text, so text
    # that happens to contain a placeholder name is never expanded.
    blocks = ("__LEAKS__", "__HOOK__", "__TAGS__", "__CARDS__", "__ENDCARD__", "__CAPTIONS__")
    simple = {k: v for k, v in repl.items() if k not in blocks}
    for k in sorted(simple, key=len, reverse=True):
        page = page.replace(k, simple[k])
        repl["__CAPTIONS__"] = repl["__CAPTIONS__"].replace(k, simple[k]) if k != "__CFG__" else repl["__CAPTIONS__"]
    for k in blocks:
        page = page.replace(k, repl[k], 1)
    (out / "index.html").write_text(page, encoding="utf-8")

    if plan.get("deep"):
        # 10-bit jobs: the same page with the footage hidden and a transparent background. HyperFrames renders
        # it with alpha and render.py lays it over the 10-bit crop, so the footage never passes through the
        # browser's 8-bit video path. Effects that blend with the footage move to ffmpeg (grain, zoom punch);
        # light leaks are drawn as a soft normal-blend flash instead of a screen blend.
        overlay_css = ("html, body, #root { background: transparent !important; }\n"
                       "  #clip { visibility: hidden !important; }\n"
                       "  #grain { display: none !important; }\n"
                       "  .leak { mix-blend-mode: normal !important; filter: opacity(0.45); }\n")
        (out / "overlay.html").write_text(page.replace("</style>", overlay_css + "</style>", 1), encoding="utf-8")
        zoom = []
        if fx["zoomPunch"]:
            zoom += [{"kind": "cut", "t": c} for c in cuts]
            zoom += [{"kind": "word", "t": round(words[i]["start"] - 0.04, 3)} for i in punch if i < len(words)]
        (out / "motion.json").write_text(json.dumps({
            "total": t["total"], "video": video_dur, "grain": bool(fx["grain"]), "zoom": zoom}), encoding="utf-8")
    return out

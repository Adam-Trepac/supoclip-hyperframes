"""Turn hand-picked source blocks into clip ranges + caption word timings.

Each block [a, b] (source seconds) keeps the words that start inside it. Pauses longer than
`max_gap` between words are cut, leaving a short breath around each word. The last range keeps
up to END_TAIL_MAX seconds of room sound after the last word, which the crop step fades out
under the end card, so a clip never ends on a hard audio cut.
"""
from __future__ import annotations

from .media import normalize_ranges, output_offsets, words_for_ranges

LEAD, TAIL = 0.12, 0.28
END_TAIL_MAX = 1.2


def plan_clip(all_words: list[dict], blocks: list[list[float]], max_gap: float = 1.0) -> dict:
    """Returns {"ranges": [{start, end, offset, (tail, fade_from)}], "words": [...], "duration": s}."""
    if not blocks:
        raise ValueError("a clip needs at least one block [start, end] in source seconds")

    def bounds(i: int) -> tuple[float, float]:
        w = all_words[i]
        prev_end = all_words[i - 1]["end"] if i > 0 else -1e9
        next_start = all_words[i + 1]["start"] if i + 1 < len(all_words) else 1e9
        return (max(w["start"] - LEAD, min(prev_end + 0.03, w["start"] - 0.02)),
                min(w["end"] + TAIL, max(next_start - 0.03, w["end"] + 0.05)))

    ranges: list[tuple[float, float]] = []
    last_idx = None
    for a, b in blocks:
        idx = [i for i, w in enumerate(all_words) if a - 0.05 <= w["start"] <= b]
        if not idx:
            raise ValueError(f"no spoken words between {a} and {b} s")
        cur = list(bounds(idx[0]))
        for p, i in zip(idx, idx[1:]):
            if all_words[i]["start"] - all_words[p]["end"] > max_gap:
                ranges.append(tuple(cur))
                cur = list(bounds(i))
            else:
                cur[1] = bounds(i)[1]
        ranges.append(tuple(cur))
        last_idx = idx[-1]

    ranges = normalize_ranges(ranges)
    offsets = output_offsets(ranges)
    words = words_for_ranges(all_words, ranges, offsets)
    duration = offsets[-1] + ranges[-1][1] - ranges[-1][0]
    rj = [{"start": round(s, 3), "end": round(e, 3), "offset": round(o, 3)} for (s, e), o in zip(ranges, offsets)]
    next_start = all_words[last_idx + 1]["start"] if last_idx + 1 < len(all_words) else 1e9
    rj[-1]["tail"] = round(max(0.0, min(END_TAIL_MAX, next_start - 0.05 - ranges[-1][1])), 3)
    rj[-1]["fade_from"] = round(all_words[last_idx]["end"], 3)
    return {"ranges": rj, "words": words, "duration": round(duration, 3)}


def plan_whole(all_words: list[dict], duration: float, trim: list[float] | None = None) -> dict:
    """An already-edited video: keep it exactly as it is (optionally trimmed to [start, end]), no cuts."""
    a, b = (float(trim[0]), float(trim[1])) if trim else (0.0, float(duration))
    b = min(b, float(duration))
    if b - a < 1.0:
        raise ValueError("the video (or trim) is shorter than 1 s")
    ranges = [(a, b)]
    words = words_for_ranges(all_words, ranges, [0.0])
    return {"ranges": [{"start": round(a, 3), "end": round(b, 3), "offset": 0.0, "tail": 0.0}],
            "words": words, "duration": round(b - a, 3), "whole": True}


def transcript_text(all_words: list[dict], start: float, end: float, inside=None) -> str:
    """Readable transcript of [start, end] with timestamps; words outside `inside` ranges in [brackets]."""
    lines, line, t0 = [], [], None
    for w in all_words:
        s = w["start"]
        if s < start or s > end:
            continue
        txt = w["text"]
        if inside is not None and not any(a - 0.05 <= s <= b for a, b in inside):
            txt = f"[{txt}]"
        t0 = s if t0 is None else t0
        line.append(txt)
        if len(line) >= 14 or w["text"].endswith((".", "?", "!")):
            lines.append(f"{t0:8.2f}  {' '.join(line)}")
            line, t0 = [], None
    if line:
        lines.append(f"{t0:8.2f}  {' '.join(line)}")
    return "\n".join(lines)

"""Beats: scenes split into measured sub-steps from a native-fps activity curve.

Method ported from reanimate (MIT, (c) 2026 Niaz Morshed; references/analysis.md "Reading frames" and the activity
curve of scripts/compare.ts), reimplemented in Python/NumPy: per frame, how much changed since the previous frame;
an element's start is its first changed frame, its duration (last - first + 1) / fps. Burst runs and pre/post change
magnitude follow scripts/beats.py (local Phase 3 script), folded in here.

Signal: mean |frame - previous| in colour (0-255) at <= DEC_W px on a GRID_R x GRID_C cell grid. A caption band (a
horizontal band whose activity is a repeating sharp, localised swap; no OCR) is found first and masked: its swaps
become `caption_events`, never beats. s = max(global, quadrant) over the cells outside the band, so a small element in
one quadrant still registers. Threshold = max(FLOOR, median + K * 1.4826 * MAD) over the quieter half of the frames.
Scene frame ranges come from scenes.json; a gradual transition is the first beat of the incoming scene and ends at
its last frame (scene cut = transition mid); the first activity after it starts a content beat.
Inside a scene a beat starts at an active run that follows >= QUIET still frames, at a spike (a one-frame state
change much larger than its neighbours) or at a surge (activity jumps and the picture turns into another, unless
the run is a stagger of repeated landings). A run's start is its first sustained frame, walked back while activity
stays above the pre-beat baseline + a margin (hysteresis): eased-in fades are not late, one-frame blips are ignored.
Runs whose summed activity is below e_min never start a beat; they are counted as minor changes. Slow continuous
change (typing, a drawn line) whose frames stay under the threshold forms a `continuous` beat when per-cell activity
persists >= CONT_W frames in one region without decaying. A beat runs until the next one starts ("the action plus
the rest after it"). All values are measured; grouping beats into story beats is interpretation (annotations.json).
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

from engine.analyzer import filmstrip
from engine.analyzer.metadata import require
from engine.common import CliError, fmt_ms, write_atomic, write_json

BEATS_VERSION = "2"
DEC_W, THUMB_W = 320, 64
GRID_R, GRID_C = 48, 8              # activity cells: rows fine enough to mask a caption band
FLOOR, K = 0.25, 3.0
MERGE, QUIET = 2, 4                 # frames: bridge gaps <= MERGE inside a run; a new beat needs >= QUIET still frames
SPIKE_X, SPIKE_MIN, SPIKE_ADJ = 3.0, 2.0, 2.0   # spike: s >= max(SPIKE_MIN, e_min), >= SPIKE_X x its neighbourhood
#                                               median and >= SPIKE_ADJ x both adjacent frames (one frame only)
E_MIN, E_X = 4.0, 8.0               # a beat's run needs sum(s) >= max(E_MIN, E_X * thr)
STATE_W, STATE_MIN = 3, 5.0         # windowed state change: mean |thumb[i+W] - thumb[i-W]| (0-255 at THUMB_W)
AMB_X, AMB_HOLD = 4.0, 3            # ambient rise: previous BASE frames' median <= AMB_X thr, then >= AMB_HOLD frames up
BASE, RISE_X = 8, 1.5               # surge inside a run: >= RISE_X x median of the previous BASE frames
STAG_W, STAG_N, STAG_HOLD = 12, 2, 0.7   # stagger: >= STAG_N sustained landings in the previous STAG_W frames
#                                        (next frame >= STAG_HOLD x the jump frame) -> no surge split
HYST, HYST_MIN = 1.0, 0.03          # onset walk-back: above baseline + max(HYST_MIN, HYST * noise sigma)
CAP_EV, CAP_X, CAP_N, CAP_H, CAP_COVER, CAP_PAD = 6.0, 3.0, 4, 0.2, 0.5, 1   # caption band detection
CAP_ALIGN_MS = 200                  # a beat is caption_aligned if a swap falls within this of its start
CELL_FLOOR = 1.0                    # per-cell noise floor (mean |diff| over one cell)
CONT_W, CONT_FILL, CONT_FLAT, CONT_GAP, CONT_AREA = 8, 0.4, 0.3, 4, 0.35      # continuous-change chains
QUADS = ("TL", "TR", "BL", "BR")
STRIP_TILES, STRIP_W = 12, 360


def activity(video: Path, meta: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """One native-fps decode -> (cells[n, GRID_R, GRID_C] mean |diff|, pixel counts[GRID_R, GRID_C],
    thumbs[n, h, THUMB_W, 3]); frame 0 has no previous (all zero)."""
    import cv2
    require("ffmpeg")
    w = min(DEC_W, meta["w"]) // 2 * 2
    h = max(2, int(round(meta["h"] * w / meta["w"])) // 2 * 2)
    cmd = ["ffmpeg", "-v", "error", "-i", str(video), "-an", "-sn", "-vf", f"scale={w}:{h}:flags=area",
           "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    ry = np.linspace(0, h, GRID_R + 1).astype(int)
    cx = np.linspace(0, w, GRID_C + 1).astype(int)
    cnt = np.diff(ry)[:, None] * np.diff(cx)[None, :]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    cells, thumbs, prev = [], [], None
    th = max(2, int(round(h * THUMB_W / w)))
    try:
        while True:
            buf = p.stdout.read(w * h * 3)
            if len(buf) < w * h * 3:
                break
            f = np.frombuffer(buf, np.uint8).reshape(h, w, 3)
            thumbs.append(cv2.resize(f, (THUMB_W, th), interpolation=cv2.INTER_AREA))
            if prev is None:
                cells.append(np.zeros((GRID_R, GRID_C)))
            else:
                d = np.abs(f.astype(np.int16) - prev.astype(np.int16)).mean(axis=2)
                cells.append(np.add.reduceat(np.add.reduceat(d, ry[:-1], axis=0), cx[:-1], axis=1) / cnt)
            prev = f
    finally:
        p.stdout.close()
        p.wait()
    if len(cells) < 2:
        raise CliError(f"could not decode {video.name} for the activity curve", "bad_video")
    return np.round(np.stack(cells), 3), cnt, np.stack(thumbs)


def masked_signal(cells: np.ndarray, cnt: np.ndarray, keep: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(s, quadrants[n, 4]) over the kept rows: s = max(global mean, quadrant means), weighted by cell pixels."""
    wt = cnt * keep[:, None]
    hr, hc = GRID_R // 2, GRID_C // 2
    parts = [(slice(None), slice(None)), (slice(0, hr), slice(0, hc)), (slice(0, hr), slice(hc, None)),
             (slice(hr, None), slice(0, hc)), (slice(hr, None), slice(hc, None))]
    out = []
    for r, c in parts:
        ww = wt[r, c]
        out.append((cells[:, r, c] * ww).sum(axis=(1, 2)) / ww.sum() if ww.sum() else np.zeros(len(cells)))
    g, q = out[0], np.stack(out[1:], axis=1)
    return np.round(np.maximum(g, q.max(axis=1)), 3), np.round(q, 3)


def row_signal(cells: np.ndarray, cnt: np.ndarray) -> np.ndarray:
    return (cells * cnt).sum(axis=2) / cnt.sum(axis=1)


def caption_band(cells: np.ndarray, cnt: np.ndarray, fps: float) -> tuple[list[int] | None, list[int]]:
    """Rows [j0, j1] (padded) of a caption band and its swap frames, or (None, []). A swap is a sharp, localised jump
    in a row (>= CAP_EV, >= CAP_X x the row's previous frame and x the median row); the band is the rows with the
    most swaps, <= CAP_H of the height, recurring in >= CAP_COVER of the video's 2 s windows."""
    r = row_signal(cells, cnt)
    med = np.median(r, axis=1, keepdims=True)
    prev = np.vstack([np.full((1, GRID_R), np.inf), r[:-1]])
    ev = (r >= CAP_EV) & (r >= CAP_X * np.maximum(prev, 0.3)) & (r >= CAP_X * np.maximum(med, 0.1))
    e = ev.sum(axis=0)
    top = int(np.argmax(e))
    if e[top] < CAP_N:
        return None, []
    j0 = j1 = top
    while j0 > 0 and e[j0 - 1] >= 0.25 * e[top]:
        j0 -= 1
    while j1 < GRID_R - 1 and e[j1 + 1] >= 0.25 * e[top]:
        j1 += 1
    if (j1 - j0 + 1) / GRID_R > CAP_H:
        return None, []
    hits = [i for i in range(len(r)) if ev[i, j0:j1 + 1].any()]
    swaps = [i for k, i in enumerate(hits) if k == 0 or i - hits[k - 1] > 2]
    win = max(1, int(round(2 * fps)))
    n_win = max(1, (len(r) + win - 1) // win)
    if len(swaps) < CAP_N or len({i // win for i in swaps}) / n_win < CAP_COVER:
        return None, []
    return [max(0, j0 - CAP_PAD), min(GRID_R - 1, j1 + CAP_PAD)], swaps


def noise(s: np.ndarray) -> tuple[float, float]:
    """(median, sigma = 1.4826 * MAD) of the quieter half of the frames: motion-heavy videos must not raise it."""
    lo = np.sort(s[1:])[: max(1, (len(s) - 1) // 2)]
    med = float(np.median(lo))
    return med, 1.4826 * float(np.median(np.abs(lo - med)))


def threshold(s: np.ndarray) -> float:
    """Activity threshold: noise median + K sigma, floored."""
    med, sig = noise(s)
    return round(max(FLOOR, med + K * sig), 3)


def cell_thresholds(cells: np.ndarray) -> np.ndarray:
    """Per-cell noise threshold, same rule as `threshold` (quieter half), floored at CELL_FLOOR."""
    lo = np.sort(cells[1:], axis=0)[: max(1, (len(cells) - 1) // 2)]
    med = np.median(lo, axis=0)
    mad = np.median(np.abs(lo - med), axis=0)
    return np.maximum(CELL_FLOOR, med + K * 1.4826 * mad)


def runs(mask, gap: int) -> list[list[int]]:
    """Index runs where mask is true, merging runs separated by <= gap false entries (from scripts/beats.py)."""
    out: list[list[int]] = []
    for i, m in enumerate(mask):
        if not m:
            continue
        if out and i - out[-1][1] <= gap + 1:
            out[-1][1] = i
        else:
            out.append([i, i])
    return out


def min_energy(thr: float) -> float:
    """Activity a run (sum of s over its frames) or a one-frame spike needs to count as a beat; smaller ones are
    minor changes (compression flicker, small blips): counted in the beat, never split it."""
    return round(max(E_MIN, E_X * thr), 3)


def spikes(s: np.ndarray, thr: float) -> set[int]:
    """One-frame state changes: much larger than the frames around them (a cut or swap with no still gap), and
    than both adjacent frames (a landing in a stagger rises over two or more frames)."""
    out = set()
    lim = max(SPIKE_MIN, min_energy(thr))
    for i in range(1, len(s)):
        if s[i] < lim:
            continue
        nb = np.concatenate([s[max(1, i - 3):i], s[i + 1:i + 4]])
        adj = max(float(s[i - 1]), float(s[i + 1]) if i + 1 < len(s) else 0.0)
        if (nb.size == 0 or s[i] >= SPIKE_X * max(float(np.median(nb)), thr)) and s[i] >= SPIKE_ADJ * adj:
            out.add(i)
    return out


def state_change(thumbs: np.ndarray) -> np.ndarray:
    """d[i] = mean |frame i+W - frame i-W| on thumbnails: large only where the picture turns into another one
    (a dissolve or swap inside continuous motion), small for an element moving across a still layout."""
    t = thumbs.astype(np.int16)
    d = np.zeros(len(t))
    if len(t) > 2 * STATE_W:
        d[STATE_W:-STATE_W] = np.abs(t[2 * STATE_W:] - t[:-2 * STATE_W]).mean(axis=(1, 2, 3))
    return d


def surge(s: np.ndarray, d: np.ndarray, i: int, e_min: float) -> bool:
    """A new beat inside continuous motion: activity rises >= RISE_X over the previous BASE frames' median, adds
    >= e_min on top of that baseline over the next 6 frames, and the picture turns into another (d >= STATE_MIN)."""
    base = float(np.median(s[i - BASE:i]))
    lim = max(RISE_X * base, base + 0.5)
    if s[i] < lim or s[i - 1] >= lim:
        return False
    extra = float(s[i:i + 6].sum()) - 6 * base
    return extra >= e_min and float(d[i:i + 8].max(initial=0)) >= STATE_MIN


def ambient_rise(s: np.ndarray, i: int, thr: float, e_min: float) -> bool:
    """A new beat out of ambient motion (something keeps floating, so there is no still gap): the previous BASE
    frames sit at a low level (median <= AMB_X thr), then activity rises >= RISE_X over it and stays up for
    AMB_HOLD frames (codec frame-size alternation drops straight back) with >= e_min extra over 6 frames."""
    base = float(np.median(s[i - BASE:i]))
    if base > AMB_X * thr:
        return False
    lim = max(RISE_X * base, thr)
    if i + AMB_HOLD > len(s) or s[i - 1] >= lim or float(s[i:i + AMB_HOLD].min()) < lim:
        return False
    return float(s[i:i + 6].sum()) - 6 * base >= e_min


def staggered(s: np.ndarray, i: int, r0: int, thr: float) -> bool:
    """True if the run already had >= STAG_N landings in the STAG_W frames before i: one more (even bigger) landing
    continues the stagger, it does not start a new beat. A landing is a jump of >= max(0.5 thr, 0.3 s) that holds
    (next frame >= STAG_HOLD x it; >= 2 frames after the previous landing): an element's motion lasts several
    frames, while codec frame-size alternation in steady motion drops straight back."""
    rises, last = 0, -9
    for j in range(max(r0 + 1, i - STAG_W), i - 1):
        if (s[j] - s[j - 1] >= max(0.5 * thr, 0.3 * s[j]) and s[j + 1] >= STAG_HOLD * s[j]
                and j - last >= 2):
            rises, last = rises + 1, j
    return rises >= STAG_N


def onset(s: np.ndarray, thr: float, e_min: float, r0: int, r1: int, lo: int, nz: tuple[float, float]) -> int:
    """First sustained frame of a run (two frames over thr, or one >= e_min), walked back while activity stays
    above the baseline + margin (one-frame dips allowed: codecs alternate frame sizes); never before lo. Baseline =
    max(noise median, 25th percentile of the 2 * BASE frames before the run); margin = max(HYST_MIN, HYST sigma)."""
    p = next((i for i in range(r0, r1 + 1) if s[i] > thr and (s[i] >= e_min or (i < r1 and s[i + 1] > thr))), r0)
    pre = s[max(lo, r0 - 2 * BASE):r0]
    base = max(nz[0], float(np.percentile(pre, 25)) if pre.size else 0.0)
    lim = base + max(HYST_MIN, HYST * nz[1])
    t = p
    while t - 1 >= lo and (s[t - 1] > lim or (t - 2 >= lo and s[t - 2] > lim)):
        t -= 1
    return t


def scene_ranges(scenes: list[dict], n: int) -> list[tuple[dict, int, int]]:
    def start(inn: dict) -> int:          # a cut: the first new frame; a gradual transition: its first frame
        if inn.get("type") in (None, "cut") or len(inn.get("frames") or []) != 2:
            return int(inn.get("frame", (inn.get("frames") or [0])[-1]))
        return int(inn["frames"][0])
    starts = [start(s.get("in") or {}) for s in scenes]
    starts[0] = 0
    return [(s, a, (starts[k + 1] - 1 if k + 1 < len(starts) else n - 1)) for k, (s, a) in enumerate(zip(scenes, starts))]


def transition(inn: dict, a: int, fps: float) -> dict:
    """Scene boundary: {type, f: [t0, mid, t1], ms: [t0, mid, t1]}; a cut has t0 = mid = t1."""
    fr = inn.get("frames") or []
    if inn.get("type") in (None, "cut") or len(fr) != 2:
        f = [a, a, a]
    else:
        mid = int(inn.get("frame", (fr[0] + fr[1]) // 2))
        f = [int(fr[0]), min(max(mid, int(fr[0])), int(fr[1])), int(fr[1])]
    return {"type": inn.get("type") or "cut", "f": f, "ms": [round(x * 1000 / fps) for x in f]}


def segment(s: np.ndarray, d: np.ndarray, thr: float, spk: set[int], a: int, b: int,
            settle: int) -> tuple[list[int], set[int], list[int], set[int]]:
    """Beats inside [a, b] -> (starts, frames of major runs, starts of minor runs, starts that are state changes).
    `settle` = last frame of the incoming transition (or a); the first activity after it starts a content beat."""
    starts, major, minor, changes = [a], set(), [], set()
    e_min, nz = min_energy(thr), noise(s)
    inner = [bool(s[i] > thr) for i in range(a, b + 1)]
    inner[0] = False
    major.update(i for i in range(a, settle + 1) if s[i] > thr)          # the incoming transition itself
    last_end, content = settle, settle > a
    for r0, r1 in runs(inner, MERGE):
        r0, r1 = r0 + a, r1 + a
        if r1 <= settle:
            continue
        if r0 <= settle:                  # activity runs on past the transition: content starts where it rises again
            major.update(range(settle + 1, r1 + 1))
            for j in range(settle + 1, r1 + 1):
                low = float(s[settle:j].min())
                if (s[j] > thr and s[j] >= RISE_X * low and s[j] - low >= 0.5 * thr
                        and float(s[j:r1 + 1].sum()) >= e_min):
                    starts.append(settle + 1 + int(np.argmin(s[settle:j])))
                    content = False
                    break
            last_end = r1
            continue
        if float(s[r0:r1 + 1].sum()) < e_min:
            minor.append(r0)
            continue
        on = onset(s, thr, e_min, r0, r1, max(last_end + 1, starts[-1] + 1), nz)
        major.update(range(on, r1 + 1))
        if content or r0 - last_end - 1 >= QUIET:
            starts.append(on)
            content = False
        for i in range(r0 + 1, r1 + 1):
            if i in spk and i - starts[-1] >= QUIET:
                starts.append(i)
            elif (i - max(starts[-1], r0) >= BASE and (surge(s, d, i, e_min) or ambient_rise(s, i, thr, e_min))
                  and not staggered(s, i, r0, thr)):
                starts.append(i)
                changes.add(i)
        last_end = r1
    return starts, major, minor, changes


def _near(prev: np.ndarray, cur: np.ndarray) -> bool:
    """Any active cell of cur within 2 rows / 1 column of an active cell of prev."""
    p = np.pad(prev, ((2, 2), (1, 1)))
    dil = np.zeros_like(prev)
    for dy in range(5):
        for dx in range(3):
            dil |= p[dy:dy + GRID_R, dx:dx + GRID_C]
    return bool((dil & cur).any())


def chains(cells: np.ndarray, cthr: np.ndarray, keep: np.ndarray, major: set[int], a: int,
           b: int) -> list[tuple[int, int]]:
    """Slow continuous change: per-cell activity over the cell's noise threshold, frame after frame (gaps <= CONT_GAP,
    major-run frames neutral), each frame's cells next to the previous ones (a cursor, a drawing tip). Kept if the
    chain spans >= CONT_W frames, >= CONT_FILL of its non-major frames active, covers <= CONT_AREA of the cells and
    does not decay (second half >= CONT_FLAT x first half: not an ease-out tail)."""
    act = (cells > cthr) & keep[None, :, None]
    n_cells = max(1, int(keep.sum()) * GRID_C)
    out, cur = [], None

    def close(c):
        if c is None:
            return
        fr, vals = c["f"], c["v"]
        span = fr[-1] - fr[0] + 1 - sum(fr[0] <= m <= fr[-1] for m in major)
        h = len(vals) // 2
        if (fr[-1] - fr[0] + 1 >= CONT_W and span > 0 and len(fr) / span >= CONT_FILL
                and c["u"].sum() / n_cells <= CONT_AREA and np.mean(vals[h:]) >= CONT_FLAT * np.mean(vals[:h])):
            out.append((fr[0], fr[-1]))

    for i in range(a + 1, b + 1):
        if i in major:
            continue
        if cur is not None and i - cur["f"][-1] - sum(x in major for x in range(cur["f"][-1] + 1, i)) > CONT_GAP + 1:
            close(cur)
            cur = None
        m = act[i]
        if not m.any():
            continue
        if cur is not None and _near(cur["m"], m):
            cur["f"].append(i)
            cur["v"].append(float(cells[i][m].sum()))
            cur["m"], cur["u"] = m, cur["u"] | m
        else:
            close(cur)
            cur = {"f": [i], "v": [float(cells[i][m].sum())], "m": m, "u": m.copy()}
    close(cur)
    return out


def describe(s, q, thr, thumbs, f0: int, f1: int, kind: str, fps: float, spk: set[int], major: set[int],
             n_minor: int, change: bool = False, span: tuple[int, int] | None = None) -> dict:
    act = list(range(span[0], span[1] + 1)) if span else \
        [i for i in range(f0, f1 + 1) if i in major or (i == f0 and s[i] > thr)]
    before = thumbs[max(f0 - 1, 0)].astype(np.int16)
    d_state = round(float(np.abs(thumbs[f1].astype(np.int16) - before).mean()), 1)
    b = {"f0": f0, "f1": f1, "t0_ms": round(f0 * 1000 / fps), "t1_ms": round((f1 + 1) * 1000 / fps)}
    tail = f" (+{n_minor} minor)" if n_minor else ""
    if not act:
        b.update(kind="hold", first=None, last=None, peak=round(float(s[f0:f1 + 1].max()), 2),
                 what="nothing moves" + tail, conf=0.9)
        return b
    first, last = act[0], act[-1]
    share = q[first:last + 1].sum(axis=0)
    quads = [QUADS[j] for j in range(4) if share.sum() > 0 and share[j] / share.sum() >= 0.15]
    where = "whole frame" if len(quads) == 4 else ",".join(quads) or "-"
    active_ms = round((last - first + 1) * 1000 / fps)
    if not kind:
        kind = "cut" if first in spk else "change" if change else "motion"
    end = "back to start" if d_state < 1.0 else f"new state d{d_state}"
    what = {"transition": f"{where}", "cut": f"instant change, {where}", "change": f"picture change mid-motion, {where}",
            "continuous": f"slow change under the frame threshold, {where}", "motion": f"{where}"}[kind]
    margin = float(s[first]) / thr if thr else 1.0
    b.update(kind=kind, first=first, last=last, peak=round(float(s[first:last + 1].max()), 2),
             what=f"{what} {active_ms}ms; {end}{tail}", conf=0.7 if span else 0.9 if margin >= 2 else 0.7)
    return b


def detect(video: Path, meta: dict, scenes: list[dict]) -> dict:
    cells, cnt, thumbs = activity(video, meta)
    n, fps = len(cells), meta["fps"]
    band, swaps = caption_band(cells, cnt, fps)
    keep = np.ones(GRID_R, bool)
    if band:
        keep[band[0]:band[1] + 1] = False
        ty = thumbs.shape[1]
        thumbs = thumbs.copy()
        thumbs[:, int(band[0] * ty / GRID_R):int(np.ceil((band[1] + 1) * ty / GRID_R))] = 0
    s, q = masked_signal(cells, cnt, keep)
    cap = row_signal(cells, cnt)[:, band[0]:band[1] + 1].mean(axis=1) if band else np.zeros(n)
    thr = threshold(s)
    spk = spikes(s, thr)
    d = state_change(thumbs)
    cthr = cell_thresholds(cells)
    align = max(1, int(round(CAP_ALIGN_MS * fps / 1000)))
    out = []
    for sc, a, b in scene_ranges(scenes, n):
        tr = transition(sc.get("in") or {}, a, fps) if a > 0 else None
        gradual = bool(tr) and tr["f"][2] > a
        settle = min(tr["f"][2], b) if gradual else a
        starts, major, minor, changes = segment(s, d, thr, spk, a, b, settle)
        cont = {c0: (c0, c1) for c0, c1 in chains(cells, cthr, keep, major, settle, b)
                if all(abs(c0 - x) > QUIET for x in starts)}
        starts = sorted(set(starts) | set(cont))
        bs = []
        for k, f0 in enumerate(starts):
            f1 = starts[k + 1] - 1 if k + 1 < len(starts) else b
            n_minor = sum(f0 <= m <= f1 for m in minor)
            kind = "transition" if (k == 0 and gradual) else "continuous" if f0 in cont else ""
            beat = describe(s, q, thr, thumbs, f0, f1, kind, fps, spk, major, n_minor, f0 in changes, cont.get(f0))
            if kind == "transition":
                beat["what"] = f"{tr['type']} f{tr['f'][0]}-f{tr['f'][2]} cut f{tr['f'][1]}, " + beat["what"]
            elif k == 0 and a > 0 and beat["kind"] != "hold":
                beat["what"] = "cut, " + beat["what"]
            row = {"id": f"{sc['id']}.B{k + 1}", **beat, "src": "measured"}
            start = row["first"] if row["first"] is not None else f0
            if k > 0 and any(abs(start - w) <= align for w in swaps):
                row["caption_aligned"] = True
            bs.append(row)
        out.append({"id": sc["id"], "f0": a, "f1": b, "transition": tr, "beats": bs})
    return {"v": f"beats/{BEATS_VERSION}", "video": str(Path(video).resolve()), "fps": fps, "n": n, "thr": thr,
            "floor": FLOOR, "e_min": min_energy(thr),
            "signal": "max(global, quadrant) mean |frame - previous| outside the caption band, colour 0-255",
            "band": band and {"rows": band, "y": [round(band[0] / GRID_R, 3), round((band[1] + 1) / GRID_R, 3)]},
            "caption_cols": ["f", "t_ms", "act"],
            "caption_events": [[i, round(i * 1000 / fps), round(float(cap[i]), 1)] for i in swaps],
            "scenes": out, "_curve": {"s": s, "cap": cap}}


def strip_frames(b: dict, n: int) -> list[int]:
    if b["first"] is None:
        return filmstrip.pick_range(b["f0"], b["f1"], 6)
    return filmstrip.pick_range(max(b["first"] - 1, 0), min(b["last"] + 1, n - 1), STRIP_TILES)


def strips(video: Path, meta: dict, data: dict, out_dir: Path, project: str) -> list[Path]:
    """One filmstrip per beat (<= 12 exact frames over its active span, one still frame each side)."""
    beats = [b for sc in data["scenes"] for b in sc["beats"]]
    picks = {b["id"]: strip_frames(b, data["n"]) for b in beats}
    imgs = filmstrip.frames(video, [f for fs in picks.values() for f in fs], meta, width=STRIP_W)
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.jpg"):
        old.unlink()
    paths = []
    for b in beats:
        head = f"{project} {b['id']} {b['kind']}  {fmt_ms(b['t0_ms'])}-{fmt_ms(b['t1_ms'])}  {b['what']}"
        img = filmstrip.render([("", picks[b["id"]])], imgs, data["fps"], head)
        paths.append(filmstrip.write(out_dir / f"{b['id']}.jpg", img))
    return paths


def table_md(data: dict, project: str, pdir: Path | None = None) -> str:
    band, caps = data["band"], data["caption_events"]
    L = [f"# Beats: {project}", "",
         f"Video: `{data['video']}`" + (f"  Project dir: `{pdir}`" if pdir else ""), "",
         f"{sum(len(s['beats']) for s in data['scenes'])} beats in {len(data['scenes'])} scenes at {data['fps']:g} fps "
         f"(activity threshold {data['thr']}). Frame N is at N * 1000 / fps ms. All rows src measured.",
         "Conventions: beat start = first frame of change (walked back to the pre-beat baseline); scene cut = "
         "transition mid; a transition beat spans transition t0-t1, so it starts before the cut.",
         (f"Caption band: {band['y'][0]:.2f}-{band['y'][1]:.2f} of the height, masked; {len(caps)} swaps are "
          f"caption events, not beats; `cap` = a swap within {CAP_ALIGN_MS} ms of the beat start.")
         if band else "Caption band: none found.",
         "Filmstrips: `analysis/sheets/beats/<id>.jpg` (view <= 3 per step, in beat order).", "",
         "| id | t0 | t1 | frames | active | peak | cap | what changed |", "|---|---|---|---|---|---|---|---|"]
    for sc in data["scenes"]:
        for b in sc["beats"]:
            act = "-" if b["first"] is None else \
                f"f{b['first']}-f{b['last']} ({round((b['last'] - b['first'] + 1) * 1000 / data['fps'])} ms)"
            L.append(f"| {b['id']} | {fmt_ms(b['t0_ms'])} | {fmt_ms(b['t1_ms'])} | {b['f0']}-{b['f1']} | {act} | "
                     f"{b['peak']} | {'cap' if b.get('caption_aligned') else ''} | {b['kind']}: {b['what']} |")
    trs = [f"{sc['id']} {t['type']} f{t['f'][0]}/f{t['f'][1]}/f{t['f'][2]}" for sc in data["scenes"]
           if (t := sc["transition"])]
    if trs:
        L += ["", "Scene boundaries (transition t0/mid/t1): " + "; ".join(trs) + "."]
    if caps:
        L += ["", "Caption swaps: " + ", ".join(f"f{c[0]}" for c in caps) + "."]
    return "\n".join(L) + "\n"


def write_outputs(an: Path, data: dict, project: str) -> list[Path]:
    """beats.json (compact), beats.md, and the curve (outside-band s, band activity; ints x100) in activity.json."""
    curve = data.pop("_curve")
    write_json(an / "activity.json", {"fps": data["fps"], "n": data["n"], "thr": data["thr"], "scale": 100,
                                      "s": [int(round(float(v) * 100)) for v in curve["s"]],
                                      "cap": [int(round(float(v) * 100)) for v in curve["cap"]]})
    write_json(an / "beats.json", data)
    write_atomic(an / "beats.md", table_md(data, project, an.parent.resolve()))
    return [an / "beats.json", an / "beats.md", an / "activity.json"]

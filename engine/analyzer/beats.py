"""Beats: scenes split into measured sub-steps from a native-fps activity curve.

Method ported from reanimate (MIT, (c) 2026 Niaz Morshed; references/analysis.md "Reading frames" and the activity
curve of scripts/compare.ts), reimplemented in Python/NumPy: per frame, how much changed since the previous frame;
an element's start is its first changed frame, its duration (last - first + 1) / fps. Burst runs and pre/post change
magnitude follow scripts/beats.py (local Phase 3 script), folded in here.

Signal: mean |frame - previous| in colour (0-255) at <= DEC_W px on a GRID_R x GRID_C cell grid. A caption band (a
horizontal band whose activity is a repeating sharp, localised swap; no OCR) is found first and masked: its swaps
become `caption_events`, never beats. s = max(global, quadrant) over the cells outside the band, so a small element in
one quadrant still registers. Each cell's own noise median (quieter half of the frames) is subtracted first, then
threshold = max(FLOOR, median + K * 1.4826 * MAD) of s over the quieter half of the frames.
Scene frame ranges come from scenes.json; a gradual transition is the first beat of the incoming scene and ends at
its last frame (scene cut = transition mid); the first activity after it starts a content beat.
Inside a scene a beat starts at an active run that follows >= QUIET still frames, at a spike (a one-frame state
change much larger than its neighbours) or at a surge (activity jumps and the picture turns into another, unless
the run is a stagger of repeated landings, or most of the rise is in cells already moving). A run's start is its first sustained frame, walked back while activity
stays above the pre-beat baseline + a margin (hysteresis): eased-in fades are not late, one-frame blips are ignored.
Runs whose summed activity is below e_min never start a beat; they are counted as minor changes. Slow continuous
change (typing, a drawn line) whose frames stay under the threshold forms a `continuous` beat when per-cell activity
persists >= CONT_W frames in one region without decaying; chains of the same region with pauses < CONT_JOIN_MS are
one beat, and a chain whose region ends as it started (net change < NET_MIN) is no beat.
M7.2: inside a moving run a beat also starts where a quiet region becomes active away from everything that moved in
the last REG_QUIET_MS (region onset), unless it follows the previous onset within STAG_GAP_MS (a stagger stays one
beat). A small sharp change (done within EV_LEN frames, quiet around it, >= EV_AREA of the frame in changed pixels and
still there NET frames later) is a beat of kind `event`; a one-frame flash that reverts is not. Onsets are also walked
back on the run region's own signal. A transition beat is exactly [t0, t1]; the next beat starts at t1 + 1.
A beat runs until the next one starts ("the action plus the rest after it"). All values are measured; grouping beats
into story beats is interpretation (annotations.json).
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

from engine.analyzer import filmstrip
from engine.analyzer.metadata import require
from engine.common import CliError, fmt_ms, write_atomic, write_json

BEATS_VERSION = "3"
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
CELL_FLOOR, K_CELL, CELL_Q, CELL_QX = 1.0, 6.0, 99, 2.0   # per-cell threshold on denoised cells: max(floor, K_CELL
#                                     x the cell's sigma, CELL_QX x the CELL_Q percentile of all cells in quiet frames)
CONT_W, CONT_FILL, CONT_FLAT, CONT_GAP, CONT_AREA = 8, 0.4, 0.3, 4, 0.35      # continuous-change chains
CONT_JOIN_MS, NET_MIN, NET_W = 500, 1.0, 128     # chain join pause; region net change (gray NET_W px thumbs)
LEVELS, PIX_FLOOR, PIX_K, NET = (16, 32, 64), 16, 4.0, 6   # changed-pixel levels; L = smallest >= max(floor, K x
#                                                         noise median); NET = frames back for the persistence count
EV_AREA, EV_MIN_PX, EV_LEN, EV_QUIET = 0.0002, 12, 3, 0.2  # event: changed px >= max(EV_MIN_PX, EV_AREA x frame),
#                                                         done in EV_LEN frames, <= EV_QUIET of it just before/after
REG_QUIET_MS, REG_E, REG_HYST_MIN, STAG_GAP_MS = 200, 1.0, 0.2, 250   # region onset
TR_GUARD_MS = 100                   # slow-change chains skip this much next to a gradual transition
REG_ALIGN, NOVEL = 0.6, 0.5         # trailing-edge alignment (span IoU); surge needs this share of new-cell activity
QUADS = ("TL", "TR", "BL", "BR")
STRIP_TILES, STRIP_W, STRIP_REST = 12, 360, 6     # a beat strip runs to last + STRIP_REST; the rest gets gap strips


def activity(video: Path, meta: dict) -> dict:
    """One native-fps decode -> {cells[n, R, C] mean |diff|, cnt[R, C] pixels per cell, thumbs[n, h, THUMB_W, 3],
    gray[n, h2, NET_W], cd / cn[n, len(LEVELS), R, C] pixels changed by > level vs the previous frame / vs NET frames
    back, px = decoded frame area}; frame 0 has no previous (all zero)."""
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
    cells, thumbs, gray, cd, cn, ring = [], [], [], [], [], []
    th, th2 = max(2, int(round(h * THUMB_W / w))), max(2, int(round(h * NET_W / w)))
    zero = np.zeros((len(LEVELS), GRID_R, GRID_C), np.int16)

    def counts(d):
        return np.stack([np.add.reduceat(np.add.reduceat((d > lv).astype(np.int32), ry[:-1], axis=0), cx[:-1], axis=1)
                         for lv in LEVELS]).astype(np.int16)
    try:
        while True:
            buf = p.stdout.read(w * h * 3)
            if len(buf) < w * h * 3:
                break
            f = np.frombuffer(buf, np.uint8).reshape(h, w, 3)
            thumbs.append(cv2.resize(f, (THUMB_W, th), interpolation=cv2.INTER_AREA))
            gray.append(cv2.resize(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), (NET_W, th2), interpolation=cv2.INTER_AREA))
            fi = f.astype(np.int16)
            if not ring:
                cells.append(np.zeros((GRID_R, GRID_C)))
                cd.append(zero)
            else:
                d = np.abs(fi - ring[-1]).mean(axis=2)
                cells.append(np.add.reduceat(np.add.reduceat(d, ry[:-1], axis=0), cx[:-1], axis=1) / cnt)
                cd.append(counts(d))
            cn.append(counts(np.abs(fi - ring[0]).mean(axis=2)) if len(ring) == NET else zero)
            ring = (ring + [fi])[-NET:]
    finally:
        p.stdout.close()
        p.wait()
    if len(cells) < 2:
        raise CliError(f"could not decode {video.name} for the activity curve", "bad_video")
    return {"cells": np.round(np.stack(cells), 3), "cnt": cnt, "thumbs": np.stack(thumbs), "gray": np.stack(gray),
            "cd": np.stack(cd), "cn": np.stack(cn), "px": w * h}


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


def cell_noise(cells: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Per-cell (median, sigma = 1.4826 MAD) over the quieter half of the frames: the cell's own noise level."""
    lo = np.sort(cells[1:], axis=0)[: max(1, (len(cells) - 1) // 2)]
    med = np.median(lo, axis=0)
    return med, 1.4826 * np.median(np.abs(lo - med), axis=0)


def denoise(cells: np.ndarray) -> np.ndarray:
    """Cells minus their own noise median (grain, codec flicker), clipped at 0: on a clean clip nothing changes, on
    a grainy one every later rule sees change above the clip's own noise floor."""
    med, _ = cell_noise(cells)
    return np.round(np.maximum(cells - med[None], 0), 3)


def cell_thresholds(raw: np.ndarray, den: np.ndarray | None = None, quiet: np.ndarray | None = None,
                    keep: np.ndarray | None = None) -> np.ndarray:
    """Per-cell threshold in the denoised domain: max(CELL_FLOOR, K_CELL x the cell's own noise sigma (quieter half
    of the raw cell), CELL_QX x the CELL_Q percentile of the denoised cells over quiet frames: grain has heavy tails,
    and with 384 cells per frame a sigma rule alone lets a few random cells through every frame)."""
    _, sig = cell_noise(raw)
    out = np.maximum(CELL_FLOOR, K_CELL * sig)
    if den is not None and quiet is not None and quiet.any():
        v = den[quiet][:, keep if keep is not None else slice(None)]
        out = np.maximum(out, CELL_QX * float(np.percentile(v, CELL_Q)))
    return out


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
    p = sustained(s, thr, e_min, r0, r1)
    pre = s[max(lo, r0 - 2 * BASE):r0]
    base = max(nz[0], float(np.percentile(pre, 25)) if pre.size else 0.0)
    lim = base + max(HYST_MIN, HYST * nz[1])
    return walk_back(s, p, lo, lim)


def sustained(s: np.ndarray, thr: float, e_min: float, r0: int, r1: int, gray: np.ndarray | None = None) -> int:
    """First frame of a run that is two frames over thr, or one >= e_min; with gray thumbnails, not a frame that the
    next one undoes (a one-frame flash: on, then off)."""
    def flash(i):
        if gray is None or i < 1 or i + 1 >= len(gray):
            return False
        g0, g1, g2 = (gray[j].astype(np.int16) for j in (i - 1, i, i + 1))
        return float(np.abs(g2 - g0).mean()) < 0.3 * float(np.abs(g1 - g0).mean())
    return next((i for i in range(r0, r1 + 1) if s[i] > thr and (s[i] >= e_min or (i < r1 and s[i + 1] > thr))
                 and not flash(i)), r0)


def walk_back(r: np.ndarray, t: int, lo: int, lim: float) -> int:
    while t - 1 >= lo and (r[t - 1] > lim or (t - 2 >= lo and r[t - 2] > lim)):
        t -= 1
    return t


def dil(m: np.ndarray, ry: int, rx: int) -> np.ndarray:
    """Binary dilation of a cell mask by ry rows / rx columns."""
    p = np.pad(m, ((ry, ry), (rx, rx)))
    out = np.zeros_like(m)
    for dy in range(2 * ry + 1):
        for dx in range(2 * rx + 1):
            out |= p[dy:dy + m.shape[0], dx:dx + m.shape[1]]
    return out


def region_onset(cells: np.ndarray, act: np.ndarray, t: int, lo: int, reg: np.ndarray | None = None) -> int:
    """Walk an onset back on the region's own signal: mean |diff| over `reg` (default: the cells active in frames
    t..t+2), above its pre-onset baseline + max(REG_HYST_MIN, 3
    sigma; baseline = median of the quieter half of the 4 * BASE frames before). A small eased-in element starts
    where its own cells start changing, before the frame signal crosses."""
    if reg is None:
        reg = act[t:t + 3].any(axis=0)
    if not reg.any() or t <= lo:
        return t
    r = cells[:, reg].mean(axis=1)
    pre = r[max(lo, t - 4 * BASE):max(lo, t - 2)]      # long enough to reach before a slow eased-in start
    if pre.size:
        q = np.sort(pre)[: max(1, pre.size // 2)]      # its quieter half: the fade's own early frames excluded
        base, sig = float(np.percentile(q, 50)), 1.4826 * float(np.median(np.abs(q - np.median(q))))
    else:
        base = sig = 0.0
    return walk_back(r, t, lo, base + max(REG_HYST_MIN, 3 * sig))


def region_onsets(cells: np.ndarray, act: np.ndarray, cthr: np.ndarray, a: int, b: int,
                  fps: float) -> dict[int, np.ndarray]:
    """Frames where a quiet region becomes active: cells active now, none of them (or their neighbours, 2 rows /
    1 column) active in the previous REG_QUIET_MS; active again in 2 of the 3 frames from here, with region energy
    (sum over 6 frames of the mean excess over the cell thresholds) >= REG_E. A moving element only ever enters cells
    next to the ones it just left, so it never makes one; nor does the trailing edge of a flat element entering the
    frame (a new region whose row span, or column span, matches a region that moved in that time: the same object's
    other edge, IoU >= REG_ALIGN). -> {frame: the new region's cells}."""
    q = max(2, int(round(REG_QUIET_MS * fps / 1000)))
    out = {}
    for i in range(max(a, 1) + q, b - 1):
        if not act[i].any():
            continue
        recent = act[i - q:i].any(axis=0)
        new = act[i] & ~dil(recent, 2, 1)
        if not new.any() or (recent.any() and aligned(new, recent)):
            continue
        reg = dil(new, 1, 1)
        if sum(bool((act[j] & reg).any()) for j in range(i, min(i + 3, b + 1))) < 2:
            continue
        e = sum(float(np.maximum(cells[j][reg] - cthr[reg], 0).mean()) for j in range(i, min(i + 6, b + 1)))
        if e >= REG_E:
            out[i] = new
    return out


def _span(m: np.ndarray, axis: int) -> tuple[int, int]:
    idx = np.flatnonzero(m.any(axis=axis))
    return int(idx[0]), int(idx[-1])


def aligned(new: np.ndarray, recent: np.ndarray) -> bool:
    """True if the new region shares its row span (horizontal motion) or column span (vertical motion) with a
    connected group of recently active cells: span IoU >= REG_ALIGN."""
    def iou(a, b):
        inter = min(a[1], b[1]) - max(a[0], b[0]) + 1
        return max(0, inter) / (max(a[1], b[1]) - min(a[0], b[0]) + 1)
    rn, cn_ = _span(new, 1), _span(new, 0)
    for g in _comps(recent):
        if iou(rn, _span(g, 1)) >= REG_ALIGN or iou(cn_, _span(g, 0)) >= REG_ALIGN:
            return True
    return False


def novelty(cells: np.ndarray, act: np.ndarray, i: int) -> float:
    """Share of frame i's active-cell activity in cells that were not active (or next to active) in the BASE
    frames before: ~0 for an element that keeps moving or speeds up, high when something new changes."""
    m = act[i]
    tot = float(cells[i][m].sum())
    if tot <= 0:
        return 0.0
    old = dil(act[max(0, i - BASE):i].any(axis=0), 1, 1)
    return float(cells[i][m & ~old].sum()) / tot


def pixel_level(nz: tuple[float, float]) -> int:
    """Index into LEVELS of the changed-pixel level: the smallest >= max(PIX_FLOOR, PIX_K x noise median)."""
    want = max(PIX_FLOOR, PIX_K * nz[0])
    return next((k for k, lv in enumerate(LEVELS) if lv >= want), len(LEVELS) - 1)


def events(cd: np.ndarray, cn: np.ndarray, keep: np.ndarray, a: int, b: int, ev_px: float,
           cells: np.ndarray | None = None, major: set[int] = frozenset()) -> list[tuple[int, int]]:
    """Small sharp changes -> [(first frame, changed px)]. At frame i, region E = cells with changed pixels (dilated
    1): the change is done within EV_LEN frames (<= EV_QUIET of it in the 2 frames before and the NET - EV_LEN after),
    and frame i + NET - 1 still differs from frame i - 1 in >= max(ev_px, half the peak) pixels (it holds; a flash
    that reverts does not). Not inside moving runs (`major`): there a fast ease-out landing looks the same.
    cd / cn are the counts at the chosen pixel level, [n, R, C]."""
    out = []
    km = keep[:, None]
    for i in range(max(a, 2), min(b, len(cd) - NET) + 1):
        if any(j in major for j in range(i - 1, i + EV_LEN)):
            continue
        c = cd[i] * km
        if c.sum() < ev_px:
            continue
        reg = dil(c > 0, 1, 1) & km
        pe = lambda j: int(cd[j][reg].sum())
        now = [pe(j) for j in range(i, i + EV_LEN)]
        if pe(i - 1) + pe(i - 2) > EV_QUIET * now[0]:
            continue
        if cells is not None:             # also quiet in the cell signal (an eased fade ending has small steps)
            rm = lambda j: float(cells[j][reg].mean())
            if rm(i - 1) + rm(i - 2) > EV_QUIET * rm(i):
                continue
        if sum(pe(j) for j in range(i + EV_LEN, i + NET)) > EV_QUIET * sum(now):
            continue
        net = int(cn[i + NET - 1][reg].sum())
        if net >= max(ev_px, 0.5 * max(now)):
            t = i                         # start = first changed frame of the change (within EV_LEN)
            while t - 1 > i - EV_LEN and pe(t - 1) > 0:
                t -= 1
            out.append((t, net))
    return out


def scene_ranges(scenes: list[dict], n: int) -> list[tuple[dict, int, int]]:
    def start(inn: dict) -> int:          # a cut: the first new frame; a gradual transition: its first frame
        if inn.get("type") in (None, "cut") or len(inn.get("frames") or []) != 2:
            return int(inn.get("frame", (inn.get("frames") or [0])[-1]))
        return int(inn["frames"][0])
    starts = [start(s.get("in") or {}) for s in scenes]
    starts[0] = 0
    return [(s, a, (starts[k + 1] - 1 if k + 1 < len(starts) else n - 1)) for k, (s, a) in enumerate(zip(scenes, starts))]


def transition(inn: dict, a: int, fps: float) -> dict:
    """Scene boundary: {type, f: [t0, mid, t1], ms: [t0, mid, t1]} (+ incoming); a cut has t0 = mid = t1."""
    fr = inn.get("frames") or []
    if inn.get("type") in (None, "cut") or len(fr) != 2:
        f = [a, a, a]
    else:
        mid = int(inn.get("frame", (fr[0] + fr[1]) // 2))
        f = [int(fr[0]), min(max(mid, int(fr[0])), int(fr[1])), int(fr[1])]
    out = {"type": inn.get("type") or "cut", "f": f, "ms": [round(x * 1000 / fps) for x in f]}
    if inn.get("incoming"):
        out["incoming"] = inn["incoming"]["type"]
    return out


def segment(s: np.ndarray, d: np.ndarray, thr: float, spk: set[int], a: int, b: int, settle: int,
            reg: dict | None = None) -> tuple[list[int], set[int], list[int], set[int]]:
    """Beats inside [a, b] -> (starts, frames of major runs, starts of minor runs, starts that are state changes).
    `settle` = last frame of the incoming transition (or a); the first activity after it starts a content beat.
    reg (optional) = {cells, act, onsets, fps}: region onsets inside moving runs and region walk-back of onsets."""
    starts, major, minor, changes = [a], set(), [], set()
    e_min, nz = min_energy(thr), noise(s)
    stag = max(1, int(round(STAG_GAP_MS * (reg["fps"] if reg else 30) / 1000)))
    ons = reg["onsets"] if reg else {}
    inner = [bool(s[i] > thr) for i in range(a, b + 1)]
    inner[0] = False
    major.update(i for i in range(a, settle + 1) if s[i] > thr)          # the incoming transition itself
    last_end, content, last_on = settle, settle > a, a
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
        lo = max(last_end + 1, starts[-1] + 1)
        p = sustained(s, thr, e_min, r0, r1, reg["gray"] if reg else None)
        if reg and reg["act"][p:p + 3].any():   # walked back on the run region's own signal (small eased-in fades)
            on = region_onset(reg["cells"], reg["act"], p, lo)
        else:
            on = onset(s, thr, e_min, r0, r1, lo, nz)
        major.update(range(on, r1 + 1))
        if content or r0 - last_end - 1 >= QUIET:
            starts.append(on)
            content = False
            last_on = on
        for i in range(r0 + 1, r1 + 1):
            if i in spk and i - starts[-1] >= QUIET:
                starts.append(i)
                last_on = i
            elif i in ons:
                if i - starts[-1] >= QUIET and i - last_on > stag:
                    starts.append(max(starts[-1] + 1, region_onset(reg["cells"], reg["act"], i, starts[-1] + 1,
                                                                    dil(ons[i], 1, 1))))
                last_on = i               # within the stagger gap: the same beat goes on
            elif (i - max(starts[-1], r0) >= BASE and (surge(s, d, i, e_min) or ambient_rise(s, i, thr, e_min))
                  and not staggered(s, i, r0, thr)
                  and (not reg or novelty(reg["cells"], reg["act"], i) >= NOVEL)):
                starts.append(i)
                changes.add(i)
                last_on = i
        last_end = r1
    return starts, major, minor, changes


def _comps(m: np.ndarray) -> list[np.ndarray]:
    """Groups of active cells (8-connected after a 1-cell dilation)."""
    import cv2
    n, lab = cv2.connectedComponents(dil(m, 1, 1).astype(np.uint8), connectivity=8)
    return [(lab == k) & m for k in range(1, n)]


def _near(prev: np.ndarray, cur: np.ndarray) -> bool:
    """Any active cell of cur within 2 rows / 1 column of an active cell of prev."""
    return bool((dil(prev, 2, 1) & cur).any())


def net_noise(gray: np.ndarray) -> float:
    """The clip's noise for region_net: median over frames of mean |avg of 3 frames - avg of the 3 before| (gray)."""
    g = gray.astype(np.float32)
    k = (len(g) // 3) * 3
    if k < 6:
        return 0.0
    m = g[:k].reshape(k // 3, 3, *g.shape[1:]).mean(axis=1)
    return float(np.median(np.abs(m[1:] - m[:-1]).mean(axis=(1, 2))))


def region_net(gray: np.ndarray, reg: np.ndarray, f_a: int, f_b: int, ref: float = 0.0) -> float:
    """Net change of a cell region from frame f_a (before) to f_b (after), on gray NET_W thumbnails: mean |avg of the
    3 frames from f_b - avg of the 3 frames ending at f_a| over the region's pixels, minus the clip's noise `ref`."""
    h, w = gray.shape[1:]
    ry = np.linspace(0, h, GRID_R + 1).astype(int)
    cx = np.linspace(0, w, GRID_C + 1).astype(int)
    m = np.repeat(np.repeat(reg, np.diff(ry), axis=0), np.diff(cx), axis=1)
    if not m.any():
        return 0.0
    before = gray[max(0, f_a - 2):f_a + 1].astype(np.float32).mean(axis=0)
    net = float(np.abs(gray[f_b:f_b + 3].astype(np.float32).mean(axis=0) - before)[m].mean())
    return max(0.0, net - ref)


def chains(cells: np.ndarray, cthr: np.ndarray, keep: np.ndarray, major: set[int], a: int, b: int,
           gray: np.ndarray | None = None, fps: float = 30.0, ref: float = 0.0) -> list[tuple[int, int]]:
    """Slow continuous change: per-cell activity over the cell's noise threshold, frame after frame (gaps <= CONT_GAP,
    major-run frames neutral), each frame's cell group next to the chain's previous one (a cursor, a drawing tip);
    several chains can run at once. Chains of the same region with a pause < CONT_JOIN_MS are joined (typing with
    word pauses): >= half of the later chain's cells lie in the earlier one's region (dilated 3 rows / 1 column) and
    neither region is > 4x the other. Kept if the chain spans >= CONT_W frames, >= CONT_FILL of its
    non-major, non-pause frames active, covers <= CONT_AREA of the cells, does not decay (second half >= CONT_FLAT x
    first half: not an ease-out tail), and its region at the end differs from the start (net >= NET_MIN)."""
    act = (cells > cthr) & keep[None, :, None]
    n_cells = max(1, int(keep.sum()) * GRID_C)
    n_maj = lambda x, y: sum(x < m < y for m in major)
    open_, done = [], []
    for i in range(a + 1, b + 1):
        if i in major:
            continue
        for c in [c for c in open_ if i - c["f"][-1] - n_maj(c["f"][-1], i) > CONT_GAP + 1]:
            open_.remove(c)
            done.append(c)
        if not act[i].any():
            continue
        for g in _comps(act[i]):
            val = float(cells[i][g].sum())
            c = next((c for c in open_ if _near(c["m"], g)), None)
            if c is None:
                open_.append({"f": [i], "v": [val], "m": g, "u": g.copy(), "pause": 0})
            elif c["f"][-1] == i:
                c["m"], c["u"], c["v"][-1] = c["m"] | g, c["u"] | g, c["v"][-1] + val
            else:
                c["f"].append(i)
                c["v"].append(val)
                c["m"], c["u"] = g, c["u"] | g
    done += open_
    done.sort(key=lambda c: c["f"][0])
    join = max(1, int(round(CONT_JOIN_MS * fps / 1000)))
    merged: list[dict] = []
    for c in done:
        nc = int(c["u"].sum())
        p = next((p for p in reversed(merged) if 0 < c["f"][0] - p["f"][-1] < join
                  and (dil(p["u"], 3, 1) & c["u"]).sum() >= 0.5 * nc
                  and int(p["u"].sum()) <= 4 * nc + 4 and nc <= 4 * int(p["u"].sum()) + 4), None)
        if p is None:
            merged.append(c)
            continue
        gap = c["f"][0] - p["f"][-1] - 1 - n_maj(p["f"][-1], c["f"][0])
        p["pause"] += gap if gap > CONT_GAP else 0
        p["f"], p["v"], p["u"], p["m"] = p["f"] + c["f"], p["v"] + c["v"], p["u"] | c["u"], c["m"]
    out = []
    for c in merged:
        fr, vals = c["f"], c["v"]
        span = fr[-1] - fr[0] + 1 - n_maj(fr[0] - 1, fr[-1] + 1) - c["pause"]
        h = len(vals) // 2
        if not (fr[-1] - fr[0] + 1 >= CONT_W and span > 0 and len(fr) / span >= CONT_FILL
                and c["u"].sum() / n_cells <= CONT_AREA and np.mean(vals[h:]) >= CONT_FLAT * np.mean(vals[:h])):
            continue
        if gray is not None and region_net(gray, dil(c["u"], 1, 1), max(fr[0] - 1, 0),
                                           min(fr[-1] + 1, len(gray) - 1), ref) < NET_MIN:
            continue
        on = region_onset(cells, act, fr[0], max(a + 1, fr[0] - 2 * BASE), c["u"])   # eased start of a slow change
        out.append((on, fr[-1]))
    return out


def describe(ctx: dict, f0: int, f1: int, kind: str, n_minor: int, change: bool = False,
             span: tuple[int, int] | None = None, from_: int | None = None) -> dict:
    """One beat row. Active frames: the chain/event span, else major-run frames from `from_` (default f0)."""
    s, q, thr, spk, major, fps = ctx["s"], ctx["q"], ctx["thr"], ctx["spk"], ctx["major"], ctx["fps"]
    g0 = f0 if from_ is None else from_
    act = list(range(max(span[0], f0), min(span[1], f1) + 1)) if span else \
        [i for i in range(g0, f1 + 1) if i in major or (i == g0 and s[i] > thr)]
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
    reg = ctx["act"][(span or (first,))[0]:(span or (0, last))[1] + 1].any(axis=0)
    if not reg.any():
        reg = ctx["keep"][:, None] & np.ones((GRID_R, GRID_C), bool)
    if span:                              # the chain / event's own net change (the rule that kept it)
        fa, fb = max(span[0] - 1, 0), min(span[1] + 1, len(ctx["gray"]) - 1)
    else:
        fa, fb = max(f0 - 1, 0), max(f0, f1 - 2)
    d_state = round(region_net(ctx["gray"], dil(reg, 1, 1), fa, fb, ctx["ref"]), 1)
    active_ms = round((last - first + 1) * 1000 / fps)
    if not kind:
        kind = "cut" if first in spk else "change" if change else "motion"
    end = "back to start" if d_state < NET_MIN else f"new state d{d_state}"
    if kind == "event":                   # kept because it holds: its changed pixels NET frames later
        end = f"holds, {ctx['ev_px'].get(span[0], 0)} px changed"
    what = {"transition": f"{where}", "cut": f"instant change, {where}", "change": f"picture change mid-motion, {where}",
            "continuous": f"slow change under the frame threshold, {where}", "motion": f"{where}",
            "event": f"small sharp change, {where}"}[kind]
    margin = float(s[first]) / thr if thr else 1.0
    b.update(kind=kind, first=first, last=last, peak=round(float(s[first:last + 1].max()), 2),
             what=f"{what} {active_ms}ms; {end}{tail}", conf=0.7 if span else 0.9 if margin >= 2 else 0.7)
    return b


def detect(video: Path, meta: dict, scenes: list[dict]) -> dict:
    A = activity(video, meta)
    raw = A["cells"]
    cells, cnt, thumbs, gray = denoise(raw), A["cnt"], A["thumbs"], A["gray"]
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
    nz = noise(s)
    thr = threshold(s)
    spk = spikes(s, thr)
    d = state_change(thumbs)
    cthr = cell_thresholds(raw, cells, s <= thr, keep)
    act = (cells > cthr) & keep[None, :, None]
    lv = pixel_level(nz)
    ref = net_noise(gray)
    guard = max(1, int(round(TR_GUARD_MS * fps / 1000)))
    nxt = {sc["id"]: bool((sc2.get("in") or {}).get("type") not in (None, "cut")) for sc, sc2 in zip(scenes, scenes[1:])}
    ev_px = max(EV_MIN_PX, EV_AREA * A["px"])
    align = max(1, int(round(CAP_ALIGN_MS * fps / 1000)))
    out, strips_cov = [], []
    for sc, a, b in scene_ranges(scenes, n):
        tr = transition(sc.get("in") or {}, a, fps) if a > 0 else None
        gradual = bool(tr) and tr["f"][2] > a
        settle = min(tr["f"][2], b) if gradual else a
        reg = {"cells": cells, "act": act, "fps": fps, "gray": gray,
               "onsets": region_onsets(cells, act, cthr, settle + 1, b, fps)}
        starts, major, minor, changes = segment(s, d, thr, spk, a, b, settle, reg)
        ctx = {"s": s, "q": q, "thr": thr, "spk": spk, "major": major, "fps": fps, "act": act, "keep": keep,
               "gray": gray, "ref": ref}
        c_a = settle + guard if gradual else settle      # gradual transition ends are measured to +-2 frames:
        c_b = b - guard if nxt.get(sc["id"]) else b       # their tails do not start slow-change chains
        cont = {c0: (c0, c1) for c0, c1 in chains(cells, cthr, keep, major, c_a, c_b, gray, fps, ref)
                if all(abs(c0 - x) > QUIET for x in starts)}
        starts = sorted(set(starts) | set(cont))
        ev_list = events(A["cd"][:, lv], A["cn"][:, lv], keep, settle + 1, b, ev_px,
                         cells, major)
        evs = {i: (i, min(i + EV_LEN - 1, b)) for i, _ in ev_list if all(abs(i - x) > QUIET for x in starts)}
        ctx["ev_px"] = dict(ev_list)
        starts = sorted(set(starts) | set(evs))
        spans, kinds = {**cont, **evs}, {**{k: "continuous" for k in cont}, **{k: "event" for k in evs}}
        lead = {}
        if gradual and settle < b:        # the transition beat is [t0, t1]; the next beat starts at t1 + 1
            after = [x for x in starts if x > settle]
            if after and after[0] != settle + 1:
                x = after[0]
                if x in spans:
                    spans[settle + 1], kinds[settle + 1] = spans.pop(x), kinds.pop(x)
                starts.remove(x)
                lead[settle + 1] = x      # its activity (first) starts at the content onset, not in the transition tail
            starts = sorted(set(starts) | {settle + 1})
        bs = []
        for k, f0 in enumerate(starts):
            f1 = starts[k + 1] - 1 if k + 1 < len(starts) else b
            n_minor = sum(f0 <= m <= f1 for m in minor)
            kind = "transition" if (k == 0 and gradual) else kinds.get(f0, "")
            span = spans.get(f0)
            beat = describe(ctx, f0, f1, kind, n_minor, f0 in changes, span, lead.get(f0, f0))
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
    beats = [b for sc in out for b in sc["beats"]]
    gaps = []
    for b in beats:
        b["strip"], g = strip_range(b)
        gaps += g
    covered = np.zeros(n, bool)
    for r in [b["strip"] for b in beats] + gaps:
        covered[r[0]:r[1] + 1] = True
    return {"v": f"beats/{BEATS_VERSION}", "video": str(Path(video).resolve()), "fps": fps, "n": n, "thr": thr,
            "floor": FLOOR, "noise": [round(nz[0], 3), round(nz[1], 3)], "e_min": min_energy(thr),
            "cell_noise": round(float(cell_noise(raw)[0][keep].mean()), 3),
            "pix_level": LEVELS[lv], "ev_px": round(ev_px, 1),
            "signal": "max(global, quadrant) mean |frame - previous| outside the caption band, colour 0-255",
            "band": band and {"rows": band, "y": [round(band[0] / GRID_R, 3), round((band[1] + 1) / GRID_R, 3)]},
            "caption_cols": ["f", "t_ms", "act"],
            "caption_events": [[i, round(i * 1000 / fps), round(float(cap[i]), 1)] for i in swaps],
            "gaps": gaps, "coverage": round(float(covered.mean()), 4),
            "scenes": out, "_curve": {"s": s, "cap": cap}}


def strip_range(b: dict) -> tuple[list[int], list[list[int]]]:
    """A beat's strip range [f0, last + STRIP_REST] (the whole beat if that is close), plus gap ranges for the
    lead-in before its activity and the rest after it when they are longer than STRIP_REST."""
    if b["first"] is None or b["kind"] == "transition":
        return [b["f0"], b["f1"]], []
    a = b["f0"] if b["first"] - b["f0"] <= STRIP_REST else b["first"] - 1
    z = b["f1"] if b["f1"] - b["last"] <= 2 * STRIP_REST else b["last"] + STRIP_REST
    gaps = ([[b["f0"], a - 1]] if a > b["f0"] else []) + ([[z + 1, b["f1"]]] if z < b["f1"] else [])
    return [a, z], gaps


def strip_frames(b: dict, n: int) -> list[int]:
    """<= STRIP_TILES frames over the strip range: dense over the active part, one tile for each still side."""
    a, z = b["strip"]
    if z - a + 1 <= STRIP_TILES or b["first"] is None:
        return filmstrip.pick_range(a, z, STRIP_TILES)
    fa, fz = max(a, b["first"] - 1), min(z, b["last"] + 1)
    ends = [x for x in (a if a < fa else None, z if z > fz else None) if x is not None]
    return sorted(set(filmstrip.pick_range(fa, fz, STRIP_TILES - len(ends))) | set(ends))


def strips(video: Path, meta: dict, data: dict, out_dir: Path, project: str) -> list[Path]:
    """One filmstrip per beat (<= 12 exact frames, adaptive spacing) + one per gap range, so every frame of the
    video lies inside some strip's range (coverage in beats.md)."""
    beats = [b for sc in data["scenes"] for b in sc["beats"]]
    picks = {b["id"]: strip_frames(b, data["n"]) for b in beats}
    gpicks = {f"gap_f{g[0]:04d}-f{g[1]:04d}": filmstrip.pick_range(g[0], g[1], STRIP_TILES) for g in data["gaps"]}
    imgs = filmstrip.frames(video, [f for fs in [*picks.values(), *gpicks.values()] for f in fs], meta, width=STRIP_W)
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.jpg"):
        old.unlink()
    paths = []
    for b in beats:
        head = f"{project} {b['id']} {b['kind']}  {fmt_ms(b['t0_ms'])}-{fmt_ms(b['t1_ms'])}  {b['what']}"
        img = filmstrip.render([("", picks[b["id"]])], imgs, data["fps"], head)
        paths.append(filmstrip.write(out_dir / f"{b['id']}.jpg", img))
    for name, fs in gpicks.items():
        img = filmstrip.render([("", fs)], imgs, data["fps"], f"{project} {name}  rest between beats (no change)")
        paths.append(filmstrip.write(out_dir / f"{name}.jpg", img))
    return paths


def table_md(data: dict, project: str, pdir: Path | None = None) -> str:
    band, caps = data["band"], data["caption_events"]
    med, sig = data["noise"]
    by = "the floor" if data["thr"] <= data["floor"] else "the clip's noise"
    L = [f"# Beats: {project}", "",
         f"Video: `{data['video']}`" + (f"  Project dir: `{pdir}`" if pdir else ""), "",
         f"{sum(len(s['beats']) for s in data['scenes'])} beats in {len(data['scenes'])} scenes at {data['fps']:g} fps. "
         f"Frame N is at N * 1000 / fps ms. All rows src measured.",
         f"Threshold {data['thr']} = max(floor {data['floor']}, median {med} + {K:g} x sigma {sig}) of the frame "
         f"signal over the quieter half of the frames, after removing each cell's own noise (mean "
         f"{data['cell_noise']}); set by {by}. Events: pixels changed by > {data['pix_level']} levels, "
         f">= {data['ev_px']} px.",
         "Conventions: beat start = first frame of change (walked back to the pre-beat baseline); scene cut = "
         "transition mid; a transition beat is exactly transition t0-t1, the next beat starts at t1 + 1.",
         (f"Caption band: {band['y'][0]:.2f}-{band['y'][1]:.2f} of the height, masked; {len(caps)} swaps are "
          f"caption events, not beats; `cap` = a swap within {CAP_ALIGN_MS} ms of the beat start.")
         if band else "Caption band: none found.",
         f"Filmstrips: `analysis/sheets/beats/<id>.jpg` + {len(data['gaps'])} gap strips `gap_f<a>-f<b>.jpg`; "
         f"coverage {data['coverage'] * 100:.1f} % of {data['n']} frames (view <= 3 per step, in order).", "",
         "| id | t0 | t1 | frames | active | peak | cap | what changed |", "|---|---|---|---|---|---|---|---|"]
    for sc in data["scenes"]:
        for b in sc["beats"]:
            act = "-" if b["first"] is None else \
                f"f{b['first']}-f{b['last']} ({round((b['last'] - b['first'] + 1) * 1000 / data['fps'])} ms)"
            L.append(f"| {b['id']} | {fmt_ms(b['t0_ms'])} | {fmt_ms(b['t1_ms'])} | {b['f0']}-{b['f1']} | {act} | "
                     f"{b['peak']} | {'cap' if b.get('caption_aligned') else ''} | {b['kind']}: {b['what']} |")
    trs = [f"{sc['id']} {t['type']}" + (f" ({t['incoming']})" if t.get("incoming") else "")
           + f" f{t['f'][0]}/f{t['f'][1]}/f{t['f'][2]}" for sc in data["scenes"] if (t := sc["transition"])]
    if trs:
        L += ["", "Scene boundaries (transition t0/mid/t1, incoming in brackets): " + "; ".join(trs) + "."]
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

"""Beats: scenes split into measured sub-steps from a native-fps activity curve.

Method ported from reanimate (MIT, (c) 2026 Niaz Morshed; references/analysis.md "Reading frames" and the activity
curve of scripts/compare.ts), reimplemented in Python/NumPy: per frame, how much changed since the previous frame;
an element's start is its first changed frame, its duration (last - first + 1) / fps. Burst runs and pre/post change
magnitude follow scripts/beats.py (local Phase 3 script), folded in here.

Signal: mean |frame - previous| in colour (0-255) at <= DEC_W px, globally and per quadrant; s = max of the five, so
a small element in one quadrant still registers. Threshold = max(FLOOR, median + K * 1.4826 * MAD) over the quieter half of the frames.
Scene frame ranges come from scenes.json; a gradual transition is the first beat of the incoming scene.
Inside a scene a beat starts at the scene start, at the first changed frame of an active run that follows >= QUIET
still frames, or at a spike (a one-frame state change much larger than its neighbours, e.g. a merged sub-cut).
Runs whose summed activity is below e_min (caption word updates, compression flicker) never start a beat; they are
counted as minor changes. Inside a run a beat also starts at a surge: activity jumps
over the run's recent level and the picture turns into another one (e.g. a dissolve with no still gap).
A beat runs until the next one starts, so it is "the action plus the rest after it". All values are measured.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

from engine.analyzer import filmstrip
from engine.analyzer.metadata import require
from engine.common import CliError, fmt_ms, write_atomic, write_json

BEATS_VERSION = "1"
DEC_W, THUMB_W = 320, 64
FLOOR, K = 0.25, 3.0
MERGE, QUIET = 2, 4                 # frames: bridge gaps <= MERGE inside a run; a new beat needs >= QUIET still frames
SPIKE_X, SPIKE_MIN = 3.0, 2.0       # spike: s >= max(SPIKE_MIN, e_min) and >= SPIKE_X * its neighbourhood
E_MIN, E_X = 4.0, 8.0               # a beat's run needs sum(s) >= max(E_MIN, E_X * thr)
STATE_W, STATE_MIN = 3, 5.0         # windowed state change: mean |thumb[i+W] - thumb[i-W]| (0-255 at THUMB_W)
BASE, RISE_X = 8, 1.5               # surge inside a run: >= RISE_X x median of the previous BASE frames
QUADS = ("TL", "TR", "BL", "BR")
STRIP_TILES, STRIP_W = 12, 360


def activity(video: Path, meta: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """One native-fps decode -> (global[n], quadrants[n, 4], thumbs[n, h, THUMB_W, 3]); index 0 has no previous."""
    import cv2
    require("ffmpeg")
    w = min(DEC_W, meta["w"]) // 2 * 2
    h = max(2, int(round(meta["h"] * w / meta["w"])) // 2 * 2)
    cmd = ["ffmpeg", "-v", "error", "-i", str(video), "-an", "-sn", "-vf", f"scale={w}:{h}:flags=area",
           "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    g, q, thumbs, prev = [], [], [], None
    th = max(2, int(round(h * THUMB_W / w)))
    hy, hx = h // 2, w // 2
    try:
        while True:
            buf = p.stdout.read(w * h * 3)
            if len(buf) < w * h * 3:
                break
            f = np.frombuffer(buf, np.uint8).reshape(h, w, 3)
            thumbs.append(cv2.resize(f, (THUMB_W, th), interpolation=cv2.INTER_AREA))
            if prev is None:
                g.append(0.0)
                q.append([0.0] * 4)
            else:
                d = np.abs(f.astype(np.int16) - prev.astype(np.int16)).mean(axis=2)
                g.append(float(d.mean()))
                q.append([float(d[:hy, :hx].mean()), float(d[:hy, hx:].mean()), float(d[hy:, :hx].mean()),
                          float(d[hy:, hx:].mean())])
            prev = f
    finally:
        p.stdout.close()
        p.wait()
    if len(g) < 2:
        raise CliError(f"could not decode {video.name} for the activity curve", "bad_video")
    return np.round(np.array(g), 3), np.round(np.array(q), 3), np.stack(thumbs)


def threshold(s: np.ndarray) -> float:
    """Noise floor from the quieter half of the frames (motion-heavy videos must not raise it), robust spread."""
    lo = np.sort(s[1:])[: max(1, (len(s) - 1) // 2)]
    med = float(np.median(lo))
    mad = float(np.median(np.abs(lo - med)))
    return round(max(FLOOR, med + K * 1.4826 * mad), 3)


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
    minor changes (caption word updates, compression flicker): counted in the beat, never split it."""
    return round(max(E_MIN, E_X * thr), 3)


def spikes(s: np.ndarray, thr: float) -> set[int]:
    """One-frame state changes: much larger than the frames around them (a cut or swap with no still gap)."""
    out = set()
    lim = max(SPIKE_MIN, min_energy(thr))
    for i in range(1, len(s)):
        if s[i] < lim:
            continue
        nb = np.concatenate([s[max(1, i - 3):i], s[i + 1:i + 4]])
        if nb.size == 0 or s[i] >= SPIKE_X * max(float(np.median(nb)), thr):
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


def scene_ranges(scenes: list[dict], n: int) -> list[tuple[dict, int, int]]:
    def start(inn: dict) -> int:          # a cut: the first new frame; a gradual transition: its first frame
        if inn.get("type") in (None, "cut") or len(inn.get("frames") or []) != 2:
            return int(inn.get("frame", (inn.get("frames") or [0])[-1]))
        return int(inn["frames"][0])
    starts = [start(s.get("in") or {}) for s in scenes]
    starts[0] = 0
    return [(s, a, (starts[k + 1] - 1 if k + 1 < len(starts) else n - 1)) for k, (s, a) in enumerate(zip(scenes, starts))]


def segment(s: np.ndarray, d: np.ndarray, thr: float, spk: set[int], a: int, b: int,
            settle: int) -> tuple[list[int], set[int], list[int], set[int]]:
    """Beats inside [a, b] -> (starts, frames of major runs, starts of minor runs, starts that are state changes).
    `settle` = last frame of the incoming transition (or a)."""
    starts, major, minor, changes = [a], set(), [], set()
    e_min = min_energy(thr)
    inner = [bool(s[i] > thr) for i in range(a, b + 1)]
    inner[0] = False
    major.update(i for i in range(a, settle + 1) if s[i] > thr)          # the incoming transition itself
    last_end = settle
    for r0, r1 in runs(inner, MERGE):
        r0, r1 = r0 + a, r1 + a
        if r1 <= settle:
            continue
        r0 = max(r0, settle + 1)
        if float(s[r0:r1 + 1].sum()) < e_min:
            minor.append(r0)
            continue
        major.update(range(r0, r1 + 1))
        if r0 - last_end - 1 >= QUIET:
            starts.append(r0)
        for i in range(r0 + 1, r1 + 1):
            if i in spk and i - starts[-1] >= QUIET:
                starts.append(i)
            elif i - max(starts[-1], r0) >= BASE and surge(s, d, i, e_min):
                starts.append(i)
                changes.add(i)
        last_end = r1
    return starts, major, minor, changes


def describe(s, q, thr, thumbs, f0: int, f1: int, kind_hint: str, fps: float, spk: set[int], major: set[int],
             n_minor: int, change: bool = False) -> dict:
    act = [i for i in range(f0, f1 + 1) if i in major or (i == f0 and s[i] > thr)]
    before = thumbs[max(f0 - 1, 0)].astype(np.int16)
    d_state = round(float(np.abs(thumbs[f1].astype(np.int16) - before).mean()), 2)
    b = {"f0": f0, "f1": f1, "t0_ms": round(f0 * 1000 / fps), "t1_ms": round((f1 + 1) * 1000 / fps), "d_state": d_state}
    if not act:
        b.update(kind="hold", first=None, last=None, active_ms=0, peak=round(float(s[f0:f1 + 1].max()), 2), quads=[],
                 minor=n_minor, what="nothing moves" + (f" (+{n_minor} minor changes)" if n_minor else ""), conf=0.9)
        return b
    first, last = act[0], act[-1]
    pk = first + int(np.argmax(s[first:last + 1]))
    share = q[first:last + 1].sum(axis=0)
    quads = [QUADS[j] for j in range(4) if share.sum() > 0 and share[j] / share.sum() >= 0.15]
    where = "whole frame" if len(quads) == 4 else ",".join(quads) or "-"
    active_ms = round((last - first + 1) * 1000 / fps)
    jump = first in spk
    kind = kind_hint if kind_hint == "transition" else "cut" if jump else "change" if change else "motion"
    rest = "" if last - first <= 1 else f", activity continues to f{last} ({active_ms} ms)"
    end = "returns to its start state" if d_state < 1.0 else f"new state (d {d_state})"
    what = {"transition": f"transition in ({where}), {active_ms} ms active; {end}",
            "cut": f"instant change at f{first} ({where}){rest}; {end}",
            "change": f"state change in continuous motion ({where}) from f{first}{rest}; {end}",
            "motion": f"motion in {where}, {active_ms} ms (f{first}-f{last}); {end}"}[kind]
    if n_minor:
        what += f" (+{n_minor} minor changes)"
    margin = float(s[first]) / thr if thr else 1.0
    b.update(kind=kind, first=first, last=last, active_ms=active_ms, peak=round(float(s[pk]), 2), peak_f=pk,
             quads=quads, minor=n_minor, what=what, conf=0.9 if margin >= 2 else 0.7)
    return b


def detect(video: Path, meta: dict, scenes: list[dict]) -> dict:
    g, q, thumbs = activity(video, meta)
    n, fps = len(g), meta["fps"]
    s = np.maximum(g, q.max(axis=1))
    thr = threshold(s)
    spk = spikes(s, thr)
    d = state_change(thumbs)
    out = []
    for sc, a, b in scene_ranges(scenes, n):
        inn = sc.get("in") or {}
        gradual = inn.get("type") not in (None, "cut") and len(inn.get("frames") or []) == 2 and inn["frames"][1] > a
        settle = min(inn["frames"][1], b) if gradual else a
        starts, major, minor, changes = segment(s, d, thr, spk, a, b, settle)
        bs = []
        for k, f0 in enumerate(starts):
            f1 = starts[k + 1] - 1 if k + 1 < len(starts) else b
            n_minor = sum(f0 <= m <= f1 for m in minor)
            beat = describe(s, q, thr, thumbs, f0, f1, "transition" if (k == 0 and gradual) else "", fps, spk,
                            major, n_minor, f0 in changes)
            if k == 0 and not gradual and a > 0 and beat["kind"] != "hold":
                beat["what"] = "scene starts with a cut; " + beat["what"]
            bs.append({"id": f"{sc['id']}.B{k + 1}", **beat, "src": "measured"})
        out.append({"id": sc["id"], "f0": a, "f1": b, "beats": bs})
    return {"v": f"beats/{BEATS_VERSION}", "fps": fps, "n": n, "thr": thr, "floor": FLOOR, "e_min": min_energy(thr),
            "signal": "max(global, quadrant) mean |frame - previous|, colour 0-255",
            "act": [round(float(v), 2) for v in s], "scenes": out}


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


def table_md(data: dict, project: str) -> str:
    L = [f"# Beats: {project}", "",
         f"{sum(len(s['beats']) for s in data['scenes'])} beats in {len(data['scenes'])} scenes at {data['fps']:g} fps "
         f"(activity threshold {data['thr']}). Frame N is at N * 1000 / fps ms. All rows src measured.",
         "Filmstrips: `analysis/sheets/beats/<id>.jpg` (view <= 3 per step, in beat order).", "",
         "| id | t0 | t1 | frames | active | peak | what changed |", "|---|---|---|---|---|---|---|"]
    for sc in data["scenes"]:
        for b in sc["beats"]:
            act = "-" if b["first"] is None else f"f{b['first']}-f{b['last']} ({b['active_ms']} ms)"
            L.append(f"| {b['id']} | {fmt_ms(b['t0_ms'])} | {fmt_ms(b['t1_ms'])} | {b['f0']}-{b['f1']} | {act} | "
                     f"{b['peak']} | {b['kind']}: {b['what']} |")
    return "\n".join(L) + "\n"


def write_outputs(an: Path, data: dict, project: str) -> list[Path]:
    write_json(an / "beats.json", data)
    write_atomic(an / "beats.md", table_md(data, project))
    return [an / "beats.json", an / "beats.md"]

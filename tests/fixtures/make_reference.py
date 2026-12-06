#!/usr/bin/env python3
"""Generate the synthetic reference video plus its ground truth.

12 s, 1280x720, 30 fps, 4 scenes:
  S1 0-3000      hard start; dot moves left->right (power2.inOut)
  S2 3000-6000   hard cut in; square drops from above (power2.out)
  S3 6000-9000   500 ms crossfade centred on 6000 (5750-6250); bar slides in from the right (power2.out)
  S4 9000-12000  hard cut in; title fades in (linear), dot moves diagonally (power2.inOut)
Each scene has a large static or fading title. Everything is computed from the tables below, so the truth
file is exact. Output is deterministic: same code = byte-identical MP4 (single-threaded x264, bitexact).

With --beats it writes beats.mp4 + beats.truth.json instead: 6 s, 640x360, ONE constant-background scene with
6 known beats (a still opening, a slide-in, a fade-in, a 3-square stagger, a slide-in, and a one-frame state change
while that slide is still moving). Truth = first changed frame of each beat (floor(t0 * fps / 1000) + 1).

With --captions it writes captions.mp4 + captions.truth.json: 10 s, 360x640 (9:16), one light scene with a caption
pill that swaps its text every 600 ms (sharp swap, then a 133 ms word fade) and 6 beats outside it: a slide-in
(within 200 ms of a swap), a typewriter line and a drawn line (each frame below the activity threshold), a 4-tile
stagger (200 ms apart) whose last tile is bigger, an eased-in fade (truth = first frame whose box changes >= 1 level), a
slide that starts 3 frames after a one-frame blip, and a sparse line diagram that exits while a dot floats. Truth: beat start frames, caption swap frames.

usage: make_reference.py [--out DIR] [--beats | --captions] [--json] [--force]
Exit codes: 0 ok, 1 error, 2 usage, 3 missing dependency.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path

GEN_VERSION = "2"
W, H, FPS, DUR_MS = 1280, 720, 30, 12000
N_FRAMES = FPS * DUR_MS // 1000
FADE = {"t_ms": 6000, "t0_ms": 5750, "t1_ms": 6250}
FONT_SCALE, FONT_THICK = 5.0, 12  # cv2.FONT_HERSHEY_DUPLEX: ~0.15 * H cap height

# Element tables. Positions are normalised centres; sizes in px. Motion t0/dur in absolute ms.
SCENES = [
    {"id": "S1", "t0_ms": 0, "t1_ms": 3000, "bg": "#14213d", "in": "none",
     "elements": [
         {"id": "S1.title", "kind": "text", "text": "ALPHA", "color": "#ffffff", "at": [0.5, 0.33]},
         {"id": "S1.dot", "kind": "circle", "size": [120, 120], "color": "#fca311",
          "motion": {"type": "move", "t0": 500, "dur": 2000, "ease": "power2.inOut",
                     "from": [0.15, 0.70], "to": [0.85, 0.70]}},
     ]},
    {"id": "S2", "t0_ms": 3000, "t1_ms": 6000, "bg": "#e76f51", "in": "cut",
     "elements": [
         {"id": "S2.title", "kind": "text", "text": "BRAVO", "color": "#ffffff", "at": [0.5, 0.30]},
         {"id": "S2.square", "kind": "rect", "size": [160, 160], "color": "#264653",
          "motion": {"type": "move", "t0": 3300, "dur": 1200, "ease": "power2.out",
                     "from": [0.5, -0.15], "to": [0.5, 0.68]}},
     ]},
    {"id": "S3", "t0_ms": 6000, "t1_ms": 9000, "bg": "#2a9d8f", "in": "fade",
     "elements": [
         {"id": "S3.title", "kind": "text", "text": "GAMMA", "color": "#ffffff", "at": [0.5, 0.33]},
         {"id": "S3.bar", "kind": "rect", "size": [360, 80], "color": "#e9c46a",
          "motion": {"type": "move", "t0": 6500, "dur": 1000, "ease": "power2.out",
                     "from": [1.2, 0.72], "to": [0.5, 0.72]}},
     ]},
    {"id": "S4", "t0_ms": 9000, "t1_ms": 12000, "bg": "#3d348b", "in": "cut",
     "elements": [
         {"id": "S4.title", "kind": "text", "text": "DELTA", "color": "#ffffff", "at": [0.5, 0.45],
          "motion": {"type": "fade", "t0": 9300, "dur": 600, "ease": "linear", "from": 0.0, "to": 1.0}},
         {"id": "S4.dot", "kind": "circle", "size": [100, 100], "color": "#f7b801",
          "motion": {"type": "move", "t0": 9500, "dur": 2000, "ease": "power2.inOut",
                     "from": [0.15, 0.2], "to": [0.85, 0.8]}},
     ]},
]


BEATS = {
    "w": 640, "h": 360, "dur_ms": 6000, "font": (2.0, 5),
    "scenes": [{"id": "S1", "t0_ms": 0, "t1_ms": 6000, "bg": "#1b263b", "in": "none", "elements": [
        {"id": "bar", "kind": "rect", "size": [160, 50], "color": "#e0a458",
         "motion": {"type": "move", "t0": 500, "dur": 600, "ease": "power2.out", "from": [-0.12, 0.3], "to": [0.3, 0.3]}},
        {"id": "dot", "kind": "circle", "size": [80, 80], "color": "#f4f1de", "at": [0.75, 0.3],
         "motion": {"type": "fade", "t0": 1500, "dur": 400, "ease": "linear", "from": 0.0, "to": 1.0}},
        *[{"id": f"sq{k + 1}", "kind": "rect", "size": [50, 50], "color": "#81b29a",
           "motion": {"type": "move", "t0": 2400 + 100 * k, "dur": 300, "ease": "power2.out",
                      "from": [0.3 + 0.2 * k, 1.07], "to": [0.3 + 0.2 * k, 0.75]}} for k in range(3)],
        {"id": "slab", "kind": "rect", "size": [160, 50], "color": "#3d5a80",
         "motion": {"type": "move", "t0": 3500, "dur": 600, "ease": "power2.out", "from": [1.12, 0.55], "to": [0.75, 0.55]}},
        {"id": "flash", "kind": "rect", "size": [140, 60], "color": "#e07a5f", "at": [0.2, 0.88],
         "motion": {"type": "fade", "t0": 3850, "dur": 1, "ease": "linear", "from": 0.0, "to": 1.0}},
    ]}],
    # beat start events (ms): scene start, then each first motion of a beat (staggered squares are one beat)
    "events": [["hold", 0], ["bar", 500], ["dot", 1500], ["stagger", 2400], ["slab", 3500], ["flash", 3850]],
}


CAPTIONS = {
    "w": 360, "h": 640, "dur_ms": 10000, "bg": "#efe9e1",
    "pill": {"at": [0.5, 0.78], "size": [200, 44], "t0": 350, "every": 600, "fade_ms": 133,
             "words": [["make", "this"], ["move", "like"], ["that", "one"], ["every", "time"], ["you", "want"],
                       ["it", "to"], ["look", "good"], ["and", "fast"]]},
    "elements": [
        {"id": "head", "kind": "rect", "size": [220, 40], "color": "#2b2d42",
         "motion": {"type": "move", "t0": 1010, "dur": 500, "ease": "power2.out", "from": [-0.32, 0.12], "to": [0.4, 0.12]}},
        {"id": "type", "kind": "type", "text": "quick brown fox", "color": "#3d405b", "at": [0.08, 0.30],
         "motion": {"type": "type", "t0": 2210, "char_ms": 1000 / 15}},
        {"id": "line", "kind": "line", "color": "#e07a5f", "from": [0.08, 0.36], "to": [0.85, 0.36], "thick": 3,
         "motion": {"type": "draw", "t0": 3810, "dur": 600, "ease": "linear"}},
        *[{"id": f"tile{k + 1}", "kind": "rect", "size": [50, 50] if k < 3 else [130, 100], "color": "#3d5a80",
           "motion": {"type": "move", "t0": 5010 + 200 * k, "dur": 200, "ease": "power2.out",
                      "from": [1.2, 0.55], "to": [[0.15, 0.55], [0.32, 0.55], [0.49, 0.55], [0.78, 0.55]][k]}}
          for k in range(4)],
        {"id": "fade", "kind": "rect", "size": [60, 60], "color": "#3d405b", "at": [0.8, 0.92],
         "motion": {"type": "fade", "t0": 6610, "dur": 900, "ease": "power2.in", "from": 0.0, "to": 1.0}},
        {"id": "blip", "kind": "rect", "size": [16, 16], "color": "#8d99ae", "at": [0.2, 0.92],
         "motion": {"type": "fade", "t0": 8040, "dur": 1, "ease": "linear", "from": 0.0, "to": 1.0}},
        {"id": "slab", "kind": "rect", "size": [140, 44], "color": "#81b29a",
         "motion": {"type": "move", "t0": 8143, "dur": 500, "ease": "power2.out", "from": [1.25, 0.62], "to": [0.7, 0.62]}},
        {"id": "float", "kind": "float", "size": [30, 30], "color": "#e07a5f", "at": [0.3, 0.66], "amp": [0.15, 0.03],
         "period_ms": 1600, "t0": 8143},
        {"id": "diagram", "kind": "diagram", "color": "#2b2d42", "thick": 3,
         "lines": [[[0.1, 0.40], [0.5, 0.40]], [[0.1, 0.43], [0.5, 0.43]], [[0.1, 0.46], [0.5, 0.46]]],
         "dots": [[0.6, 0.43], [0.7, 0.43], [0.8, 0.43], [0.9, 0.43]], "r": 9,
         "motion": {"type": "fade", "t0": 9400, "dur": 100, "ease": "linear", "from": 1.0, "to": 0.0}},
    ],
    # beat start events (ms); the stagger is one beat; the blip (8040) is not a beat; a floating dot keeps
    # activity up from 8143, so the sparse diagram's exit at 9400 has no quiet gap before it
    "events": [["hold", 0], ["head", 1010], ["type", 2210], ["line", 3810], ["stagger", 5010], ["fade", 6610],
               ["slab", 8143], ["exit", 9400]],
}


def pill_state(t: float) -> tuple[str, str, float]:
    """Caption pill at t: (first word, second word, second word opacity). Swaps are instant; the word fades in."""
    c = CAPTIONS["pill"]
    k = int((t - c["t0"]) // c["every"]) + 1 if t >= c["t0"] else 0
    w1, w2 = c["words"][k % len(c["words"])]
    since = t - (c["t0"] + (k - 1) * c["every"]) if k else t
    return w1, w2, min(max((since - c["fade_ms"]) / c["fade_ms"], 0.0), 1.0)


def make_captions(cv2, np, out: Path) -> dict:
    """Render the CAPTIONS clip (globals swapped, then restored) and its truth."""
    g = globals()
    saved = {k: g[k] for k in ("W", "H", "DUR_MS", "N_FRAMES", "SCENES", "FADE")}
    sc = {"id": "S1", "t0_ms": 0, "t1_ms": CAPTIONS["dur_ms"], "bg": CAPTIONS["bg"], "in": "none",
          "elements": [*CAPTIONS["elements"], {"id": "pill", "kind": "pill", "at": CAPTIONS["pill"]["at"]}]}
    try:
        g.update(W=CAPTIONS["w"], H=CAPTIONS["h"], DUR_MS=CAPTIONS["dur_ms"], N_FRAMES=FPS * CAPTIONS["dur_ms"] // 1000,
                 SCENES=[sc], FADE={"t_ms": -1, "t0_ms": -2, "t1_ms": -1})
        encode(cv2, np, out)
        n = N_FRAMES
        fade = next(e for e in CAPTIONS["elements"] if e["id"] == "fade")
        x, y, w, h = (round(v * d) for v, d in zip(bbox_norm(cv2, np, fade, fade["at"]), (W, H, W, H)))
        prev, fade_f = None, None
        for i in range(math.floor(fade["motion"]["t0"] * FPS / 1000), n):
            box = frame_at(cv2, np, i)[y:y + h, x:x + w].astype(np.int16)
            if prev is not None and np.abs(box - prev).mean() >= 1.0:
                fade_f = i
                break
            prev = box
    finally:
        g.update(saved)
    starts = {e: 0 if t == 0 else math.floor(t * FPS / 1000) + 1 for e, t in CAPTIONS["events"]}
    starts["fade"] = fade_f
    c = CAPTIONS["pill"]
    swaps = [math.ceil((c["t0"] + k * c["every"]) * FPS / 1000) for k in range(n)
             if c["t0"] + k * c["every"] < CAPTIONS["dur_ms"]]
    return {"gen": GEN_VERSION, "w": CAPTIONS["w"], "h": CAPTIONS["h"], "fps": FPS, "frames": n, "scenes": 1,
            "band": [c["at"][1] - c["size"][1] / 2 / CAPTIONS["h"], c["at"][1] + c["size"][1] / 2 / CAPTIONS["h"]],
            "beats": [{"what": e, "t0_ms": t, "start_f": starts[e]} for e, t in CAPTIONS["events"]],
            "swaps": swaps, "blip_f": math.floor(8040 * FPS / 1000) + 1}


def make_beats(cv2, np, out: Path) -> dict:
    """Render the BEATS clip with this module's drawing code (globals swapped, then restored)."""
    g = globals()
    saved = {k: g[k] for k in ("W", "H", "DUR_MS", "N_FRAMES", "SCENES", "FADE", "FONT_SCALE", "FONT_THICK")}
    try:
        g.update(W=BEATS["w"], H=BEATS["h"], DUR_MS=BEATS["dur_ms"], N_FRAMES=FPS * BEATS["dur_ms"] // 1000,
                 SCENES=BEATS["scenes"], FADE={"t_ms": -1, "t0_ms": -2, "t1_ms": -1},
                 FONT_SCALE=BEATS["font"][0], FONT_THICK=BEATS["font"][1])
        encode(cv2, np, out)
        n = N_FRAMES
    finally:
        g.update(saved)
    starts = [0 if t == 0 else math.floor(t * FPS / 1000) + 1 for _, t in BEATS["events"]]
    return {"gen": GEN_VERSION, "w": BEATS["w"], "h": BEATS["h"], "fps": FPS, "frames": n, "scenes": 1,
            "beats": [{"what": w, "t0_ms": t, "start_f": f} for (w, t), f in zip(BEATS["events"], starts)]}


def ease(name: str, p: float) -> float:
    """GSAP-equivalent eases (power2 = cubic)."""
    p = min(max(p, 0.0), 1.0)
    if name == "linear":
        return p
    if name == "power2.in":
        return p ** 3
    if name == "power2.out":
        return 1 - (1 - p) ** 3
    if name == "power2.inOut":
        return 4 * p ** 3 if p < 0.5 else 1 - (-2 * p + 2) ** 3 / 2
    raise ValueError(f"unknown ease {name}")


def progress(m: dict, t: float) -> float:
    return ease(m["ease"], (t - m["t0"]) / m["dur"])


def bgr(hexc: str) -> tuple[int, int, int]:
    r, g, b = (int(hexc[i:i + 2], 16) for i in (1, 3, 5))
    return (b, g, r)


def text_box(cv2, text: str) -> tuple[int, int, int]:
    (tw, th), base = cv2.getTextSize(text, cv2.FONT_HERSHEY_DUPLEX, FONT_SCALE, FONT_THICK)
    return tw, th, base


def element_state(el: dict, t: float) -> tuple[list[float], float]:
    """Return (centre [x, y] normalised, opacity) at time t."""
    m = el.get("motion")
    centre, alpha = list(el.get("at", [0.5, 0.5])), 1.0
    if m and m["type"] == "move":
        k = progress(m, t)
        centre = [a + (b - a) * k for a, b in zip(m["from"], m["to"])]
    elif m and m["type"] == "fade":
        alpha = m["from"] + (m["to"] - m["from"]) * progress(m, t)
    return centre, alpha


def ink_box(cv2, np, el: dict, centre: list[float]) -> list[int]:
    """Pixel bbox [x, y, w, h] of the text as actually drawn (getTextSize metrics differ between builds)."""
    canvas = np.zeros((H, W), np.uint8)
    tw, th, base = text_box(cv2, el["text"])
    px, py = centre[0] * W, centre[1] * H
    cv2.putText(canvas, el["text"], (round(px - tw / 2), round(py + (th - base) / 2)), cv2.FONT_HERSHEY_DUPLEX,
                FONT_SCALE, 255, FONT_THICK, cv2.LINE_AA)
    ys, xs = np.nonzero(canvas > 127)
    return [int(xs.min()), int(ys.min()), int(xs.max() - xs.min() + 1), int(ys.max() - ys.min() + 1)]


def bbox_norm(cv2, np, el: dict, centre: list[float]) -> list[float]:
    if el["kind"] == "text":
        x, y, w, h = ink_box(cv2, np, el, centre)
        return [round(x / W, 4), round(y / H, 4), round(w / W, 4), round(h / H, 4)]
    w, h = el["size"]
    return [round(centre[0] - w / W / 2, 4), round(centre[1] - h / H / 2, 4), round(w / W, 4), round(h / H, 4)]


def draw_scene(cv2, np, sc: dict, t: float):
    img = np.empty((H, W, 3), np.uint8)
    img[:] = bgr(sc["bg"])
    for el in sc["elements"]:
        (cx, cy), alpha = element_state(el, t)
        px, py = cx * W, cy * H
        if alpha <= 0:
            continue
        layer = img.copy() if alpha < 1 else img
        col = bgr(el.get("color", "#000000"))
        if el["kind"] == "pill":
            w1, w2, a2 = pill_state(t)
            pw, ph = CAPTIONS["pill"]["size"]
            cv2.rectangle(layer, (round(px - pw / 2), round(py - ph / 2)), (round(px + pw / 2), round(py + ph / 2)),
                          (255, 255, 255), -1)
            (tw1, th1), _ = cv2.getTextSize(w1 + " ", cv2.FONT_HERSHEY_SIMPLEX, 0.7, 2)
            (tw2, _), _ = cv2.getTextSize(w2, cv2.FONT_HERSHEY_SIMPLEX, 0.7, 2)
            x0, yb = round(px - (tw1 + tw2) / 2), round(py + th1 / 2)
            cv2.putText(layer, w1, (x0, yb), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (40, 40, 40), 2, cv2.LINE_AA)
            if a2 > 0:
                word = layer.copy()
                cv2.putText(word, w2, (x0 + tw1, yb), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (60, 60, 200), 2, cv2.LINE_AA)
                layer[:] = np.rint(layer * (1 - a2) + word * a2).astype(np.uint8)
        elif el["kind"] == "type":
            m = el["motion"]
            k = 0 if t < m["t0"] else min(len(el["text"]), int((t - m["t0"]) // m["char_ms"]) + 1)
            if k:
                cv2.putText(layer, el["text"][:k], (round(px), round(py)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, col, 1,
                            cv2.LINE_AA)
        elif el["kind"] == "float":
            if t >= el["t0"]:
                ph = 2 * math.pi * (t - el["t0"]) / el["period_ms"]       # an orbit: never stands still
                fx, fy = px + el["amp"][0] * W * math.cos(ph), py + el["amp"][1] * H * math.sin(ph)
                cv2.circle(layer, (round(fx), round(fy)), el["size"][0] // 2, col, -1, cv2.LINE_AA)
        elif el["kind"] == "diagram":
            for (x0, y0), (x1, y1) in el["lines"]:
                cv2.line(layer, (round(x0 * W), round(y0 * H)), (round(x1 * W), round(y1 * H)), col, el["thick"],
                         cv2.LINE_AA)
            for x0, y0 in el["dots"]:
                cv2.circle(layer, (round(x0 * W), round(y0 * H)), el["r"], col, -1, cv2.LINE_AA)
        elif el["kind"] == "line":
            k = progress(el["motion"], t)
            if k > 0:
                (x0, y0), (x1, y1) = el["from"], el["to"]
                cv2.line(layer, (round(x0 * W), round(y0 * H)), (round((x0 + (x1 - x0) * k) * W), round((y0 + (y1 - y0) * k) * H)),
                         col, el["thick"], cv2.LINE_AA)
        elif el["kind"] == "circle":
            cv2.circle(layer, (round(px), round(py)), el["size"][0] // 2, col, -1, cv2.LINE_AA)
        elif el["kind"] == "rect":
            w, h = el["size"]
            cv2.rectangle(layer, (round(px - w / 2), round(py - h / 2)),
                          (round(px + w / 2) - 1, round(py + h / 2) - 1), col, -1)
        else:
            tw, th, base = text_box(cv2, el["text"])
            org = (round(px - tw / 2), round(py + (th - base) / 2))
            cv2.putText(layer, el["text"], org, cv2.FONT_HERSHEY_DUPLEX, FONT_SCALE, col, FONT_THICK, cv2.LINE_AA)
        if alpha < 1:
            img = np.rint(img * (1 - alpha) + layer * alpha).astype(np.uint8)
    return img


def frame_at(cv2, np, i: int):
    t = i * 1000 / FPS
    if FADE["t0_ms"] <= t < FADE["t1_ms"]:
        a = (t - FADE["t0_ms"]) / (FADE["t1_ms"] - FADE["t0_ms"])
        f2, f3 = draw_scene(cv2, np, SCENES[1], t), draw_scene(cv2, np, SCENES[2], t)
        return np.rint(f2 * (1 - a) + f3 * a).astype(np.uint8)
    sc = next(s for s in SCENES if s["t0_ms"] <= t < s["t1_ms"])
    return draw_scene(cv2, np, sc, t)


def truth(cv2, np) -> dict:
    fade_frames = [i for i in range(N_FRAMES) if FADE["t0_ms"] <= i * 1000 / FPS < FADE["t1_ms"]]
    bounds = [
        {"t_ms": 3000, "type": "cut", "frame": math.ceil(3000 * FPS / 1000)},
        {"t_ms": 6000, "type": "fade", "dur_ms": FADE["t1_ms"] - FADE["t0_ms"],
         "frames": [fade_frames[0], fade_frames[-1]]},
        {"t_ms": 9000, "type": "cut", "frame": math.ceil(9000 * FPS / 1000)},
    ]
    scenes = []
    for sc in SCENES:
        els = []
        for el in sc["elements"]:
            m = el.get("motion")
            e = {"id": el["id"], "kind": el["kind"], "color": el["color"]}
            if el["kind"] == "text":
                e["text"] = el["text"]
                e["cap_h_norm"] = round(ink_box(cv2, np, el, el["at"])[3] / H, 4)   # caps only: ink height
            if m:
                e["motion"] = {k: m[k] for k in ("type", "t0", "dur", "ease", "from", "to")}
                start, _ = element_state(el, m["t0"])
                end, _ = element_state(el, m["t0"] + m["dur"])
            else:
                start = end = el["at"]
            e["bbox_start"] = bbox_norm(cv2, np, el, start)
            e["bbox_end"] = bbox_norm(cv2, np, el, end)
            els.append(e)
        scenes.append({"id": sc["id"], "t0_ms": sc["t0_ms"], "t1_ms": sc["t1_ms"], "bg": sc["bg"],
                       "transition_in": sc["in"], "elements": els})
    return {"gen": GEN_VERSION, "w": W, "h": H, "fps": FPS, "dur_ms": DUR_MS, "frames": N_FRAMES,
            "boundaries": bounds, "scenes": scenes}


def params_key() -> str:
    blob = json.dumps([GEN_VERSION, W, H, FPS, DUR_MS, FADE, FONT_SCALE, FONT_THICK, SCENES], sort_keys=True)
    return hashlib.sha1(blob.encode()).hexdigest()


def sha1_file(p: Path) -> str:
    h = hashlib.sha1()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def encode(cv2, np, out: Path) -> None:
    tmp = out.with_suffix(".tmp.mp4")
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}",
           "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "medium", "-crf", "16",
           "-pix_fmt", "yuv420p", "-threads", "1", "-x264-params", "threads=1",
           "-fflags", "+bitexact", "-flags:v", "+bitexact", "-map_metadata", "-1",
           "-movflags", "+faststart", str(tmp)]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        for i in range(N_FRAMES):
            p.stdin.write(frame_at(cv2, np, i).tobytes())
        p.stdin.close()
    except BrokenPipeError:
        pass
    if p.wait() != 0:
        tmp.unlink(missing_ok=True)
        raise RuntimeError("ffmpeg encode failed")
    tmp.replace(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="make_reference", description="synthetic reference video + ground truth")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent / "out"), help="output directory")
    ap.add_argument("--json", action="store_true", help="machine summary on stdout")
    ap.add_argument("--force", action="store_true", help="regenerate even if cached")
    ap.add_argument("--beats", action="store_true", help="write the one-scene beats clip (beats.mp4 + truth)")
    ap.add_argument("--captions", action="store_true", help="write the caption-pill clip (captions.mp4 + truth)")
    try:
        args = ap.parse_args(argv)
    except SystemExit as e:
        return 0 if e.code == 0 else 2

    def done(payload: dict, code: int) -> int:
        if args.json:
            print(json.dumps(payload, separators=(",", ":")))
        else:
            print(payload.get("video") or payload.get("error", {}).get("msg"), file=sys.stderr)
        return code

    try:
        import cv2
        import numpy as np
    except ImportError as e:
        return done({"ok": False, "error": {"code": "missing_dep", "msg": str(e),
                                            "fix": "python3 -m pip install opencv-python-headless numpy"}}, 3)
    if not shutil.which("ffmpeg"):
        return done({"ok": False, "error": {"code": "missing_dep", "msg": "ffmpeg not found",
                                            "fix": "sudo apt install ffmpeg"}}, 3)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if args.beats or args.captions:
        name, table, make = ("beats", BEATS, make_beats) if args.beats else ("captions", CAPTIONS, make_captions)
        video, truth_path = out / f"{name}.mp4", out / f"{name}.truth.json"
        key = hashlib.sha1(json.dumps([GEN_VERSION, FPS, table], sort_keys=True).encode()).hexdigest()
        if not args.force and video.exists() and truth_path.exists():
            t = json.loads(truth_path.read_text())
            if t.get("key") == key and t.get("sha1") == sha1_file(video):
                return done({"ok": True, "cached": True, "video": str(video), "truth": str(truth_path)}, 0)
        t = make(cv2, np, video)
        truth_path.write_text(json.dumps({"key": key, "sha1": sha1_file(video), **t}, separators=(",", ":")))
        return done({"ok": True, "cached": False, "video": str(video), "truth": str(truth_path)}, 0)
    video, truth_path = out / "reference.mp4", out / "reference.truth.json"
    key = params_key()
    if not args.force and video.exists() and truth_path.exists():
        try:
            t = json.loads(truth_path.read_text())
            if t.get("key") == key and t.get("sha1") == sha1_file(video):
                return done({"ok": True, "cached": True, "video": str(video), "truth": str(truth_path),
                             "sha1": t["sha1"]}, 0)
        except ValueError:
            pass
    try:
        encode(cv2, np, video)
    except RuntimeError as e:
        return done({"ok": False, "error": {"code": "encode", "msg": str(e)}}, 1)
    t = {"key": key, "sha1": sha1_file(video), **truth(cv2, np)}
    tmp = truth_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(t, separators=(",", ":")))
    tmp.replace(truth_path)
    return done({"ok": True, "cached": False, "video": str(video), "truth": str(truth_path), "sha1": t["sha1"]}, 0)


if __name__ == "__main__":
    sys.exit(main())

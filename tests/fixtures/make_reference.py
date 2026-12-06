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
stagger (200 ms apart) whose last tile is bigger, an eased-in fade (truth = first frame whose box changes >= 0.5 level, its first 8-bit step), a
slide that starts 3 frames after a one-frame flash (visible for one frame only), and a sparse line diagram that exits while a dot floats. Truth: beat start frames, caption swap frames.

With --events [--noisy] it writes events.mp4 (or events-noisy.mp4) + truth: 11.5 s, 3 scenes, 9:16, caption pill on
top. Clean: 360x640 @ 30 fps; noisy: 540x960 @ 25 fps with seeded luminance grain (sigma 3). S1: a slow pan with a
3-box diagram stagger and a pill pop starting while it moves (new regions), typing with word pauses (one beat), a
wiggle that returns to its start (no beat). Blur-dissolve with a tilted fly-in -> S2: a power3.in kicker fade,
"Post" -> "Posted" (one-frame event), a one-frame flash and a 2 px dot (not beats), a slide. Blur-dissolve of a card
appearing on top -> S3: a bar slide. Truth: beat start frames per scene, non-beats, transitions, caption swaps.

usage: make_reference.py [--out DIR] [--beats | --captions | --events [--noisy]] [--json] [--force]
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
        {"id": "blip", "kind": "flash", "size": [16, 16], "color": "#8d99ae", "at": [0.2, 0.92], "t0": 8040},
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
            if prev is not None and np.abs(box - prev).mean() >= 0.5:        # its first 8-bit step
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


EVENTS = {
    "variants": {"clean": {"w": 360, "h": 640, "fps": 30, "grain": 0.0},
                 "noisy": {"w": 540, "h": 960, "fps": 25, "grain": 3.0}},
    "dur_ms": 11500, "bg": ["#efe9e1", "#dfe7ef"],
    # gradual transitions: blur peaks mid-way (sigma in px at 360 wide); S3 = S2's end picture + a card on top
    "trans": [{"t0": 5800, "t1": 6200, "incoming": "fly_in", "tilt": 8.0, "dy": 0.3, "blur": 6.0},
              {"t0": 9300, "t1": 9700, "incoming": "overlay", "blur": 6.0}],
    "card": {"at": [0.5, 0.42], "size": [0.72, 0.30], "color": "#3d405b", "head": "#e07a5f"},
    "elements": [   # sizes in px at 360 wide (scaled with the width); times in ms
        {"id": "pan", "sc": 1, "kind": "rect", "size": [120, 36], "color": "#2b2d42",
         "motion": {"type": "move", "t0": 400, "dur": 2200, "ease": "linear", "from": [0.2, 0.1], "to": [0.8, 0.1]}},
        *[{"id": f"box{k + 1}", "sc": 1, "kind": "pop", "size": [40, 40], "color": "#3d5a80", "at": [0.15 + 0.15 * k, 0.55],
           "motion": {"type": "pop", "t0": 1500 + 100 * k, "dur": 150, "ease": "power2.out"}} for k in range(3)],
        {"id": "pill2", "sc": 1, "kind": "pop", "size": [90, 30], "color": "#81b29a", "at": [0.72, 0.36],
         "motion": {"type": "pop", "t0": 2100, "dur": 200, "ease": "power2.out"}},
        {"id": "type", "sc": 1, "kind": "type", "text": "post this now", "color": "#3d405b", "at": [0.08, 0.27],
         "motion": {"type": "type", "t0": 3010, "char_ms": 1000 / 15, "pause_ms": 300}},
        {"id": "wiggle", "sc": 1, "kind": "wiggle", "size": [24, 10], "color": "#e07a5f", "at": [0.8, 0.62],
         "motion": {"type": "wiggle", "t0": 4800, "dur": 900, "amp": 0.04}},
        {"id": "kicker", "sc": 2, "kind": "rect", "size": [80, 24], "color": "#e07a5f", "at": [0.25, 0.2],
         "motion": {"type": "fade", "t0": 6600, "dur": 700, "ease": "power3.in", "from": 0.0, "to": 1.0}},
        {"id": "label", "sc": 2, "kind": "swap", "text": ["Post", "Posted"], "color": "#2b2d42", "at": [0.55, 0.45],
         "t0": 7610},
        {"id": "flash", "sc": 2, "kind": "flash", "size": [30, 14], "color": "#e07a5f", "at": [0.15, 0.5], "t0": 8010},
        {"id": "dot", "sc": 2, "kind": "dot", "size": [2, 2], "color": "#2b2d42", "at": [0.5, 0.56], "t0": 8410},
        {"id": "slide", "sc": 2, "kind": "rect", "size": [110, 36], "color": "#81b29a",
         "motion": {"type": "move", "t0": 8700, "dur": 500, "ease": "power2.out", "from": [1.25, 0.64], "to": [0.65, 0.64]}},
        {"id": "bar", "sc": 3, "kind": "rect", "size": [140, 24], "color": "#f2cc8f",
         "motion": {"type": "move", "t0": 10200, "dur": 500, "ease": "power2.out", "from": [-0.3, 0.42], "to": [0.5, 0.42]}},
    ],
    # (scene, what, t_ms): beat starts; the kicker's truth is its first visibly changed frame (box mean >= 0.5 level: its first 8-bit step)
    "beats": [[1, "hold", 0], [1, "pan", 400], [1, "diagram", 1500], [1, "pill", 2100], [1, "type", 3010],
              [2, "transition", 5800], [2, "kicker", 6600], [2, "label", 7610], [2, "slide", 8700],
              [3, "transition", 9300], [3, "bar", 10200]],
    "not_beats": [["wiggle", 4800], ["flash", 8010], ["dot", 8410]],
}


def ev_draw(cv2, np, sc: int, t: float):
    """One events-clip scene at t (no transition, no pill). S3 = S2 at t plus the card and S3's elements."""
    u = W / 360
    img = np.empty((H, W, 3), np.uint8)
    img[:] = bgr(EVENTS["bg"][min(sc, 2) - 1])
    els = [e for e in EVENTS["elements"] if e["sc"] == sc or (sc == 3 and e["sc"] == 2)]
    for el in els:
        if sc == 3 and el["sc"] == 3:
            continue
        _ev_el(cv2, np, img, el, t, u)
    if sc == 3:
        c = EVENTS["card"]
        x0, y0 = round((c["at"][0] - c["size"][0] / 2) * W), round((c["at"][1] - c["size"][1] / 2) * H)
        x1, y1 = round((c["at"][0] + c["size"][0] / 2) * W), round((c["at"][1] + c["size"][1] / 2) * H)
        cv2.rectangle(img, (x0, y0), (x1, y1), bgr(c["color"]), -1)
        cv2.rectangle(img, (x0, y0), (x1, y0 + round(0.04 * H)), bgr(c["head"]), -1)
        for el in els:
            if el["sc"] == 3:
                _ev_el(cv2, np, img, el, t, u)
    return img


def _ev_el(cv2, np, img, el: dict, t: float, u: float) -> None:
    col, k = bgr(el["color"]), el["kind"]
    (cx, cy), alpha = element_state(el, t)
    px, py = cx * W, cy * H
    if k in ("rect", "pop", "wiggle", "flash", "dot"):
        w, h = el["size"][0] * u, el["size"][1] * u
        m = el.get("motion") or {}
        if k == "pop":
            s = progress(m, t) if t >= m["t0"] else 0.0
            w, h = w * s, h * s
        elif k == "wiggle":
            p = min(max((t - m["t0"]) / m["dur"], 0.0), 1.0)
            px += m["amp"] * W * math.sin(math.pi * p)                    # out and back: ends where it started
        elif k in ("flash", "dot") and (t < el["t0"] or (k == "flash" and t >= el["t0"] + 1000 / FPS)):
            return
        if w < 0.5 or h < 0.5 or alpha <= 0:
            return
        layer = img.copy()
        cv2.rectangle(layer, (round(px - w / 2), round(py - h / 2)), (round(px + w / 2) - 1, round(py + h / 2) - 1), col, -1)
        img[:] = layer if alpha >= 1 else np.rint(img * (1 - alpha) + layer * alpha).astype(np.uint8)
    elif k == "type":
        m = el["motion"]
        txt, n = el["text"], 0
        for j in range(len(txt)):                                         # char j at t0 + j * char_ms + pauses
            if t >= m["t0"] + j * m["char_ms"] + txt[:j].count(" ") * m["pause_ms"]:
                n = j + 1
        if n:
            cv2.putText(img, txt[:n], (round(px), round(py)), cv2.FONT_HERSHEY_SIMPLEX, 0.5 * u, col,
                        max(1, round(u)), cv2.LINE_AA)
    elif k == "swap":
        txt = el["text"][1] if t >= el["t0"] else el["text"][0]
        cv2.putText(img, txt, (round(px), round(py)), cv2.FONT_HERSHEY_SIMPLEX, 0.7 * u, col, max(2, round(2 * u)),
                    cv2.LINE_AA)


def _blur(cv2, img, sigma: float):
    return img if sigma < 0.3 else cv2.GaussianBlur(img, (0, 0), sigma)


def ev_frame(cv2, np, i: int):
    t, u = i * 1000 / FPS, W / 360
    sc = 1 if t < EVENTS["trans"][0]["t0"] else 2 if t < EVENTS["trans"][1]["t0"] else 3
    img = ev_draw(cv2, np, sc, t)
    for k, tr in enumerate(EVENTS["trans"]):
        if tr["t0"] <= t < tr["t1"]:
            p = ease("power2.inOut", (t - tr["t0"]) / (tr["t1"] - tr["t0"]))
            sig = tr["blur"] * u * math.sin(math.pi * p)
            a = _blur(cv2, ev_draw(cv2, np, k + 1, t), sig).astype(np.float64)
            b = ev_draw(cv2, np, k + 2, t)
            if tr["incoming"] == "fly_in":                               # the new picture flies up, tilted, as a card
                M = cv2.getRotationMatrix2D((W / 2, H / 2), tr["tilt"] * (1 - p), 1.0)
                M[1, 2] += tr["dy"] * H * (1 - p)
                b = cv2.warpAffine(b, M, (W, H), borderValue=(0, 0, 0))
                mask = cv2.warpAffine(np.ones((H, W), np.float32), M, (W, H))[..., None]
                bb = _blur(cv2, b, sig).astype(np.float64)
                mk = _blur(cv2, mask, sig)[..., None] * p if sig >= 0.3 else mask * p
                img = np.rint(a * (1 - mk) + bb * mk).astype(np.uint8)
            else:                                                         # overlay: B = A + a card, dissolved in
                img = np.rint(a * (1 - p) + _blur(cv2, b, sig).astype(np.float64) * p).astype(np.uint8)
    img = _pill(cv2, np, img, t, u)
    g = EVENTS["_grain"]
    if g:
        rng = np.random.default_rng(1000 + i)
        img = np.clip(img + rng.normal(0, g, (H, W, 1)), 0, 255).astype(np.uint8)
    return img


def _pill(cv2, np, img, t: float, u: float):
    """The CAPTIONS pill (swaps every 600 ms, second word fades in), scaled to the frame."""
    c = CAPTIONS["pill"]
    px, py = c["at"][0] * W, c["at"][1] * H
    w1, w2, a2 = pill_state(t)
    pw, ph = c["size"][0] * u, c["size"][1] * u
    cv2.rectangle(img, (round(px - pw / 2), round(py - ph / 2)), (round(px + pw / 2), round(py + ph / 2)), (255, 255, 255), -1)
    fs, th = 0.7 * u, max(2, round(2 * u))
    (tw1, th1), _ = cv2.getTextSize(w1 + " ", cv2.FONT_HERSHEY_SIMPLEX, fs, th)
    (tw2, _), _ = cv2.getTextSize(w2, cv2.FONT_HERSHEY_SIMPLEX, fs, th)
    x0, yb = round(px - (tw1 + tw2) / 2), round(py + th1 / 2)
    cv2.putText(img, w1, (x0, yb), cv2.FONT_HERSHEY_SIMPLEX, fs, (40, 40, 40), th, cv2.LINE_AA)
    if a2 > 0:
        word = img.copy()
        cv2.putText(word, w2, (x0 + tw1, yb), cv2.FONT_HERSHEY_SIMPLEX, fs, (60, 60, 200), th, cv2.LINE_AA)
        img = np.rint(img * (1 - a2) + word * a2).astype(np.uint8)
    return img


def make_events(cv2, np, out: Path, variant: str) -> dict:
    """Render the EVENTS clip (globals swapped, then restored) and its truth."""
    v = EVENTS["variants"][variant]
    g = globals()
    saved = {k: g[k] for k in ("W", "H", "FPS", "DUR_MS", "N_FRAMES", "frame_at")}
    try:
        g.update(W=v["w"], H=v["h"], FPS=v["fps"], DUR_MS=EVENTS["dur_ms"], N_FRAMES=v["fps"] * EVENTS["dur_ms"] // 1000,
                 frame_at=ev_frame)
        EVENTS["_grain"] = v["grain"]
        encode(cv2, np, out)
        n, fps = N_FRAMES, FPS
        first = lambda t: math.floor(t * fps / 1000) + 1               # first frame after t (t off the frame grid)
        kick = next(e for e in EVENTS["elements"] if e["id"] == "kicker")
        u = W / 360
        kw, kh = kick["size"][0] * u, kick["size"][1] * u
        x, y = round(kick["at"][0] * W - kw / 2), round(kick["at"][1] * H - kh / 2)
        EVENTS["_grain"] = 0.0
        prev, kick_f = None, None
        for i in range(first(kick["motion"]["t0"]) - 1, n):
            box = ev_frame(cv2, np, i)[y:y + round(kh), x:x + round(kw)].astype(np.int16)
            if prev is not None and np.abs(box - prev).mean() >= 0.5:        # its first 8-bit step
                kick_f = i
                break
            prev = box
        trs = [{"type": "dissolve", "incoming": tr["incoming"], "f": [first(tr["t0"]), math.ceil(tr["t1"] * fps / 1000) - 1],
                "mid_ms": (tr["t0"] + tr["t1"]) / 2} for tr in EVENTS["trans"]]
        c = CAPTIONS["pill"]
        swaps = [math.ceil((c["t0"] + k * c["every"]) * fps / 1000) for k in range(n)
                 if c["t0"] + k * c["every"] < EVENTS["dur_ms"]]
    finally:
        g.update(saved)
        EVENTS.pop("_grain", None)
    beats = []
    for sc, what, t in EVENTS["beats"]:
        f = 0 if t == 0 else trs[sc - 2]["f"][0] if what == "transition" else kick_f if what == "kicker" else first(t)
        beats.append({"scene": sc, "what": what, "t0_ms": t, "start_f": f})
    return {"gen": GEN_VERSION, "variant": variant, "w": v["w"], "h": v["h"], "fps": fps, "frames": n, "scenes": 3,
            "beats": beats, "not_beats": [{"what": w, "f": first(t)} for w, t in EVENTS["not_beats"]],
            "transitions": trs, "swaps": swaps,
            "band": [c["at"][1] - c["size"][1] / 2 / 640, c["at"][1] + c["size"][1] / 2 / 640]}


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
    if name == "power3.in":
        return p ** 4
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
        elif el["kind"] == "flash":                                    # visible for exactly one frame
            if el["t0"] <= t < el["t0"] + 1000 / FPS:
                w, h = el["size"]
                cv2.rectangle(layer, (round(px - w / 2), round(py - h / 2)), (round(px + w / 2), round(py + h / 2)),
                              col, -1)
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
    ap.add_argument("--events", action="store_true", help="write the 3-scene events clip (events.mp4 + truth)")
    ap.add_argument("--noisy", action="store_true", help="with --events: 540x960 @ 25 fps with grain")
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
    if args.events:
        variant = "noisy" if args.noisy else "clean"
        name, table = ("events-noisy" if args.noisy else "events"), [EVENTS, CAPTIONS["pill"], variant]
        make = lambda cv2_, np_, path: make_events(cv2_, np_, path, variant)
    if args.beats or args.captions or args.events:
        if not args.events:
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

"""Per-scene elements: background, foreground components, tracking, entry/exit motion and easing.

Per scene, frames are sampled at 12 fps over the scene's clean range (transition frames excluded), 480 px.
- background = modal colour of a 2 % border ring (quantised to 32 levels/channel)
- foreground = max-channel |frame - bg| > 40, closed horizontally (joins glyphs into words), opened
- connected components -> bboxes; nearest-neighbour tracking with a constant-velocity prediction.
  A component that contains the predictions of 2+ tracks is a merge (occlusion): those tracks skip it.
- edge-clipped boxes are corrected with the element's rest size (position of the unclipped edge).
- entry/exit = first/last significant motion (move/slide) or opacity change (fade), fitted with easing.fit.
"""
from __future__ import annotations

import numpy as np

from engine.analyzer import easing
from engine.analyzer.sampling import decode_samples, frame_ms

EL_W, TRACK_FPS = 480, 12
DIFF_THR, MIN_AREA = 40, 0.0006
EPS, SETTLE = 0.01, 0.006      # normalised: "has moved" / "stays within this of its final spot"
GATE, MAX_MISS = 0.25, 12


def scene_indices(c0: int, c1: int, fps: float, rate: float = TRACK_FPS) -> list[int]:
    step = fps / min(fps, rate)
    out, k = [], 0
    while (i := c0 + int(np.floor(k * step + 0.5))) <= c1:
        out.append(i)
        k += 1
    return out


def border_bg(frames: np.ndarray) -> dict:
    n, h, w, _ = frames.shape
    r = max(1, int(round(0.02 * min(h, w))))
    sel = frames[:: max(1, n // 24)]
    ring = np.concatenate([sel[:, :r].reshape(-1, 3), sel[:, -r:].reshape(-1, 3),
                           sel[:, :, :r].reshape(-1, 3), sel[:, :, -r:].reshape(-1, 3)])
    q = (ring // 8).astype(np.int32)
    code = q[:, 0] * 1024 + q[:, 1] * 32 + q[:, 2]
    vals, counts = np.unique(code, return_counts=True)
    order = np.argsort(-counts, kind="stable")
    cols = [ring[code == vals[j]].mean(0) for j in order[:2]]
    share = float(counts[order[0]] / len(code))
    return {"bgr": np.rint(cols[0]).astype(np.int16), "share": round(share, 3),
            "type": "solid" if share >= 0.5 else "gradient", "colors": [_hex(c) for c in cols[:1 if share >= 0.5 else 2]]}


def _hex(bgr) -> str:
    b, g, r = (int(round(float(x))) for x in bgr)
    return f"#{r:02x}{g:02x}{b:02x}"


def fg_diff(frame: np.ndarray, bg: np.ndarray) -> np.ndarray:
    return np.abs(frame.astype(np.int16) - bg).max(2)


def components(frame: np.ndarray, bg: np.ndarray) -> list[dict]:
    import cv2
    h, w = frame.shape[:2]
    raw = (fg_diff(frame, bg) > DIFF_THR).astype(np.uint8)
    kx, ky = max(3, int(round(0.025 * w))), max(1, int(round(0.008 * h)))
    m = cv2.morphologyEx(raw, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (kx, ky)))
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    n, lab, stats, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
    out = []
    for i in range(1, n):
        x, y, bw, bh, area = (int(v) for v in stats[i])
        if area < MIN_AREA * w * h:
            continue
        sel = (lab == i) & (raw > 0)
        col = frame[sel].mean(0) if sel.any() else frame[lab == i].mean(0)
        out.append({"x": x / w, "y": y / h, "w": bw / w, "h": bh / h, "cx": (x + bw / 2) / w, "cy": (y + bh / 2) / h,
                    "area": area / (w * h), "col": col,
                    "clip": (x <= 0, y <= 0, x + bw >= w, y + bh >= h)})
    return out


def track(comps_per_frame: list[list[dict]], times: list[int]) -> list[list[dict]]:
    active, done = [], []
    for k, (t, comps) in enumerate(zip(times, comps_per_frame)):
        preds = [_predict(tr, t) for tr in active]
        taken, skip, absorbed = set(), set(), set()
        for ci, c in enumerate(comps):
            inside = [j for j, p in enumerate(preds)
                      if c["x"] <= p[0] <= c["x"] + c["w"] and c["y"] <= p[1] <= c["y"] + c["h"]]
            # a real merge is bigger than any single object it contains (a stale prediction is not enough)
            if len(inside) < 2 or c["area"] < 1.15 * max(active[j][-1]["area"] for j in inside):
                continue
            cols = [active[j][-1]["col"] for j in inside]
            same_col = max(float(np.abs(a - b).max()) for a in cols for b in cols) <= 60
            if same_col and all(_speed(active[j]) < 0.05 for j in inside):
                # static same-colour fragments joining (e.g. glyphs fading in): keep the biggest, drop the rest
                main = max(inside, key=lambda j: active[j][-1]["area"])
                for o in active[main]:
                    o["frag"] = True
                absorbed.update(j for j in inside if j != main)
                skip.update(j for j in inside if j != main)
            else:                       # independent objects overlapping: occlusion, nobody gets it
                taken.add(ci)
                skip.update(inside)
        pairs = []
        for j, tr in enumerate(active):
            if j in skip:
                continue
            last = tr[-1]
            for ci, c in enumerate(comps):
                if ci in taken:
                    continue
                d = float(np.hypot(c["cx"] - preds[j][0], c["cy"] - preds[j][1]))
                dcol = float(np.abs(c["col"] - last["col"]).max())
                ratio = c["area"] / max(last["area"], 1e-9)
                clipped = any(c["clip"]) or any(last["clip"])
                gate = GATE + 0.6 * (t - last["t"]) / 1000
                if d > gate or dcol > 60 or (not clipped and not 1 / 3 <= ratio <= 3):
                    continue
                pairs.append((d + dcol / 255 * 0.2 + abs(np.log(ratio)) * 0.05, j, ci))
        used_t, used_c = set(), set()
        for _, j, ci in sorted(pairs, key=lambda p: (p[0], p[1], p[2])):
            if j in used_t or ci in used_c:
                continue
            used_t.add(j)
            used_c.add(ci)
            active[j].append({**comps[ci], "t": t, "k": k})
        keep = []
        for j, tr in enumerate(active):
            if j in absorbed:
                continue
            if j not in used_t and k - tr[-1]["k"] > MAX_MISS:
                done.append(tr)
            else:
                keep.append(tr)
        active = keep
        for ci, c in enumerate(comps):
            if ci not in used_c and ci not in taken:
                active.append([{**c, "t": t, "k": k}])
    tracks = [tr for tr in done + active if len(tr) >= 3]
    return [tr for tr in tracks if not _is_blob(tr, tracks)]


def _is_blob(tr: list[dict], tracks: list[list[dict]]) -> bool:
    """A short track whose box always contains a longer-lived track's centre is an overlap blob, not an element."""
    if len(tr) >= 8:
        return False
    for other in tracks:
        if other is tr or len(other) <= len(tr) or other[0]["t"] > tr[0]["t"] or other[-1]["t"] < tr[-1]["t"]:
            continue
        def near(t):
            return min(other, key=lambda o: abs(o["t"] - t))
        if all(o["x"] <= near(o["t"])["cx"] <= o["x"] + o["w"] and o["y"] <= near(o["t"])["cy"] <= o["y"] + o["h"]
               for o in tr):
            return True
    return False


def _speed(tr: list[dict]) -> float:
    """Recent speed in normalised units per second."""
    if len(tr) < 2 or tr[-1]["t"] == tr[-2]["t"]:
        return 0.0
    a, b = tr[-1], tr[-2]
    return float(np.hypot(a["cx"] - b["cx"], a["cy"] - b["cy"]) / (a["t"] - b["t"]) * 1000)


def _predict(tr: list[dict], t: int) -> tuple[float, float]:
    a = tr[-1]
    if len(tr) < 2 or a["t"] == tr[-2]["t"]:
        return a["cx"], a["cy"]
    b = tr[-2]
    f = (t - a["t"]) / (a["t"] - b["t"])
    return a["cx"] + (a["cx"] - b["cx"]) * f, a["cy"] + (a["cy"] - b["cy"]) * f


def corrected_positions(tr: list[dict]) -> tuple[np.ndarray, tuple[float, float], np.ndarray]:
    """Centre positions with edge-clipped boxes corrected by the rest size; returns (P, (w, h), clipped)."""
    clean = [o for o in tr if not any(o["clip"])]
    ref = clean[len(clean) // 2:] if clean else tr[len(tr) // 2:]
    rw, rh = float(np.median([o["w"] for o in ref])), float(np.median([o["h"] for o in ref]))
    pts, clipped = [], []
    for o in tr:
        cx, cy = o["cx"], o["cy"]
        left, top, right, bottom = o["clip"]
        if left and not right:
            cx = o["x"] + o["w"] - rw / 2
        elif right and not left:
            cx = o["x"] + rw / 2
        if top and not bottom:
            cy = o["y"] + o["h"] - rh / 2
        elif bottom and not top:
            cy = o["y"] + rh / 2
        pts.append((cx, cy))
        clipped.append(any(o["clip"]))
    return np.array(pts), (rw, rh), np.array(clipped)


def _grid(lo: float, hi: float, step: float) -> np.ndarray:
    return np.arange(lo, max(lo, hi) + step / 2, step)


def _settle(P: np.ndarray, start: int, hold: int = 4) -> int:
    """First index >= start after which the next `hold` samples stay within SETTLE of each other."""
    n = len(P)
    for i in range(start, n):
        seg = P[i:min(n, i + hold + 1)]
        if len(seg) >= 2 and np.max(np.hypot(*(seg - seg[-1]).T)) < SETTLE:
            return i
    return n - 1


def _offscreen(rest, vec, size) -> np.ndarray:
    """Position just outside the frame on the motion's dominant axis (the element's far edge on the border)."""
    p, (rw, rh) = np.array(rest, float), size
    if abs(vec[1]) > abs(vec[0]):
        p[1] = -rh / 2 if vec[1] > 0 else 1 + rh / 2
    else:
        p[0] = -rw / 2 if vec[0] > 0 else 1 + rw / 2
    return p


def _motion(t, P, clipped, fixed_end: bool, step_ms: float, rest_size) -> dict | None:
    """Fit the first (fixed_end=True, entry) or last (exit) motion of P(t)."""
    n = len(t)
    if not fixed_end:  # exit: solve the mirrored problem in reversed time order
        t, P, clipped = t[::-1], P[::-1], clipped[::-1]
    i_s = next((i for i in range(n) if np.hypot(*(P[i] - P[0])) > EPS), None)
    if i_s is None:
        return None
    j = _settle(P, i_s)
    stop = min(n, j + 6)
    rest = np.median(P[j:stop], axis=0)
    tt, pp = t[:stop], P[:stop]
    if not fixed_end:
        tt, pp = tt[::-1], pp[::-1]
    # off-frame start/end: unobservable, assume the element sits just outside the frame (inferred)
    off = bool(clipped[0]) and i_s <= 1
    D = None
    if off:
        far = _offscreen(rest, rest - P[0] if fixed_end else P[0] - rest, rest_size)
        D = far - rest
    edge = t[0]
    moving_at_edge = i_s <= 1
    if fixed_end:
        lo = edge - 1500 if moving_at_edge else edge
        t0g = _grid(lo, t[i_s], step_ms)
        dg = _grid(2 * step_ms, t[j] - lo + 300, step_ms)
    else:   # t is reversed: t[j] = start of the exit motion, edge = last sample
        hi = edge + 1500 if moving_at_edge else edge
        t0g = _grid(t[j] - 300, t[i_s], step_ms)
        dg = _grid(2 * step_ms, hi - t[j] + 300, step_ms)
    fit = easing.fit(tt, pp, rest, fixed_end, t0g, dg, D=D)
    if fit is None:
        return None
    D = np.array(fit["D"])
    far = rest + D                       # entry: start position; exit: end position
    rw, rh = rest_size
    out = far[0] - rw / 2 < -1e-3 or far[0] + rw / 2 > 1 + 1e-3 or far[1] - rh / 2 < -1e-3 or far[1] + rh / 2 > 1 + 1e-3
    vec = -D if fixed_end else D
    fit.update(type="slide" if (off or out) else "move", dir=_dir(vec), offscreen=off,
               start=(far if fixed_end else rest).tolist(), end=(rest if fixed_end else far).tolist())
    return fit


def _dir(v) -> str:
    dx, dy = float(v[0]), float(v[1])
    if abs(dx) >= abs(dy):
        return "right" if dx > 0 else "left"
    return "down" if dy > 0 else "up"


def opacity_series(frames: np.ndarray, bg: np.ndarray, bbox) -> np.ndarray:
    _, h, w, _ = frames.shape
    x0, y0 = max(0, int(bbox[0] * w)), max(0, int(bbox[1] * h))
    x1, y1 = min(w, int(np.ceil((bbox[0] + bbox[2]) * w))), min(h, int(np.ceil((bbox[1] + bbox[3]) * h)))
    reg = frames[:, y0:y1, x0:x1].astype(np.int16)
    return np.abs(reg - bg).max(3).mean(axis=(1, 2))


def _fade(t, o, fixed_end: bool, step_ms: float) -> dict | None:
    """Opacity entry (fixed_end: rises to 1) or exit (falls from 1)."""
    if not fixed_end:
        t, o = t[::-1], o[::-1]
    i_s = next((i for i in range(len(o)) if o[i] > 0.1), None)
    j = next((i for i in range(len(o)) if o[i] > 0.95), None)
    if i_s is None or j is None or j < i_s:
        return None
    w = slice(max(0, i_s - 3), min(len(o), j + 4))
    tt, oo = t[w], o[w]
    if not fixed_end:
        tt, oo = tt[::-1], oo[::-1]
    if j - i_s <= 0:
        return {"type": "cut", "t0": float(t[i_s] if fixed_end else t[i_s]), "dur": 0.0, "ease": "none",
                "err": 0.0, "dir": "none"}
    a, b = sorted((t[max(0, i_s - 1)], t[j]))
    if fixed_end:
        t0g, dg = _grid(a - step_ms, t[i_s] + step_ms, step_ms / 2), _grid(step_ms, b - a + 3 * step_ms, step_ms / 2)
    else:
        t0g, dg = _grid(a - 2 * step_ms, a + 2 * step_ms, step_ms / 2), _grid(step_ms, b - a + 3 * step_ms, step_ms / 2)
    fit = easing.fit(tt, oo, [1.0], fixed_end, t0g, dg)
    if fit:
        fit.update(type="fade", dir="none")
    return fit


def analyze_scene(video, meta: dict, scene: dict) -> dict:
    fps = meta["fps"]
    c0, c1 = scene["clean"]
    idx = scene_indices(c0, c1, fps)
    frames = decode_samples(video, idx, meta["w"], meta["h"], EL_W, fps=fps)
    idx = idx[:len(frames)]
    times = [frame_ms(i, fps) for i in idx]
    t = np.array(times, float)
    bg = border_bg(frames)
    comps = [components(f, bg["bgr"]) for f in frames]
    tracks = track(comps, times)
    step = 1000 / fps
    sample_ms = 1000 / min(fps, TRACK_FPS)
    els = []
    for tr in tracks:
        t_first = tr[0]["t"]
        tr = [o for o in tr if not o.get("frag")] or tr      # fragment obs: timing only, not position
        tt = np.array([o["t"] for o in tr], float)
        P, size, clipped = corrected_positions(tr)
        stat = [o for o in tr if not any(o["clip"])][-max(1, len(tr) // 3):] or tr[-1:]
        bbox = [float(np.median([o[k] for o in stat])) for k in ("x", "y", "w", "h")]
        moving = float(np.hypot(*np.ptp(P, axis=0))) > 2 * EPS
        first_in = t_first <= t[0] + 1.5 * sample_ms
        last_in = tt[-1] >= t[-1] - 1.5 * sample_ms
        entry = exit_ = None
        if moving:
            entry = _motion(tt, P, clipped, True, step, size)
            ex = _motion(tt, P, clipped, False, step, size)
            # a distinct exit needs a still phase between entry end and exit start
            if ex and entry and ex["t0"] > entry["t0"] + entry["dur"] + sample_ms:
                exit_ = ex
            elif ex and not entry:
                exit_ = ex
        else:
            o = opacity_series(frames, bg["bgr"], bbox)
            ref = np.median(o[np.searchsorted(t, tt[len(tt) // 2]):np.searchsorted(t, tt[-1]) + 1])
            o = o / max(ref, 1e-6)
            if not first_in or o[0] < 0.5:
                entry = _fade(t, o, True, sample_ms)
            if not last_in or o[-1] < 0.5:
                exit_ = _fade(t, o, False, sample_ms)
        col = np.mean([o["col"] for o in stat], axis=0)
        el = {"bbox": [round(v, 4) for v in bbox], "color": _hex(col), "moving": moving,
              "first_ms": int(t_first), "last_ms": int(tt[-1]), "n": len(tr),
              "clipped": bool(clipped.any()),
              "entry": _finish(entry, scene["t0_ms"] if first_in else int(t_first - sample_ms / 2), "in"),
              "exit": _finish(exit_, scene["t1_ms"] if last_in else int(tt[-1] + sample_ms / 2), "out")}
        if moving:
            pts = [[int(a), round(float(x), 4), round(float(y), 4), 0.6 if c else 0.9]
                   for a, (x, y), c in zip(tt, P, clipped)]
            el["path"] = pts[:: max(1, int(np.ceil(len(pts) / 240)))]
        els.append(el)
    els.sort(key=lambda e: (e["first_ms"], round(e["bbox"][1], 2), e["bbox"][0]))
    for n, e in enumerate(els, 1):
        e["id"] = f"{scene['id']}.e{n}"
    return {"id": scene["id"], "bg": {k: bg[k] for k in ("type", "colors", "share")}, "fps": min(fps, TRACK_FPS),
            "n_frames": len(frames), "elements": els}


def _finish(fit: dict | None, t_default: int, kind: str) -> dict:
    """Normalise a fit to the spec's entry/exit fields (absolute ms)."""
    if fit is None:
        return {"type": "none", "t0": t_default, "dur": 0, "ease": "none", "dir": "none", "src": "measured",
                "conf": 0.8, "note": f"present at scene {'start' if kind == 'in' else 'end'}"}
    if fit.get("type") == "cut":
        return {"type": "cut", "t0": int(round(fit["t0"])), "dur": 0, "ease": "none", "dir": "none",
                "src": "measured", "conf": 0.7}
    src, conf = easing.quality(fit["err"])
    out = {"type": fit["type"], "t0": int(round(fit["t0"])), "dur": int(round(fit["dur"])), "ease": fit["ease"],
           "family": fit["family"], "bezier": fit["bezier"], "err": round(fit["err"], 4), "dir": fit["dir"],
           "src": src, "conf": conf}
    if fit.get("offscreen"):   # off-frame endpoint assumed just outside the frame -> timing is inferred
        out.update(t_src="inferred", t_conf=round(min(conf, 0.6), 2),
                   note="off-frame endpoint assumed just outside the frame")
    return out

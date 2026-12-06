"""Scene detection and transition typing (OpenCV/NumPy only).

Coarse: on the cached 8 fps samples (downscaled to 160 px) score each consecutive pair with
  colour mean-abs-diff (0-1) + 0.5 * colour-histogram total-variation distance (4x4x4 bins).
Colour, not gray, because near-isoluminant colour fades are invisible in gray (fixture S2->S3: gray 143->121).
Adaptive threshold = max(median + k * 1.4826 * MAD, floor). Runs of hot pairs are candidates.
Refine: decode native fps inside [run - 0.5 s, run + 0.5 s]; the abs-diff extent around the peak gives
first/last changed frame. <= 2 frames = cut, else gradual (typed by `classify`: blend fit -> fade,
Farneback radial/coherent flow -> zoom/slide, phase correlation for large global shifts -> slide,
binary A/B pixels with a moving front -> wipe, else other). A gradual transition whose middle frames are much
blurrier than a plain blend of its ends (median over tiles of mid / expected blend edge energy < BLUR_X) and is not a zoom is a
`dissolve` (blur-dissolve), checked before the fade fit; it must keep >= COARSE_MIN of a blend's coarse structure
(a dip through a flat colour is not a blur). Separately, every gradual transition gets `incoming`, how the new picture arrives:
fly_in (coherent flow or a consistent global shift; dir + tilt_deg from the flow's rotation), overlay (A -> B changes
< IN_AREA of the frame: content appears on top of the old picture) or replace. Rotation >= IN_TILT deg of the moving
pixels also counts as a fly-in (a tilted window under blur has little coherent translation).
"""
from __future__ import annotations

import numpy as np

from engine.analyzer import easing
from engine.analyzer.sampling import decode_samples, frame_ms

SMALL_W = 160
K_MAD, FLOOR = 6.0, 0.05
MIN_SCENE_MS = 400
REFINE_MS = 500
BLUR_X, TAIL, COARSE_MIN = 0.35, 0.05, 0.3
IN_MOVING, IN_COH, IN_SHIFT, IN_AREA, IN_TILT = 0.1, 0.5, 2.0, 0.7, 3.0


def small(frames: np.ndarray, width: int = SMALL_W) -> np.ndarray:
    import cv2
    _, h, w, _ = frames.shape
    if w == width:
        return frames
    nh = max(2, int(round(h * width / w)))
    return np.stack([cv2.resize(f, (width, nh), interpolation=cv2.INTER_AREA) for f in frames])


def absdiff(frames: np.ndarray) -> np.ndarray:
    a = frames.astype(np.int16)
    return np.abs(a[1:] - a[:-1]).mean(axis=(1, 2, 3)) / 255.0


def hist_dist(frames: np.ndarray) -> np.ndarray:
    q = (frames // 64).astype(np.int32)
    codes = q[..., 0] * 16 + q[..., 1] * 4 + q[..., 2]
    n = codes[0].size
    h = np.stack([np.bincount(c.ravel(), minlength=64) / n for c in codes])
    return 0.5 * np.abs(h[1:] - h[:-1]).sum(1)


def scores(frames: np.ndarray) -> np.ndarray:
    return absdiff(frames) + 0.5 * hist_dist(frames)


def threshold(s: np.ndarray, k: float = K_MAD, floor: float = FLOOR) -> float:
    if len(s) == 0:
        return floor
    med = float(np.median(s))
    mad = float(np.median(np.abs(s - med))) * 1.4826
    return max(med + k * mad, floor)


def candidates(s: np.ndarray, thr: float) -> list[tuple[int, int]]:
    """Runs [a, b] of pair indices with s > thr (pair k = sample k -> k+1)."""
    runs, k = [], 0
    while k < len(s):
        if s[k] > thr:
            a = k
            while k + 1 < len(s) and s[k + 1] > thr:
                k += 1
            runs.append((a, k))
        k += 1
    return runs


def extent(d: np.ndarray) -> tuple[int, int, int]:
    """Given native abs-diffs d[j] (frame j -> j+1), return (peak, first, last) pair indices of the change: the run
    over 0.3 x peak, then a gradual one (>= 3 pairs) extended while the change stays over max(TAIL x peak, the
    window's noise median x 3), by at most half the core run: eased blur-dissolves start and end with small steps."""
    peak = int(np.argmax(d))
    lvl = max(0.3 * d[peak], 0.004)
    a = b = peak
    while a - 1 >= 0 and (d[a - 1] > lvl or (a - 2 >= 0 and d[a - 2] > lvl and d[a - 1] > lvl / 3)):
        a -= 1
    while b + 1 < len(d) and (d[b + 1] > lvl or (b + 2 < len(d) and d[b + 2] > lvl and d[b + 1] > lvl / 3)):
        b += 1
    if b - a >= 2:                        # at most half the core run on each side
        low, cap = max(TAIL * d[peak], 3 * float(np.median(d)), 0.001), (b - a + 1) // 2
        a0, b0 = a, b
        while a - 1 >= max(0, a0 - cap) and d[a - 1] > low and d[a - 1] < d[a]:
            a -= 1
        while b + 1 < min(len(d), b0 + cap + 1) and d[b + 1] > low and d[b + 1] < d[b]:
            b += 1
    return peak, a, b


# transition typing -----------------------------------------------------------------------------------------
def _flow_stats(seq_gray: list[np.ndarray]) -> dict:
    import cv2
    h, w = seq_gray[0].shape
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    rx, ry = xx - (w - 1) / 2, yy - (h - 1) / 2
    rn = np.sqrt(rx ** 2 + ry ** 2) + 1e-6
    vx, vy, mags, rad, moving, total, rot = [], [], [], [], 0, 0, 0.0
    for a, b in zip(seq_gray[:-1], seq_gray[1:]):
        f = cv2.calcOpticalFlowFarneback(a, b, None, 0.5, 3, 15, 3, 5, 1.2, 0)
        m = np.hypot(f[..., 0], f[..., 1])
        sel = m > 0.3
        total += m.size
        moving += int(sel.sum())
        if sel.any():
            vx.append(f[..., 0][sel])
            vy.append(f[..., 1][sel])
            mags.append(m[sel])
            rad.append(((f[..., 0] * rx + f[..., 1] * ry) / rn)[sel])
            rot += float((((rx * f[..., 1] - ry * f[..., 0]) / rn ** 2)[sel]).mean())   # rad per frame pair
    if not mags:
        return {"moving": 0.0, "coh": 0.0, "radial": 0.0, "vx": 0.0, "vy": 0.0, "rot_deg": 0.0}
    vx, vy, mags, rad = map(np.concatenate, (vx, vy, mags, rad))
    mm = float(mags.mean())
    return {"moving": moving / total, "coh": float(np.hypot(vx.mean(), vy.mean()) / mm),
            "radial": float(rad.mean() / mm), "vx": float(vx.mean()), "vy": float(vy.mean()),
            "rot_deg": float(np.degrees(rot))}


def _phase_shifts(seq_gray: list[np.ndarray]) -> dict:
    """Global translation between consecutive frames (phase correlation): robust for large slide shifts
    where Farneback on small frames runs out of pyramid levels."""
    import cv2
    h, w = seq_gray[0].shape
    win = cv2.createHanningWindow((w, h), cv2.CV_32F)
    sh = [cv2.phaseCorrelate(a.astype(np.float32), b.astype(np.float32), win) for a, b in zip(seq_gray[:-1], seq_gray[1:])]
    dx = np.array([s[0][0] for s in sh])
    dy = np.array([s[0][1] for s in sh])
    resp = float(np.median([s[1] for s in sh]))
    ax, v = (dx, "x") if abs(np.median(dx)) >= abs(np.median(dy)) else (dy, "y")
    med = float(np.median(ax))
    consistent = float(np.mean(np.sign(ax) == np.sign(med))) if med else 0.0
    return {"dx": float(np.median(dx)), "dy": float(np.median(dy)), "resp": resp, "consistent": consistent,
            "shift": abs(med)}


def _dir(dx: float, dy: float) -> str:
    if abs(dx) >= abs(dy):
        return "right" if dx > 0 else "left"
    return "down" if dy > 0 else "up"


def tile_energy(img: np.ndarray, tiles: int = 4) -> np.ndarray:
    """Mean squared Laplacian (gray) per tile of a tiles x tiles grid: edge energy."""
    import cv2
    lap = cv2.Laplacian(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), cv2.CV_64F) ** 2
    ry = np.linspace(0, lap.shape[0], tiles + 1).astype(int)
    cx = np.linspace(0, lap.shape[1], tiles + 1).astype(int)
    return np.array([[lap[ry[i]:ry[i + 1], cx[j]:cx[j + 1]].mean() for j in range(tiles)] for i in range(tiles)])


def blur_ratio(a: np.ndarray, mids: list[np.ndarray], b: np.ndarray, beta: list[float]) -> float:
    """Median over tiles with edges of: least (edge energy of a mid / the energy a plain blend would have,
    (1 - beta)^2 E_A + beta^2 E_B with the mid's fitted blend weight beta). A crossfade gives >= ~1, a blur-dissolve
    much less; a small sharp overlay (a caption drawn on top) only moves its own tiles, not the median."""
    ea, eb = tile_energy(a), tile_energy(b)
    ok = (ea + eb) > max(1e-6, 0.02 * float((ea + eb).max()))
    if not ok.any():
        return 1.0
    r = []
    for m, bt in zip(mids, beta):
        bt = min(max(bt, 0.0), 1.0)
        exp = (1 - bt) ** 2 * ea + bt ** 2 * eb
        r.append(tile_energy(m)[ok] / np.maximum(exp[ok], 1e-6))
    return float(np.median(np.min(r, axis=0)))


def coarse_ratio(a: np.ndarray, mids: list[np.ndarray], b: np.ndarray, beta: list[float]) -> float:
    """Least (coarse 16 x 16 gray variance of a mid / that of a plain blend): a blur keeps the picture's coarse
    structure (~1), a dip through a flat colour loses it (~0)."""
    import cv2
    cv = lambda f: float(cv2.resize(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), (16, 16), interpolation=cv2.INTER_AREA)
                         .astype(np.float64).var())
    ca, cb = cv(a), cv(b)
    out = []
    for m, bt in zip(mids, beta):
        bt = min(max(bt, 0.0), 1.0)
        out.append(cv(m) / max((1 - bt) ** 2 * ca + bt ** 2 * cb, 1e-6))
    return float(min(out))


def incoming(fl: dict, pc: dict, changed: float) -> dict:
    """How the new picture arrives (measured): fly_in (+dir, tilt_deg), overlay or replace."""
    if fl["moving"] > IN_MOVING and (fl["coh"] > IN_COH or abs(fl["rot_deg"]) >= IN_TILT):
        return {"type": "fly_in", "dir": _dir(fl["vx"], fl["vy"]), "tilt_deg": round(fl["rot_deg"], 1)}
    if pc["shift"] >= IN_SHIFT and pc["consistent"] >= 0.8:
        return {"type": "fly_in", "dir": _dir(pc["dx"], pc["dy"]), "tilt_deg": round(fl["rot_deg"], 1)}
    return {"type": "overlay" if changed < IN_AREA else "replace", "dir": "none", "tilt_deg": 0.0}


def classify(a: np.ndarray, mids: list[np.ndarray], b: np.ndarray, t_ms: list[float] | None = None) -> dict:
    """Type a gradual transition from A (last old frame), intermediate frames, B (first new frame); BGR uint8."""
    import cv2
    if not mids:
        return {"type": "cut", "dir": "none", "conf": 0.95}
    A, B = a.astype(np.float64).ravel(), b.astype(np.float64).ravel()
    span = np.linalg.norm(B - A) + 1e-9
    X = np.stack([A, B], 1)
    resid, beta = [], []
    for m in mids:
        coef, *_ = np.linalg.lstsq(X, m.astype(np.float64).ravel(), rcond=None)
        resid.append(np.linalg.norm(m.astype(np.float64).ravel() - X @ coef) / span)
        beta.append(coef[1])
    r_fade = float(np.median(resid))
    # flow on the gray sequence A, mids..., B
    gray = [cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) for f in (a, *mids, b)]
    fl = _flow_stats(gray)
    pc = _phase_shifts(gray)
    # binary A/B test for wipes
    ai, bi = a.astype(np.int32), b.astype(np.int32)
    dab = np.abs(bi - ai).sum(2)
    changed = dab > 30
    binfrac, fracb, cx, cy = [], [], [], []
    if changed.sum() > 0.02 * changed.size:
        ys, xs = np.nonzero(changed)
        for m in mids:
            mi = m.astype(np.int32)
            da, db = np.abs(mi - ai).sum(2)[changed], np.abs(mi - bi).sum(2)[changed]
            binfrac.append(float((np.minimum(da, db) < 0.25 * dab[changed]).mean()))
            isb = db < da
            fracb.append(float(isb.mean()))
            if isb.any():
                cx.append(float(xs[isb].mean()))
                cy.append(float(ys[isb].mean()))
    out = {"r_fade": round(r_fade, 3), "flow": {k: round(v, 3) for k, v in fl.items()},
           "phase": {k: round(v, 3) for k, v in pc.items()}}
    blur = blur_ratio(a, mids, b, beta)
    out["blur"] = round(blur, 3)
    out["coarse"] = round(coarse_ratio(a, mids, b, beta), 3)
    out["incoming"] = incoming(fl, pc, float(changed.mean()))
    if blur < BLUR_X and out["coarse"] >= COARSE_MIN and not (fl["moving"] > 0.1 and abs(fl["radial"]) > 0.5):
        out.update(type="dissolve", dir="none", conf=round(min(0.9, 1 - blur), 2))
        return out
    if r_fade < 0.15:
        out.update(type="fade", dir="none", conf=round(min(0.95, 1 - r_fade * 3), 2))
        if t_ms is not None and len(mids) >= 3:
            out["progress"] = [float(x) for x in beta]
        return out
    if fl["moving"] > 0.1 and fl["radial"] > 0.5:
        out.update(type="zoom", dir="in", conf=round(min(0.9, fl["radial"]), 2))
    elif fl["moving"] > 0.1 and fl["radial"] < -0.5:
        out.update(type="zoom", dir="out", conf=round(min(0.9, -fl["radial"]), 2))
    elif fl["moving"] > 0.1 and fl["coh"] > 0.6:
        out.update(type="slide", dir=_dir(fl["vx"], fl["vy"]), conf=round(min(0.9, fl["coh"]), 2))
    elif pc["shift"] >= 2 and pc["consistent"] >= 0.8 and pc["resp"] >= 0.2:
        out.update(type="slide", dir=_dir(pc["dx"], pc["dy"]), conf=round(min(0.85, 0.5 + pc["resp"] / 2), 2))
    elif binfrac and np.median(binfrac) > 0.8 and len(cx) >= 2 and fracb[-1] > fracb[0]:
        dx, dy = cx[-1] - cx[0], cy[-1] - cy[0]
        out.update(type="wipe", dir=_dir(dx, dy), conf=round(0.5 + 0.4 * (float(np.median(binfrac)) - 0.8) / 0.2, 2))
        if t_ms is not None and len(mids) >= 3:
            out["progress"] = fracb
    else:
        out.update(type="other", dir="none", conf=0.3)
    return out


def _ease_of(progress: list[float], t_ms: list[float], t_start: float, t_end: float, fps: float) -> dict | None:
    step = 1000 / fps
    t0g = np.arange(t_start - 2 * step, t_start + step + 1e-6, step / 2)
    dg = np.arange(max(step, (t_end - t_start) * 0.6), (t_end - t_start) * 1.4 + step, step / 2)
    y = np.concatenate([[0.0], progress, [1.0]])
    t = np.concatenate([[t_start - step], t_ms, [t_end]])
    return easing.fit(t, y, [1.0], True, t0g, dg)


# detection -------------------------------------------------------------------------------------------------
def detect(video, meta: dict, samples: np.ndarray, t_ms: list[int], idx: list[int]) -> dict:
    fps, n_frames, dur = meta["fps"], meta["frames"], meta["dur_ms"]
    sm = small(samples)
    s = scores(sm)
    thr = threshold(s)
    runs = candidates(s, thr)
    pad = int(round(REFINE_MS * fps / 1000))
    trans = []
    for a, b in runs:
        lo, hi = max(0, idx[a] - pad), min(n_frames - 1, idx[b + 1] + pad)
        win = decode_samples(video, list(range(lo, hi + 1)), meta["w"], meta["h"], SMALL_W, fps=fps)
        d = absdiff(win)
        peak, fa, fb = extent(d)
        first, last = lo + fa + 1, lo + fb + 1          # first changed frame, first fully-new frame
        A, B = win[fa], win[fb + 1]
        mids = [win[j] for j in range(fa + 1, fb + 1)]
        n_len = last - first + 1
        if n_len <= 2:
            cut_at = lo + peak + 1
            tr = {"type": "cut", "dir": "none", "conf": 0.95, "t_ms": frame_ms(cut_at, fps),
                  "frame": cut_at, "dur_ms": 0, "span_ms": [frame_ms(cut_at - 1, fps), frame_ms(cut_at, fps)],
                  "frames": [cut_at - 1, cut_at]}
        else:
            mt = [frame_ms(lo + j, fps) for j in range(fa + 1, fb + 1)]
            tr = classify(A, mids, B, mt)
            ta, tb = frame_ms(first - 1, fps), frame_ms(last, fps)
            tr.update(t_ms=int(round((ta + tb) / 2)), frame=int(round((first - 1 + last) / 2)),
                      dur_ms=int(round((last - first) * 1000 / fps)), span_ms=[ta, tb], frames=[first - 1, last])
            prog = tr.pop("progress", None)
            if prog:
                fit = _ease_of(prog, mt, ta, tb, fps)
                if fit:
                    tr["ease"] = {k: fit[k] for k in ("ease", "family", "bezier", "err")}
        tr["score"] = round(float(s[a:b + 1].max()), 3)
        trans.append(tr)
    trans = _enforce_min_len(_dedupe(trans), dur)
    edges = [0] + [t["t_ms"] for t in trans] + [dur]
    scenes = []
    for j in range(len(edges) - 1):
        tin = trans[j - 1] if j else None
        tout = trans[j] if j < len(trans) else None
        clean0 = tin["frames"][1] if tin else 0
        clean1 = tout["frames"][0] if tout else n_frames - 1
        scenes.append({"id": f"S{j + 1}", "t0_ms": edges[j], "t1_ms": edges[j + 1],
                       "clean": [clean0, clean1], "clean_ms": [frame_ms(clean0, fps), frame_ms(clean1, fps)],
                       "in": tin})
    return {"v": "scenes/1", "thr": round(thr, 4), "k_mad": K_MAD, "floor": FLOOR, "scenes": scenes,
            "coarse": [round(float(x), 3) for x in s]}


def _dedupe(trans: list[dict]) -> list[dict]:
    out = []
    for t in sorted(trans, key=lambda x: x["t_ms"]):
        if out and t["frames"][0] <= out[-1]["frames"][1]:
            if t["score"] > out[-1]["score"]:
                out[-1] = t
            continue
        out.append(t)
    return out


def _enforce_min_len(trans: list[dict], dur: int) -> list[dict]:
    changed = True
    while changed and trans:
        changed = False
        edges = [0] + [t["t_ms"] for t in trans] + [dur]
        for j in range(len(edges) - 1):
            if edges[j + 1] - edges[j] < MIN_SCENE_MS:
                # drop the weaker of the boundaries enclosing the short scene
                cand = [k for k in (j - 1, j) if 0 <= k < len(trans)]
                weakest = min(cand, key=lambda k: trans[k]["score"])
                trans.pop(weakest)
                changed = True
                break
    return trans

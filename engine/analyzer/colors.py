"""Dominant colours: deterministic weighted k-means in CIE Lab (seeded k-means++ init, numpy only)."""
from __future__ import annotations

import numpy as np

THUMB_W = 64


def to_lab(bgr: np.ndarray) -> np.ndarray:
    import cv2
    return cv2.cvtColor(bgr.astype(np.float32) / 255.0, cv2.COLOR_BGR2Lab).reshape(-1, 3)


def lab_to_hex(lab) -> str:
    import cv2
    px = np.array(lab, np.float32).reshape(1, 1, 3)
    b, g, r = np.clip(np.rint(cv2.cvtColor(px, cv2.COLOR_Lab2BGR)[0, 0] * 255), 0, 255).astype(int)
    return f"#{r:02x}{g:02x}{b:02x}"


def kmeans(x: np.ndarray, k: int, w: np.ndarray | None = None, iters: int = 25, seed: int = 0):
    """Weighted k-means. Returns (centres, weight share per centre); empty clusters are dropped."""
    x = x.astype(np.float64)
    w = np.ones(len(x)) if w is None else np.asarray(w, np.float64)
    rng = np.random.default_rng(seed)
    centres = [x[int(np.argmax(w))]]
    for _ in range(1, k):  # k-means++ (D^2 weighting), stops early when every point is covered
        d2 = np.min(((x[:, None, :] - np.array(centres)[None]) ** 2).sum(-1), axis=1) * w
        if d2.sum() <= 1e-9:
            break
        centres.append(x[rng.choice(len(x), p=d2 / d2.sum())])
    c = np.array(centres)
    for _ in range(iters):
        lab = np.argmin(((x[:, None, :] - c[None]) ** 2).sum(-1), axis=1)
        new = np.array([np.average(x[lab == j], axis=0, weights=w[lab == j]) if w[lab == j].sum() > 0 else c[j]
                        for j in range(len(c))])
        if np.allclose(new, c, atol=1e-4):
            c = new
            break
        c = new
    lab = np.argmin(((x[:, None, :] - c[None]) ** 2).sum(-1), axis=1)
    share = np.array([w[lab == j].sum() for j in range(len(c))]) / w.sum()
    keep = share > 0
    return c[keep], share[keep]


def merge(c: np.ndarray, share: np.ndarray, de: float) -> tuple[np.ndarray, np.ndarray]:
    """Greedily merge centres closer than `de` (Delta E 76), largest share first."""
    order = np.argsort(-share, kind="stable")
    out_c, out_s = [], []
    for j in order:
        for m, oc in enumerate(out_c):
            if np.linalg.norm(c[j] - oc) < de:
                tot = out_s[m] + share[j]
                out_c[m] = (oc * out_s[m] + c[j] * share[j]) / tot
                out_s[m] = tot
                break
        else:
            out_c.append(c[j].copy())
            out_s.append(share[j])
    return np.array(out_c), np.array(out_s)


def sample_colors(img: np.ndarray, k: int = 5, thumb_w: int = THUMB_W) -> list[tuple[list[float], float]]:
    import cv2
    h, w = img.shape[:2]
    th = max(1, int(round(h * thumb_w / w)))
    small = cv2.resize(img, (thumb_w, th), interpolation=cv2.INTER_AREA)
    c, s = merge(*kmeans(to_lab(small), k), de=3.0)
    order = np.argsort(-s, kind="stable")
    return [(c[j].tolist(), float(s[j])) for j in order]


def global_palette(per_sample: list[list[tuple[list[float], float]]], k: int = 8, de: float = 12.0,
                   min_share: float = 0.01) -> list[tuple[list[float], float]]:
    pts = np.array([lab for cols in per_sample for lab, _ in cols])
    wts = np.array([s / len(per_sample) for cols in per_sample for _, s in cols])
    c, s = merge(*kmeans(pts, k, wts), de=de)
    order = [j for j in np.argsort(-s, kind="stable") if s[j] >= min_share]
    tot = sum(s[j] for j in order)
    return [(c[j].tolist(), float(s[j] / tot)) for j in order]

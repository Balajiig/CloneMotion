"""Text regions without OCR: morphological gradient + Otsu + horizontal closing -> connected components.

A region is text-like when it is wide enough, has dense edges (glyph strokes, not a filled shape outline)
and many 0->1 transitions along its middle row. Content, role and layer meaning are not measured here:
Claude adds them from the contact sheets via analysis/annotations.json (src: inferred).
"""
from __future__ import annotations

import numpy as np

CLOSE, MIN_DENSITY = 0.035, 0.09   # word-joining kernel (fraction of width); glyph edges vs shape outlines


def regions(img: np.ndarray) -> list[dict]:
    import cv2
    h, w = img.shape[:2]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    grad = cv2.morphologyEx(gray, cv2.MORPH_GRADIENT, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)))
    otsu, _ = cv2.threshold(grad, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    bw = (grad > max(otsu, 30)).astype(np.uint8)
    kx = max(3, int(round(CLOSE * w)))
    closed = cv2.morphologyEx(bw, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (kx, 3)))
    n, _, stats, _ = cv2.connectedComponentsWithStats(closed, connectivity=8)
    out = []
    for i in range(1, n):
        x, y, bw_, bh, _ = (int(v) for v in stats[i])
        if not (0.015 * h <= bh <= 0.35 * h) or bw_ < 1.2 * bh:
            continue
        roi = bw[y:y + bh, x:x + bw_]
        density = float(roi.mean())
        mid = roi[bh // 2]
        transitions = int(np.count_nonzero(np.diff(mid.astype(np.int8)) == 1))
        if not (MIN_DENSITY <= density <= 0.85) or transitions < 4:
            continue
        cx = (x + bw_ / 2) / w
        align = "center" if abs(cx - 0.5) < 0.06 else ("left" if cx < 0.5 else "right")
        out.append({"bbox": [round(x / w, 4), round(y / h, 4), round(bw_ / w, 4), round(bh / h, 4)],
                    "size_norm": round(bh / h, 4), "align": align,
                    "density": round(density, 3), "transitions": transitions})
    out.sort(key=lambda r: (r["bbox"][1], r["bbox"][0]))
    return out


def iou(a, b) -> float:
    ax1, ay1, bx1, by1 = a[0] + a[2], a[1] + a[3], b[0] + b[2], b[1] + b[3]
    iw = max(0.0, min(ax1, bx1) - max(a[0], b[0]))
    ih = max(0.0, min(ay1, by1) - max(a[1], b[1]))
    inter = iw * ih
    union = a[2] * a[3] + b[2] * b[3] - inter
    return inter / union if union > 0 else 0.0

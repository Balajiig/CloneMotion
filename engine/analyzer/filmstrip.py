"""Filmstrips: exact source frames of a time range (optionally cropped) on one labelled image.

Approach ported from reanimate (MIT, (c) 2026 Niaz Morshed; scripts/frames.ts + scripts/sheet.ts "filmstrip"): pick a
range and crop first, read every tile with its timestamp, never look at single frames in bulk. Reimplemented in
Python/OpenCV; the row-of-exact-frames layout and burned-in frame numbers come from scripts/beats.py `sheet`.
Every tile is labelled `mm:ss.mmm fN` (frame N is at N * 1000 / fps ms). Output <= MAX_W px wide and high.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from engine.analyzer.sampling import decode_samples
from engine.common import write_atomic

MAX_W, MAX_H, PAD, LABEL_H, HEAD_H, MAX_TILES = 1600, 1600, 6, 18, 24, 12
BG, FG, ROW_FG, HEAD_FG = (24, 24, 24), (255, 255, 255), (255, 220, 120), (200, 200, 200)


def fmt(ms: float) -> str:
    ms = int(round(ms))
    return f"{ms // 60000:02d}:{ms // 1000 % 60:02d}.{ms % 1000:03d}"


def pick_range(f0: int, f1: int, tiles: int, step: int | None = None) -> list[int]:
    """Frames in [f0, f1]: every `step`-th frame, or `tiles` evenly spaced ones (first and last included)."""
    if f1 < f0:
        f0, f1 = f1, f0
    if step:
        return list(range(f0, f1 + 1, step))
    n = f1 - f0 + 1
    if n <= tiles:
        return list(range(f0, f1 + 1))
    return sorted({f0 + int(round(j * (n - 1) / (tiles - 1))) for j in range(tiles)})


def grid(groups: list[int], tw0: int, th0: int, row_label: bool) -> tuple[int, int, int]:
    """Columns and tile size: the largest tiles that fit MAX_W x MAX_H with every group wrapped onto whole lines."""
    best = (1, 1, 1)
    for cols in range(1, max(groups) + 1):
        tw = min(tw0, (MAX_W - (cols + 1) * PAD) // cols)
        th = int(round(th0 * tw / tw0))
        lines = sum((g + cols - 1) // cols for g in groups)
        h = HEAD_H + lines * (th + LABEL_H + PAD) + (len(groups) * LABEL_H if row_label else 0) + PAD
        if tw >= 1 and h <= MAX_H and tw * th >= best[1] * best[2]:      # ties -> more columns, shorter sheet
            best = (cols, tw, th)
    return best


def frames(video: Path, idx: list[int], meta: dict, crop: tuple[int, int, int, int] | None = None,
           width: int = 640) -> dict[int, np.ndarray]:
    """Exact source frames -> {frame: BGR}. Without a crop they are decoded at `width`; with a crop at full size
    (then cropped), so detail inside the crop is not lost."""
    want = sorted(set(idx))
    full = crop is not None
    imgs = decode_samples(video, want, meta["w"], meta["h"], meta["w"] if full else min(width, meta["w"]),
                          fps=meta["fps"] if want and want[0] > 0 else None)
    out = dict(zip(want, imgs))
    if crop:
        x, y, w, h = crop
        out = {k: v[y:y + h, x:x + w] for k, v in out.items()}
    return out


def render(groups: list[tuple[str, list[int]]], imgs: dict[int, np.ndarray], fps: float, header: str) -> np.ndarray:
    import cv2
    th0, tw0 = next(iter(imgs.values())).shape[:2]
    labelled = len(groups) > 1 or bool(groups[0][0])
    cols, tw, th = grid([len(fs) for _, fs in groups], tw0, th0, labelled)
    lines = sum((len(fs) + cols - 1) // cols for _, fs in groups)
    W = cols * tw + (cols + 1) * PAD
    H = HEAD_H + lines * (th + LABEL_H + PAD) + (len(groups) * LABEL_H if labelled else 0) + PAD
    img = np.full((H, max(W, 360), 3), BG, np.uint8)
    cv2.putText(img, header[:120], (PAD, 17), cv2.FONT_HERSHEY_SIMPLEX, 0.45, HEAD_FG, 1, cv2.LINE_AA)
    y = HEAD_H
    for label, fs in groups:
        if labelled:
            cv2.putText(img, label, (PAD, y + 13), cv2.FONT_HERSHEY_SIMPLEX, 0.45, ROW_FG, 1, cv2.LINE_AA)
            y += LABEL_H
        for k, f in enumerate(fs):
            r, c = divmod(k, cols)
            x0, y0 = PAD + c * (tw + PAD), y + r * (th + LABEL_H + PAD)
            tile = imgs[f]
            if tile.shape[:2] != (th, tw):
                tile = cv2.resize(tile, (tw, th), interpolation=cv2.INTER_AREA)
            img[y0:y0 + th, x0:x0 + tw] = tile
            cv2.putText(img, f"{fmt(f * 1000 / fps)} f{f}", (x0 + 2, y0 + th + 13), cv2.FONT_HERSHEY_SIMPLEX, 0.4,
                        FG, 1, cv2.LINE_AA)
        y += ((len(fs) + cols - 1) // cols) * (th + LABEL_H + PAD)
    return img


def write(path: Path, img: np.ndarray, quality: int = 88) -> Path:
    import cv2
    write_atomic(path, cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])[1].tobytes())
    return path

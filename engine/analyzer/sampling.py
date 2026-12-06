"""Sparse sampling on exact source frames, coarse segmentation, representative frame grabs.

Samples are source frame indices i_k = floor(k * fps / rate + 0.5) with rate = min(fps, cap), so every sample
has an exact source timestamp round(i * 1000 / fps) ms (constant frame rate assumed; meta records `vfr`).
"""
from __future__ import annotations

import math
import subprocess
from pathlib import Path

import numpy as np

from engine.analyzer.metadata import require
from engine.common import CliError


def schedule(fps: float, n_frames: int, cap: float = 8.0) -> tuple[list[int], float]:
    rate = min(fps, cap)
    step = fps / rate
    idx, k = [], 0
    while (i := math.floor(k * step + 0.5)) < n_frames:
        idx.append(i)
        k += 1
    return idx, rate


def frame_ms(i: int, fps: float) -> int:
    return int(round(i * 1000 / fps))


def scaled_size(w: int, h: int, width: int) -> tuple[int, int]:
    """Target size for a given width, height rounded to an even number."""
    width = min(width, w)
    return width, max(2, int(round(h * width / w / 2)) * 2)


def decode_samples(video: Path, indices: list[int], src_w: int, src_h: int, width: int = 320) -> np.ndarray:
    """Decode the whole stream at `width` px and keep only the scheduled frames (N, h, w, 3) BGR uint8."""
    require("ffmpeg")
    w, h = scaled_size(src_w, src_h, width)
    cmd = ["ffmpeg", "-v", "error", "-i", str(video), "-an", "-sn", "-vf", f"scale={w}:{h}:flags=area",
           "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    want, last = set(indices), indices[-1] if indices else -1
    out = np.empty((len(indices), h, w, 3), np.uint8)
    size, n, k = w * h * 3, 0, 0
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        while n <= last:
            buf = p.stdout.read(size)
            if len(buf) < size:
                break
            if n in want:
                out[k] = np.frombuffer(buf, np.uint8).reshape(h, w, 3)
                k += 1
            n += 1
    finally:
        p.stdout.close()
        p.kill()
        err = p.stderr.read().decode(errors="ignore")
        p.wait()
    if k == 0:
        raise CliError(f"could not decode frames from {video.name}: {err.strip()[:120]}", "bad_video")
    return out[:k]


def grab_frame(video: Path, i: int, fps: float, src_w: int, src_h: int, max_w: int = 960) -> np.ndarray:
    """Exact source frame i (seek to half a frame before it), downscaled to <= max_w."""
    import cv2
    require("ffmpeg")
    ss = max(0.0, (i - 0.5) / fps)
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{ss:.6f}", "-i", str(video), "-frames:v", "1", "-an", "-sn",
           "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    p = subprocess.run(cmd, capture_output=True)
    if p.returncode != 0 or len(p.stdout) < src_w * src_h * 3:
        raise CliError(f"could not grab frame {i} from {video.name}", "bad_video")
    img = np.frombuffer(p.stdout[:src_w * src_h * 3], np.uint8).reshape(src_h, src_w, 3)
    w, h = scaled_size(src_w, src_h, max_w)
    return img if (w, h) == (src_w, src_h) else cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA)


def diffs(samples: np.ndarray) -> np.ndarray:
    """Mean absolute difference between consecutive samples (0-255 scale), length N-1."""
    if len(samples) < 2:
        return np.zeros(0)
    a = samples.astype(np.int16)
    return np.abs(a[1:] - a[:-1]).mean(axis=(1, 2, 3))


def segments(t_ms: list[int], d: np.ndarray, dur_ms: int, thr: float) -> list[dict]:
    """Coarse segments split where consecutive-sample diff > thr. A run of 1 change = cut, longer = gradual.

    Boundary for a cut = first sample of the new segment; for a gradual change = midpoint of the run.
    Precise scene detection (sub-sample timing, fade classification) belongs to the scenes stage.
    """
    runs, k = [], 0
    while k < len(d):
        if d[k] > thr:
            a = k
            while k + 1 < len(d) and d[k + 1] > thr:
                k += 1
            runs.append((a, k))
        k += 1
    bounds = []
    for a, b in runs:
        if a == b:
            bounds.append({"t": t_ms[a + 1], "type": "cut", "span": [t_ms[a], t_ms[a + 1]]})
        else:
            bounds.append({"t": int(round((t_ms[a] + t_ms[b + 1]) / 2)), "type": "gradual",
                           "span": [t_ms[a], t_ms[b + 1]]})
    edges = [0] + [b["t"] for b in bounds] + [dur_ms]
    spans = [b["span"] for b in bounds]
    segs = []
    for j in range(len(edges) - 1):
        t0, t1 = edges[j], edges[j + 1]
        in_seg = [k for k, t in enumerate(t_ms) if t0 <= t < t1]
        clean = [k for k in in_seg if not any(a < t_ms[k] < b for a, b in spans)]  # skip mid-transition samples
        pool = clean or in_seg or [min(range(len(t_ms)), key=lambda k: abs(t_ms[k] - t0))]
        mid = (t_ms[pool[0]] + t_ms[pool[-1]]) / 2
        rep = min(pool, key=lambda k: (abs(t_ms[k] - mid), k))
        segs.append({"id": f"S{j + 1}", "t0_ms": t0, "t1_ms": t1, "rep": rep,
                     "in": bounds[j - 1]["type"] if j > 0 else "start",
                     "in_span": bounds[j - 1]["span"] if j > 0 else None})
    return segs

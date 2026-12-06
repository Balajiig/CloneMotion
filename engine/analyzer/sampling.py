"""Sparse sampling on exact source frames, windowed decodes, representative frame grabs.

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


def decode_samples(video: Path, indices: list[int], src_w: int, src_h: int, width: int = 320,
                   fps: float | None = None) -> np.ndarray:
    """Decode at `width` px and keep only the listed source frames -> (N, h, w, 3) BGR uint8.

    With `fps`, decoding starts with an accurate seek to the first wanted frame (window decodes);
    without it the stream is decoded from frame 0.
    """
    require("ffmpeg")
    w, h = scaled_size(src_w, src_h, width)
    start = indices[0] if (fps and indices and indices[0] > 0) else 0
    seek = ["-ss", f"{(start - 0.5) / fps:.6f}"] if start else []
    cmd = ["ffmpeg", "-v", "error", *seek, "-i", str(video), "-an", "-sn", "-vf", f"scale={w}:{h}:flags=area",
           "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    want, last = set(indices), indices[-1] if indices else -1
    out = np.empty((len(indices), h, w, 3), np.uint8)
    size, n, k = w * h * 3, start, 0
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

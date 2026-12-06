#!/usr/bin/env python3
"""Sub-beat, transition and caption timing evidence for a reference video. Deterministic, no AI calls.

  beats.py measure <video> --out DIR [--band 0.74,0.81] [--json]
      Every frame (analysis res 270x480 gray): content-area and caption-band frame diffs, per-band horizontal
      shift (phase correlation), activity bursts with pre/post change magnitude, caption update events, and an
      audio RMS envelope + onset list. Writes DIR/measure.json (compact).
  beats.py sheet <video> --out DIR --name N --rows "label:f1,f2,..;label:.." [--crop x,y,w,h] [--tile-w 190]
      Contact sheet of exact frame numbers (one row per label), crop in source pixels, mm:ss.mmm + frame number
      burned into every tile, <=1600 px wide. --tile-w 0 keeps the crop at full resolution.

Frame n is shown at t = n * 1000 / fps ms (constant-fps source). Exit codes: 0 ok, 1 error, 2 usage, 3 missing dep.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

AW, AH = 270, 480          # analysis resolution (1/4 of 1080x1920)
MAX_W, PAD, LABEL_H = 1600, 6, 20


def log(*a) -> None:
    print(*a, file=sys.stderr)


def deps():
    try:
        import cv2
        import numpy as np
    except ImportError as e:  # pragma: no cover
        log(f"missing dependency: {e.name}. fix: python3 -m pip install opencv-python-headless numpy")
        sys.exit(3)
    return cv2, np


def fmt(ms: float) -> str:
    ms = int(round(ms))
    return f"{ms // 60000:02d}:{ms // 1000 % 60:02d}.{ms % 1000:03d}"


def open_video(cv2, path: str):
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        log(f"cannot open video: {path}")
        sys.exit(1)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    return cap, fps


def runs(mask, gap: int) -> list[list[int]]:
    """Index runs where mask is true, merging runs separated by <= gap false frames."""
    out: list[list[int]] = []
    for i, m in enumerate(mask):
        if not m:
            continue
        if out and i - out[-1][1] <= gap + 1:
            out[-1][1] = i
        else:
            out.append([i, i])
    return out


def audio_envelope(np, video: str) -> dict:
    """10 ms RMS (dBFS) and spectral-flux onsets from the mono 16 kHz soundtrack."""
    try:
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", video, "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                             capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError) as e:
        log(f"audio skipped: {e}")
        return {}
    x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    hop, win = 160, 512
    n = max(0, (len(x) - win) // hop)
    if n == 0:
        return {}
    idx = np.arange(win)[None, :] + hop * np.arange(n)[:, None]
    frames = x[idx] * np.hanning(win)[None, :]
    rms = np.sqrt((x[idx] ** 2).mean(axis=1) + 1e-12)
    db = 20 * np.log10(rms + 1e-9)
    mag = np.abs(np.fft.rfft(frames, axis=1))
    flux = np.maximum(0, np.diff(np.log1p(mag), axis=0)).sum(axis=1)
    flux = np.concatenate([[0], flux])
    k = 5
    med = np.array([np.median(flux[max(0, i - 25):i + 25]) for i in range(n)])
    thr = med + k * np.median(np.abs(flux - np.median(flux)))
    onsets = [i for i in range(1, n - 1) if flux[i] > thr[i] and flux[i] >= flux[i - 1] and flux[i] >= flux[i + 1]
              and db[i] > db.max() - 40]
    dedup: list[int] = []
    for i in onsets:                              # >= 60 ms apart
        if not dedup or i - dedup[-1] >= 6:
            dedup.append(i)
    voiced = runs(db > db.max() - 35, gap=12)     # silences < 120 ms bridged
    return {"hop_ms": 10, "peak_db": round(float(db.max()), 1),
            "onsets_ms": [i * 10 for i in dedup],
            "voiced_ms": [[a * 10, b * 10 + 10] for a, b in voiced if b - a >= 5],
            "db": [round(float(v), 1) for v in db]}


PHRASE_DC, RISE_DC, MIN_GAP = 8.0, 0.3, 3


def caption_onsets(dc) -> list[list]:
    """Caption-band updates: [frame, kind, peak]. 'phrase' = pill content replaced (diff spike >= PHRASE_DC),
    'word' = a new word fading in: a rise of >= RISE_DC above the running minimum since the last onset
    (word fades overlap, so onsets are split at local minima). Onset frame = first rising frame."""
    out: list[list] = []
    lo, last = float(dc[0]), -MIN_GAP
    for i in range(1, len(dc)):
        v = float(dc[i])
        lo = min(lo, v)
        rising = v - lo >= RISE_DC and v > dc[i - 1]
        if (v >= PHRASE_DC or rising) and i - last >= MIN_GAP:
            j = i                                  # walk back to the local minimum that starts this rise
            while j > last + 1 and dc[j - 1] < dc[j]:
                j -= 1
            on = i if v >= PHRASE_DC else j + 1 if j < i else i
            peak = float(max(dc[i:i + 4]))
            out.append([on, "phrase" if peak >= PHRASE_DC else "word", round(peak, 2)])
            last, lo = i, v
    return out


def measure(args) -> int:
    cv2, np = deps()
    cap, fps = open_video(cv2, args.video)
    b0, b1 = (float(v) for v in args.band.split(","))
    y0, y1 = int(b0 * AH), int(b1 * AH)
    bands = {"top": (0, int(0.33 * AH)), "mid": (int(0.33 * AH), y0), "cap": (y0, y1), "low": (y1, AH)}
    frames, dm, dc, dx = [], [0.0], [0.0], {k: [0.0] for k in bands}
    prev = None
    while True:
        ok, f = cap.read()
        if not ok:
            break
        g = cv2.resize(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), (AW, AH), interpolation=cv2.INTER_AREA)
        if prev is not None:
            d = cv2.absdiff(g, prev)
            dm.append(float(np.concatenate([d[:y0], d[y1:]]).mean()))
            dc.append(float(d[y0:y1].mean()))
            for k, (a, b) in bands.items():
                p = prev[a:b].astype(np.float64)
                c = g[a:b].astype(np.float64)
                win = cv2.createHanningWindow((AW, b - a), cv2.CV_64F)
                (sx, _), resp = cv2.phaseCorrelate(p, c, win)
                dx[k].append(round(sx * 1080 / AW, 1) if resp > 0.15 else None)
        frames.append(g)
        prev = g
    cap.release()
    n = len(frames)
    if n < 2:
        log("video has < 2 frames")
        return 1
    arr = np.stack(frames)
    content = np.ones(AH, bool)
    content[y0:y1] = False
    dm_a = np.array(dm)
    thr = max(0.35, 4 * float(np.median(dm_a)))
    bursts = []
    for a, b in runs(dm_a > thr, gap=3):
        pre, post = max(0, a - 2), min(n - 1, b + 2)
        d = np.abs(arr[post].astype(np.int16) - arr[pre].astype(np.int16))[content]
        bursts.append([a, b, round(float(d.mean()), 2), round(float((d > 12).mean()), 3), round(float(dm_a[a:b + 1].max()), 2)])
    dc_a = np.array(dc)
    cthr = PHRASE_DC
    cap_ev = caption_onsets(dc_a)
    out = {"video": args.video, "fps": fps, "n": n, "res": [AW, AH], "band": [b0, b1], "thr": [round(thr, 3), round(cthr, 3)],
           "dm": [round(v, 2) for v in dm], "dc": [round(v, 2) for v in dc], "dx": dx,
           "bursts": bursts, "cap_events": cap_ev, "audio": audio_envelope(np, args.video)}
    od = Path(args.out)
    od.mkdir(parents=True, exist_ok=True)
    (od / "measure.json").write_text(json.dumps(out, separators=(",", ":")))
    summ = {"ok": True, "cmd": "measure", "out": str(od / "measure.json"), "frames": n, "fps": fps,
            "bursts": len(bursts), "cap_events": len(cap_ev), "audio_onsets": len(out["audio"].get("onsets_ms", []))}
    print(json.dumps(summ) if args.json else "\n".join(f"{k}: {v}" for k, v in summ.items()))
    return 0


def sheet(args) -> int:
    cv2, np = deps()
    rows = []
    for part in args.rows.split(";"):
        label, _, fs = part.partition(":")
        rows.append((label.strip(), [int(v) for v in fs.split(",") if v.strip()]))
    want = sorted({f for _, fs in rows for f in fs})
    if not want:
        log("no frames given")
        return 2
    cap, fps = open_video(cv2, args.video)
    got, i = {}, 0
    while i <= want[-1]:
        ok, f = cap.read()
        if not ok:
            break
        if i in want:
            got[i] = f
        i += 1
    cap.release()
    missing = [f for f in want if f not in got]
    if missing:
        log(f"frames past end of video: {missing}")
        return 1
    h0, w0 = next(iter(got.values())).shape[:2]
    x, y, w, h = (int(v) for v in args.crop.split(",")) if args.crop else (0, 0, w0, h0)
    cols = max(len(fs) for _, fs in rows)
    tw = args.tile_w or w
    tw = min(tw, (MAX_W - (cols + 1) * PAD) // cols)
    th = int(round(h * tw / w))
    lab_w = 0
    sw = cols * tw + (cols + 1) * PAD
    sh = len(rows) * (th + 2 * LABEL_H + PAD) + PAD
    img = np.full((sh, sw, 3), 24, np.uint8)
    for r, (label, fs) in enumerate(rows):
        ry = PAD + r * (th + 2 * LABEL_H + PAD)
        cv2.putText(img, label, (PAD, ry + 14), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (120, 220, 255), 1, cv2.LINE_AA)
        for c, fno in enumerate(fs):
            tx = PAD + lab_w + c * (tw + PAD)
            crop = got[fno][y:y + h, x:x + w]
            img[ry + LABEL_H:ry + LABEL_H + th, tx:tx + tw] = cv2.resize(crop, (tw, th), interpolation=cv2.INTER_AREA)
            cv2.putText(img, f"{fmt(fno * 1000 / fps)} f{fno}", (tx + 2, ry + LABEL_H + th + 14),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.4, (255, 255, 255), 1, cv2.LINE_AA)
    od = Path(args.out)
    od.mkdir(parents=True, exist_ok=True)
    p = od / f"{args.name}.jpg"
    cv2.imwrite(str(p), img, [cv2.IMWRITE_JPEG_QUALITY, 88])
    print(json.dumps({"ok": True, "cmd": "sheet", "out": str(p), "size": [sw, sh], "tiles": sum(len(f) for _, f in rows)}))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="beats.py", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("measure")
    m.add_argument("video")
    m.add_argument("--out", required=True)
    m.add_argument("--band", default="0.74,0.81", help="caption band as y0,y1 fractions of height")
    m.add_argument("--json", action="store_true")
    s = sub.add_parser("sheet")
    s.add_argument("video")
    s.add_argument("--out", required=True)
    s.add_argument("--name", required=True)
    s.add_argument("--rows", required=True)
    s.add_argument("--crop")
    s.add_argument("--tile-w", type=int, default=190)
    s.add_argument("--json", action="store_true")
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    return measure(a) if a.cmd == "measure" else sheet(a)


if __name__ == "__main__":
    sys.exit(main())

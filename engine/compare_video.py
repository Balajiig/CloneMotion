"""compare --video: split-screen MP4 (reference left, output right) + GIF, 1080x1080, <= 15 s.

Time is mapped scene by scene: output scene k at fraction f of its span shows reference scene k (its ref_scene)
at the same fraction, so cuts line up even when the output was retimed. If the output is longer than 15 s the
whole thing is sped up uniformly. Overlays come from compare.json / the spec, never from new measurement:
- a timeline under each panel with that video's scene boundaries (transition type labelled) and a playhead;
- a boundary flash ("CUT", "FADE", ...) on both panels for 400 ms after each boundary;
- an easing inset per panel for the active beat: the reference element's fitted ease (left) and the ease the
  analyzer measured on the output (right; the planned ease, labelled so, when the output beat was not separable),
  with a dot at the current progress.
Cached by key (both video keys + overlay data); deterministic (single-threaded x264, bitexact).
"""
from __future__ import annotations

import json
import math
import subprocess
from pathlib import Path

from engine.common import log, read_json, sha1_str, video_key, write_json

VIDEO_VERSION = "1"
SIZE, FPS, MAX_MS = 1080, 30, 15000
HEAD, TL_H, PAD = 56, 74, 10
COL = SIZE // 2
BOX_W, BOX_H = COL - 2 * PAD, SIZE - HEAD - TL_H - PAD
INSET = 150
FLASH_MS = 400
BG, FG, DIM, ACC = (17, 17, 17), (235, 235, 235), (120, 120, 120), (80, 200, 255)


def _v(x):
    return x["v"] if isinstance(x, dict) and "v" in x else x


def _fit(w: int, h: int) -> tuple[int, int]:
    s = min(BOX_W / w, BOX_H / h)
    return int(w * s) // 2 * 2, int(h * s) // 2 * 2


def _probe(video: Path) -> tuple[int, int, float]:
    p = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=width,height,r_frame_rate", "-of", "json", str(video)], capture_output=True, text=True)
    s = json.loads(p.stdout)["streams"][0]
    n, d = s["r_frame_rate"].split("/")
    return s["width"], s["height"], float(n) / float(d)


class Frames:
    """Every frame of a video at panel size, kept JPEG-compressed in memory (random access by time)."""

    def __init__(self, video: Path):
        import cv2
        import numpy as np
        w, h, self.fps = _probe(video)
        self.w, self.h = _fit(w, h)
        p = subprocess.Popen(["ffmpeg", "-v", "error", "-i", str(video), "-vf", f"scale={self.w}:{self.h}:flags=area",
                              "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], stdout=subprocess.PIPE)
        n = self.w * self.h * 3
        self.jpgs = []
        while True:
            buf = p.stdout.read(n)
            if len(buf) < n:
                break
            img = np.frombuffer(buf, np.uint8).reshape(self.h, self.w, 3)
            self.jpgs.append(cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tobytes())
        p.wait()

    def at(self, t_ms: float):
        import cv2
        import numpy as np
        i = min(max(int(t_ms * self.fps / 1000 + 1e-6), 0), len(self.jpgs) - 1)
        return cv2.imdecode(np.frombuffer(self.jpgs[i], np.uint8), cv2.IMREAD_COLOR)


def segments(sb: dict, spec: dict, planned: list[dict], out_ms: float) -> list[dict]:
    """Per storyboard scene: output span [o0, o1) (boundaries at the overlap midpoint) and its reference span."""
    ref = {s["id"]: s for s in spec["scenes"]}
    segs = []
    for k, (s, p) in enumerate(zip(sb["scenes"], planned)):
        o0 = p["boundary_ms"] if k else 0.0
        o1 = planned[k + 1]["boundary_ms"] if k + 1 < len(planned) else out_ms
        r = ref.get(s.get("ref_scene"))
        segs.append({"id": s["id"], "tpl": s["template"], "o0": o0, "o1": o1, "start": p["start_ms"],
                     "ref": s.get("ref_scene"), "r0": _v(r["t0_ms"]) if r else None, "r1": _v(r["t1_ms"]) if r else None})
    return segs


def _txt(img, s, org, scale=0.55, col=FG, th=1):
    import cv2
    cv2.putText(img, s, org, cv2.FONT_HERSHEY_SIMPLEX, scale, col, th, cv2.LINE_AA)


def _timeline(img, x0: int, y0: int, w: int, total: float, marks: list[tuple[float, str]], t: float, label: str):
    import cv2
    y = y0 + 30
    cv2.line(img, (x0, y), (x0 + w, y), DIM, 2, cv2.LINE_AA)
    for tm, kind in marks:
        x = x0 + round(w * tm / total)
        cv2.line(img, (x, y - 12), (x, y + 12), FG, 2, cv2.LINE_AA)
        _txt(img, kind, (min(x + 4, x0 + w - 44), y - 16), 0.42, FG)
    px = x0 + round(w * min(max(t / total, 0), 1))
    cv2.line(img, (x0, y), (px, y), ACC, 4, cv2.LINE_AA)
    cv2.circle(img, (px, y), 7, ACC, -1, cv2.LINE_AA)
    _txt(img, label, (x0, y + 34), 0.45, DIM)


def _inset(img, x: int, y: int, ease_name: str | None, p: float | None, title: str, sub: str):
    import cv2
    import numpy as np
    from engine.analyzer.easing import MODELS, ease
    roi = img[y:y + INSET, x:x + INSET]
    roi[:] = (roi * 0.25).astype(np.uint8)
    cv2.rectangle(img, (x, y), (x + INSET - 1, y + INSET - 1), DIM, 1)
    _txt(img, title, (x + 6, y + 16), 0.42, FG)
    _txt(img, sub, (x + 6, y + INSET - 8), 0.38, DIM)
    gx, gy, gw, gh = x + 14, y + 28, INSET - 28, INSET - 58
    if not ease_name or ease_name not in MODELS:
        _txt(img, "no tracked beat", (x + 10, y + INSET // 2 + 4), 0.4, DIM)
        return
    xs = np.linspace(0, 1, 48)
    ys = np.asarray(ease(ease_name, xs), float)
    pts = np.stack([gx + xs * gw, gy + gh - np.clip(ys, -0.25, 1.25) * gh], 1).round().astype(np.int32)
    cv2.line(img, (gx, gy + gh), (gx + gw, gy + gh), DIM, 1)
    cv2.line(img, (gx, gy), (gx, gy + gh), DIM, 1)
    cv2.polylines(img, [pts], False, FG, 2, cv2.LINE_AA)
    if p is not None:
        q = float(ease(ease_name, p))
        cv2.circle(img, (round(gx + p * gw), round(gy + gh - q * gh)), 6, ACC, -1, cv2.LINE_AA)


def _beat(rows: list[dict], local: float, side: str) -> tuple[dict | None, float | None]:
    """Active beat at scene-local time: the latest started one (else the first); progress in [0, 1]."""
    def span(r):
        t = r["ref_t"] if side == "ref" else (r["out_t"] if r.get("out_t") is not None else r["plan_t"])
        d = r.get("ref_dur") if side == "ref" else (r.get("out_dur") or r.get("plan_dur"))
        return t, max(d or 1, 1)
    if not rows:
        return None, None
    started = [r for r in rows if span(r)[0] <= local]
    r = max(started, key=lambda r: span(r)[0]) if started else min(rows, key=lambda r: span(r)[0])
    t, d = span(r)
    return r, min(max((local - t) / d, 0.0), 1.0)


def render(pdir: Path, qdir: Path, ref_video: Path, out_video: Path, sb: dict, spec: dict, planned: list[dict],
           data: dict, force: bool = False) -> dict:
    import cv2
    import numpy as np
    out_ms = data["out"]["dur_ms"]
    ref_ms = data["ref"]["dur_ms"]
    segs = segments(sb, spec, planned, out_ms)
    speed = max(1.0, out_ms / MAX_MS)
    n = math.floor(out_ms / speed * FPS / 1000)
    mp4, gif, state_p = qdir / "compare.mp4", qdir / "compare.gif", qdir / "compare-video.json"
    overlay = {k: data[k] for k in ("timing", "transitions", "easing")}
    key = sha1_str(VIDEO_VERSION, video_key(ref_video), video_key(out_video), json.dumps(overlay, sort_keys=True),
                   json.dumps(segs, sort_keys=True))
    summary = {"mp4": str(mp4.relative_to(pdir)), "gif": str(gif.relative_to(pdir)), "size": [SIZE, SIZE], "fps": FPS,
               "frames": n, "duration_ms": round(n * 1000 / FPS), "speed": round(speed, 3)}
    if not force and mp4.exists() and gif.exists() and state_p.exists() and read_json(state_p).get("key") == key:
        return {**summary, "cached": True}
    log(f"[compare] split-screen video: {n} frames, speed x{speed:.2f}")
    ref_f, out_f = Frames(ref_video), Frames(out_video)
    ref_type = {s["id"]: _v(s["transition_in"]["type"]) for s in spec["scenes"]}
    ref_marks = [(_v(s["t0_ms"]), _v(s["transition_in"]["type"]).upper()) for s in spec["scenes"][1:]]
    plan_types = {r["id"]: r["plan"] for r in data["transitions"]}
    out_marks = [(s["o0"], plan_types.get(s["id"], "cut").upper()) for s in segs[1:]]
    ez = {}
    for r in data["easing"]:
        ez.setdefault(r["id"], []).append(r)
    tmp = mp4.with_suffix(".tmp.mp4")
    enc = subprocess.Popen(["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{SIZE}x{SIZE}",
                            "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "medium", "-crf", "20",
                            "-pix_fmt", "yuv420p", "-threads", "1", "-x264-params", "threads=1", "-fflags", "+bitexact",
                            "-flags:v", "+bitexact", "-map_metadata", "-1", "-movflags", "+faststart", str(tmp)],
                           stdin=subprocess.PIPE)
    try:
        for i in range(n):
            t_out = i * 1000 / FPS * speed
            seg = next((s for s in segs if s["o0"] <= t_out < s["o1"]), segs[-1])
            f = (t_out - seg["o0"]) / max(seg["o1"] - seg["o0"], 1)
            t_ref = seg["r0"] + f * (seg["r1"] - seg["r0"]) if seg["ref"] else None
            img = np.empty((SIZE, SIZE, 3), np.uint8)
            img[:] = BG
            cv2.line(img, (COL, 0), (COL, SIZE), (60, 60, 60), 2)
            for side, x0, frames, t in (("ref", 0, ref_f, t_ref), ("out", COL, out_f, t_out)):
                px, py = x0 + (COL - frames.w) // 2, HEAD + (BOX_H - frames.h) // 2
                if t is None:
                    _txt(img, "no reference scene", (x0 + 150, HEAD + BOX_H // 2), 0.6, DIM)
                else:
                    img[py:py + frames.h, px:px + frames.w] = frames.at(t)
                rows = ez.get(seg["id"], [])
                local = (t - seg["r0"]) if side == "ref" and t is not None else t_out - seg["start"]
                r, p = _beat(rows, local, side) if t is not None else (None, None)
                if side == "ref":
                    name, sub = (r["ref"], f"fit {seg['ref']}") if r else (None, "")
                else:
                    meas = r and r.get("out") not in (None, "none")
                    name = (r["out"] if meas else r["plan"]) if r else None
                    sub = ("measured" if meas else "planned, not separable") if r else ""
                if t is not None:
                    _inset(img, px + 10, py + frames.h - INSET - 10, name, p, f"ease {name}" if name else "ease", sub)
                since = [t_out - s["o0"] for s in segs[1:] if 0 <= t_out - s["o0"] < FLASH_MS * speed]
                if since:
                    kind = (plan_types.get(seg["id"], "cut") if side == "out" else ref_type.get(seg["ref"], "cut")).upper()
                    cv2.rectangle(img, (px + 10, py + 10), (px + 130, py + 44), ACC, -1)
                    _txt(img, kind, (px + 20, py + 35), 0.75, (17, 17, 17), 2)
            tl_y = HEAD + BOX_H
            if t_ref is not None:
                _timeline(img, PAD + 6, tl_y, COL - 2 * PAD - 12, ref_ms, ref_marks, t_ref, f"reference {ref_ms / 1000:.1f} s")
            _timeline(img, COL + PAD + 6, tl_y, COL - 2 * PAD - 12, out_ms, out_marks, t_out,
                      f"output {out_ms / 1000:.1f} s" + (f"  (shown x{speed:.2f})" if speed > 1 else ""))
            _txt(img, f"REFERENCE {seg['ref'] or '-'}  {(t_ref or 0) / 1000:5.2f}s", (PAD + 6, 36), 0.7, FG, 2)
            _txt(img, f"OUTPUT {seg['id']} {seg['tpl'][:16]}  {t_out / 1000:5.2f}s", (COL + PAD + 6, 36), 0.7, FG, 2)
            enc.stdin.write(img.tobytes())
        enc.stdin.close()
    except BrokenPipeError:
        pass
    if enc.wait() != 0:
        tmp.unlink(missing_ok=True)
        raise RuntimeError("ffmpeg failed writing compare.mp4")
    tmp.replace(mp4)
    gtmp = gif.with_suffix(".tmp.gif")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(mp4), "-filter_complex",
                    "fps=12,scale=540:540:flags=lanczos,split[a][b];[a]palettegen=max_colors=96:stats_mode=diff[p];"
                    "[b][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle", "-loop", "0", str(gtmp)],
                   check=True)
    gtmp.replace(gif)
    write_json(state_p, {"key": key, **summary})
    return {**summary, "cached": False, "gif_bytes": gif.stat().st_size}

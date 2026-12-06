"""clonemotion validate-video <mp4>: container/stream checks against the render targets plus black/frozen frames.

Targets come from the render sidecar (<mp4 minus .mp4>.json) when present; flags override. Holds in motion
design are normal, so frozen stretches are warnings unless (nearly) the whole video is frozen.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path

from engine.common import EXIT_MISSING_DEP, CliError, read_json

BLACK_PIX_TH = 0.05          # luma below ~5% of range counts as black (dark brand backgrounds sit above it)
FREEZE_NOISE, FREEZE_MIN_S = "-60dB", 2.0
STUCK_RATIO = 0.9            # frozen for >= 90% of the duration -> error (seek is not driving the timeline)
LOUDNESS_TOL_LU = 2.0       # integrated loudness within +-2 LU of the render target


def _probe(path: Path) -> dict:
    p = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-show_entries",
                        "stream=index,codec_type,codec_name,width,height,r_frame_rate,avg_frame_rate,pix_fmt,nb_read_frames,duration"
                        ":format=duration,format_name", "-of", "json", str(path)], capture_output=True, text=True)
    if p.returncode != 0:
        raise CliError(f"ffprobe cannot read {path.name}: {p.stderr.strip()[-200:]}", "bad_video")
    return json.loads(p.stdout)


def _faststart(path: Path) -> bool | None:
    """True when the moov atom precedes mdat (progressive playback)."""
    with path.open("rb") as f:
        pos, size = 0, path.stat().st_size
        while pos < size:
            f.seek(pos)
            hdr = f.read(16)
            if len(hdr) < 8:
                return None
            n, kind = int.from_bytes(hdr[:4], "big"), hdr[4:8]
            if n == 1:
                n = int.from_bytes(hdr[8:16], "big")
            if kind == b"moov":
                return True
            if kind == b"mdat":
                return False
            if n < 8:
                return None
            pos += n
    return None


def _detect(path: Path) -> tuple[list, list]:
    p = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-an", "-vf",
                        f"blackdetect=d=0:pix_th={BLACK_PIX_TH},freezedetect=n={FREEZE_NOISE}:d={FREEZE_MIN_S}",
                        "-f", "null", "-"], capture_output=True, text=True)
    err = p.stderr
    black = [(float(a), float(b)) for a, b in re.findall(r"black_start:([\d.]+) black_end:([\d.]+)", err)]
    starts = [float(x) for x in re.findall(r"freeze_start: ([\d.]+)", err)]
    durs = [float(x) for x in re.findall(r"freeze_duration: ([\d.]+)", err)]
    ends = [float(x) for x in re.findall(r"freeze_end: ([\d.]+)", err)]
    freezes = [(s, durs[i] if i < len(durs) else None, ends[i] if i < len(ends) else None) for i, s in enumerate(starts)]
    return black, freezes


def check(mp4: str, expect: dict | None = None) -> dict:
    if not shutil.which("ffprobe") or not shutil.which("ffmpeg"):
        raise CliError("ffmpeg/ffprobe not found", "missing_dep", EXIT_MISSING_DEP, fix="sudo apt install ffmpeg")
    path = Path(mp4)
    if not path.is_file():
        raise CliError(f"no such file: {mp4}", "not_found")
    side = path.with_suffix(".json")
    target = {}
    if side.exists():
        try:
            target = {k: v for k, v in read_json(side).items() if k in ("w", "h", "fps", "frames", "duration_ms", "codec",
                                                                       "pix_fmt", "audio", "dark_bg_ok",
                                                                       "loudness_lufs", "audio_codec")}
        except ValueError:
            target = {}
    target.update({k: v for k, v in (expect or {}).items() if v is not None})
    info = _probe(path)
    vs = [s for s in info.get("streams", []) if s.get("codec_type") == "video"]
    has_audio = any(s.get("codec_type") == "audio" for s in info.get("streams", []))
    errors, warnings = [], []
    if not vs:
        raise CliError(f"{path.name} has no video stream", "bad_video")
    v = vs[0]
    fps = float(Fraction(v.get("avg_frame_rate") or v.get("r_frame_rate") or "0/1")) if v.get("avg_frame_rate") != "0/0" else 0.0
    nb = int(v.get("nb_read_frames") or 0)
    dur_ms = float(v.get("duration") or info.get("format", {}).get("duration") or 0) * 1000
    aud = next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), None)
    got = {"codec": v.get("codec_name"), "pix_fmt": v.get("pix_fmt"), "w": v.get("width"), "h": v.get("height"),
           "fps": round(fps, 3), "frames": nb, "duration_ms": round(dur_ms, 1), "audio": has_audio,
           "faststart": _faststart(path)}
    want_codec, want_pix = target.get("codec", "h264"), target.get("pix_fmt", "yuv420p")
    if got["codec"] != want_codec:
        errors.append(f"codec {got['codec']} != {want_codec}")
    if got["pix_fmt"] != want_pix:
        errors.append(f"pix_fmt {got['pix_fmt']} != {want_pix}")
    for k in ("w", "h"):
        if k in target and got[k] != target[k]:
            errors.append(f"{k} {got[k]} != {target[k]}")
    tf = target.get("fps")
    if tf and abs(fps - tf) > 0.01:
        errors.append(f"fps {got['fps']} != {tf}")
    frame_ms = 1000 / (tf or fps or 30)
    if "duration_ms" in target and abs(dur_ms - target["duration_ms"]) > frame_ms + 0.5:
        errors.append(f"duration {got['duration_ms']} ms not within 1 frame of {target['duration_ms']} ms")
    if "frames" in target and nb != target["frames"]:
        errors.append(f"frame count {nb} != {target['frames']}")
    if "audio" in target and has_audio != target["audio"]:
        errors.append(f"audio stream {'present' if has_audio else 'missing'}, expected {target['audio']}")
    if aud:
        got["audio_codec"] = aud.get("codec_name")
        got["audio_ms"] = round(float(aud.get("duration") or 0) * 1000, 1)
        if abs(got["audio_ms"] - dur_ms) > 2 * frame_ms:
            errors.append(f"audio {got['audio_ms']} ms vs video {got['duration_ms']} ms (more than 2 frames apart)")
        if target.get("audio_codec") and got["audio_codec"] != target["audio_codec"]:
            errors.append(f"audio codec {got['audio_codec']} != {target['audio_codec']}")
        lt = (target.get("loudness_lufs") or {}).get("target") if isinstance(target.get("loudness_lufs"), dict) \
            else target.get("loudness_lufs")
        if lt is not None:
            from engine.audio import loudness
            got["lufs"] = loudness(path)
            if got["lufs"] is None or abs(got["lufs"] - lt) > LOUDNESS_TOL_LU:
                errors.append(f"integrated loudness {got['lufs']} LUFS not within {LOUDNESS_TOL_LU} LU of {lt}")
    if got["faststart"] is False:
        errors.append("moov atom after mdat (not +faststart)")
    black, freezes = _detect(path)
    black_ms = sum(b - a for a, b in black) * 1000
    if black and black_ms >= 2 * frame_ms - 0.5:
        msg = f"black frames: {len(black)} segment(s), {black_ms:.0f} ms, first at {black[0][0]:.3f}s"
        (warnings if target.get("dark_bg_ok") else errors).append(msg)
    frozen_s = sum((d if d is not None else (dur_ms / 1000 - s)) for s, d, _ in freezes)
    if dur_ms and frozen_s * 1000 >= STUCK_RATIO * dur_ms:
        errors.append(f"frozen for {frozen_s:.2f}s of {dur_ms / 1000:.2f}s: timeline not advancing")
    else:
        for s, d, _ in freezes:
            warnings.append(f"hold/frozen {s:.2f}s for {d if d is not None else dur_ms / 1000 - s:.2f}s (>= {FREEZE_MIN_S}s)")
    return {"ok": not errors, "cmd": "validate-video", "file": str(path), "sidecar": side.exists(), "got": got,
            "target": target, "black": [[round(a, 3), round(b, 3)] for a, b in black],
            "freezes": [[round(s, 3), None if d is None else round(d, 3)] for s, d, _ in freezes],
            "errors": errors, "warnings": warnings}

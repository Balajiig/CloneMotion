"""ffprobe metadata -> compact dict (pure measurement, no inference)."""
from __future__ import annotations

import json
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path

from engine.common import EXIT_MISSING_DEP, CliError


def parse_rate(rate: str | None) -> float:
    try:
        f = Fraction(rate or "0")
    except (ValueError, ZeroDivisionError):
        return 0.0
    return float(f) if f > 0 else 0.0


def require(tool: str) -> None:
    if not shutil.which(tool):
        raise CliError(f"{tool} not found", "missing_dep", EXIT_MISSING_DEP, fix="sudo apt install ffmpeg")


def probe(path: Path) -> dict:
    require("ffprobe")
    p = subprocess.run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
                       capture_output=True, text=True)
    if p.returncode != 0:
        raise CliError(f"not a readable video: {path.name} ({p.stderr.strip()[:120]})", "bad_video")
    data = json.loads(p.stdout or "{}")
    streams = data.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    if v is None:
        raise CliError(f"no video stream in {path.name}", "bad_video")
    fmt = data.get("format", {})
    fps = parse_rate(v.get("r_frame_rate"))
    avg = parse_rate(v.get("avg_frame_rate")) or fps
    dur_s = float(v.get("duration") or fmt.get("duration") or 0)
    if fps <= 0 or dur_s <= 0:
        raise CliError(f"cannot read frame rate/duration of {path.name}", "bad_video")
    nb = v.get("nb_frames")
    frames = int(nb) if nb and str(nb).isdigit() else int(round(dur_s * fps))
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(sd["rotation"])
    rot = rot or int((v.get("tags") or {}).get("rotate", 0) or 0)
    return {
        "w": int(v["width"]), "h": int(v["height"]), "fps": round(fps, 6), "fps_str": v.get("r_frame_rate"),
        "vfr": abs(fps - avg) > 0.01, "dur_ms": int(round(dur_s * 1000)), "frames": frames,
        "codec": v.get("codec_name"), "pix_fmt": v.get("pix_fmt"), "rotation": rot,
        "has_audio": any(s.get("codec_type") == "audio" for s in streams),
        "container": fmt.get("format_name"), "size": int(fmt.get("size") or path.stat().st_size),
    }

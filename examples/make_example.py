#!/usr/bin/env python3
"""Generate examples/reference.mp4: an original synthetic 9:16 reference clip for `clonemotion demo`.

10 s, 720x1280, 30 fps, 4 scenes drawn from the tables below (flat shapes + invented words, no third-party art):
  S1 0-2500      pill slides in from the left (power2.out) under "MORNING"
  S2 2500-5000   hard cut; square drops from above (power2.out) under "SHIFT"
  S3 5000-7500   400 ms crossfade centred on 5000; bar slides in from the right (power2.out) under "FLOW"
  S4 7500-10000  hard cut; "HELLO" fades in (linear), dot moves diagonally (power2.inOut)
Reuses the drawing + encoder of tests/fixtures/make_reference.py with this table, so the output is deterministic
(same code = byte-identical MP4). The generated clip is committed; rerun with --force after editing the table.

usage: make_example.py [--out DIR] [--json] [--force]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "tests" / "fixtures"))
import make_reference as mr  # noqa: E402

SCENES = [
    {"id": "S1", "t0_ms": 0, "t1_ms": 2500, "bg": "#0b1d2a", "in": "none",
     "elements": [
         {"id": "S1.title", "kind": "text", "text": "MORNING", "color": "#f5f1e8", "at": [0.5, 0.30]},
         {"id": "S1.pill", "kind": "rect", "size": [420, 110], "color": "#ffb703",
          "motion": {"type": "move", "t0": 300, "dur": 1100, "ease": "power2.out",
                     "from": [-0.35, 0.62], "to": [0.5, 0.62]}},
     ]},
    {"id": "S2", "t0_ms": 2500, "t1_ms": 5000, "bg": "#ff6b57", "in": "cut",
     "elements": [
         {"id": "S2.title", "kind": "text", "text": "SHIFT", "color": "#fffaf0", "at": [0.5, 0.28]},
         {"id": "S2.square", "kind": "rect", "size": [240, 240], "color": "#1d3557",
          "motion": {"type": "move", "t0": 2800, "dur": 1000, "ease": "power2.out",
                     "from": [0.5, -0.12], "to": [0.5, 0.64]}},
     ]},
    {"id": "S3", "t0_ms": 5000, "t1_ms": 7500, "bg": "#1f8a70", "in": "fade",
     "elements": [
         {"id": "S3.title", "kind": "text", "text": "FLOW", "color": "#fffaf0", "at": [0.5, 0.30]},
         {"id": "S3.bar", "kind": "rect", "size": [480, 96], "color": "#f4d35e",
          "motion": {"type": "move", "t0": 5400, "dur": 900, "ease": "power2.out",
                     "from": [1.4, 0.66], "to": [0.5, 0.66]}},
     ]},
    {"id": "S4", "t0_ms": 7500, "t1_ms": 10000, "bg": "#2d2a6e", "in": "cut",
     "elements": [
         {"id": "S4.title", "kind": "text", "text": "HELLO", "color": "#fffaf0", "at": [0.5, 0.40],
          "motion": {"type": "fade", "t0": 7800, "dur": 600, "ease": "linear", "from": 0.0, "to": 1.0}},
         {"id": "S4.dot", "kind": "circle", "size": [150, 150], "color": "#ff9f1c",
          "motion": {"type": "move", "t0": 8000, "dur": 1600, "ease": "power2.inOut",
                     "from": [0.2, 0.62], "to": [0.8, 0.85]}},
     ]},
]


def configure() -> None:
    """Point the fixture generator at this table (it reads module globals)."""
    mr.W, mr.H, mr.FPS, mr.DUR_MS = 720, 1280, 30, 10000
    mr.N_FRAMES = mr.FPS * mr.DUR_MS // 1000
    mr.FADE = {"t_ms": 5000, "t0_ms": 4800, "t1_ms": 5200}
    mr.FONT_SCALE, mr.FONT_THICK = 3.2, 8
    mr.SCENES = SCENES


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="make_example", description="synthetic 9:16 example reference")
    ap.add_argument("--out", default=str(HERE), help="output directory (default: examples/)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--force", action="store_true")
    try:
        args = ap.parse_args(argv)
    except SystemExit as e:
        return 0 if e.code == 0 else 2
    try:
        import cv2
        import numpy as np
    except ImportError as e:
        print(json.dumps({"ok": False, "error": {"code": "missing_dep", "msg": str(e),
                                                 "fix": "python3 -m pip install opencv-python-headless numpy"}}))
        return 3
    configure()
    video = Path(args.out) / "reference.mp4"
    cached = video.exists() and not args.force
    if not cached:
        video.parent.mkdir(parents=True, exist_ok=True)
        mr.encode(cv2, np, video)
    out = {"ok": True, "cached": cached, "video": str(video), "sha1": mr.sha1_file(video), "key": mr.params_key()}
    print(json.dumps(out, separators=(",", ":")) if args.json else out["video"])
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""clonemotion demo: the example clip + invented brand through analyse -> adapt -> preview render (no voice).

Uses only what ships in examples/ (synthetic reference, Pebblewick brand), runs the same functions as the
individual commands, and reports per-step wall time. Every step is cached, so a second run is near-instant.
"""
from __future__ import annotations

import time

from engine.common import ROOT, CliError, log

EXAMPLES = ROOT / "examples"
CLIP = EXAMPLES / "reference.mp4"
BRAND = EXAMPLES / "brands" / "pebblewick"


def run(name: str = "demo", force: bool = False) -> dict:
    from engine import brand, render, storyboard, validate
    from engine.analyzer import pipeline as pl
    if not CLIP.exists():
        raise CliError(f"example clip missing: {CLIP.relative_to(ROOT)}", "not_found",
                       fix="python3 examples/make_example.py")
    steps = [
        ("analyze", lambda: pl.analyze(str(CLIP), name, force)),
        ("brand init", lambda: brand.init(name, str(BRAND), force)),
        ("brand validate", lambda: brand.validate(name)),
        ("storyboard", lambda: storyboard.run(name, "9:16", force, None)),
        ("validate", lambda: validate.run(name)),
        ("render --preview", lambda: render.render(name, True, None, None, force, None, True)),
    ]
    t_all, timings, out = time.monotonic(), [], {}
    for label, fn in steps:
        log(f"[demo] {label}")
        t0 = time.monotonic()
        out = fn()
        timings.append({"step": label, "s": round(time.monotonic() - t0, 1)})
        if not out.get("ok", True):
            raise CliError(f"demo stopped at {label}: {out.get('errors') or out.get('error')}", "demo_failed")
    return {"ok": True, "cmd": "demo", "project": name, "reference": str(CLIP.relative_to(ROOT)),
            "brand": str(BRAND.relative_to(ROOT)), "preview": out["out"], "steps": timings,
            "total_s": round(time.monotonic() - t_all, 1),
            "next": [f"clonemotion render {name}", f"clonemotion compare {name} --video"]}

"""clonemotion generate: storyboard -> scenes/<fmt>/<B>/{scene.json, index.html} and the frame plan.

Each index.html is self-contained for file:// (no server, no fetch, no ES modules): inline base + template
CSS, inline GSAP, inline config, and one classic script bundled from the compiled TS (core + the templates the
page uses). Brand assets load by relative URL from the project's brand/ dir; font files are inlined as data URLs.
If the next transition is drawn in-page, the page also mounts the previous scene as an "under" layer.
"""
from __future__ import annotations

import base64
import functools
import hashlib
import json
import re
from pathlib import Path

from engine import motion_build as mb
from engine import project as proj
from engine.common import ROOT, CliError, read_json, write_atomic

COMPOSE_VERSION = "1"
FORMATS = {"16x9": "16:9", "9x16": "9:16", "1x1": "1:1"}
SIZES = {"16:9": (1920, 1080), "9:16": (1080, 1920), "1:1": (1080, 1080)}
PREVIEW_SIZES = {"16:9": (854, 480), "9:16": (480, 854), "1:1": (480, 480)}
IN_PAGE = {"fade", "wipe", "slide", "push", "zoom", "mask"}          # drawn as an overlapped timeline in-page
XFADE = {"dissolve": "dissolve", "other": "fade"}                     # no deterministic CSS equivalent -> ffmpeg
CORE = ("prng.js", "motion.js")
_IMPORT = re.compile(r"^import\s.*?from\s+['\"].*?['\"];\s*$", re.M)
_EXPORT_EMPTY = re.compile(r"^export\s*\{\s*\};?\s*$", re.M)
_EXPORT = re.compile(r"^export\s+(?=(async\s+)?function|const|let|class)", re.M)


def fmt_of(aspect: str) -> str:
    return {v: k for k, v in FORMATS.items()}[aspect]


def _strip(js: str) -> str:
    return _EXPORT.sub("", _EXPORT_EMPTY.sub("", _IMPORT.sub("", js)))


def bundle(templates: list[str]) -> str:
    """Concatenate compiled modules into one classic script. Core modules share one scope; each template gets its
    own closure (they all define `build`) and registers itself in window.__CM_TEMPLATES__."""
    src = mb.DIST / "engine" / "motion" / "src"
    parts = [_strip((src / f).read_text()) for f in CORE]
    for t in templates:
        js = _strip((mb.DIST / "templates" / t / "template.js").read_text())
        parts.append(f"window.__CM_TEMPLATES__ = window.__CM_TEMPLATES__ || {{}};\n"
                     f"window.__CM_TEMPLATES__[{json.dumps(t)}] = (() => {{\n{js}\nreturn {{ build }};\n}})();")
    parts.append(_strip((src / "runtime.js").read_text()))
    out = "(() => {\n'use strict';\n" + "\n".join(parts) + "\n})();\n"
    if re.search(r"^\s*(import|export)\s", out, re.M):
        raise CliError("bundle still contains import/export statements", "build_failed")
    return out


@functools.lru_cache(maxsize=32)
def _data_url(path: str, mtime_ns: int, size: int) -> str:
    """Font file -> data: URL, memoised per (path, mtime, size): every page of a render reuses one encoding."""
    mime = {".woff2": "font/woff2", ".woff": "font/woff", ".ttf": "font/ttf", ".otf": "font/otf"}
    p = Path(path)
    return f"data:{mime.get(p.suffix, 'application/octet-stream')};base64," + base64.b64encode(p.read_bytes()).decode()


def _font_urls(brand: dict, bdir: Path) -> dict:
    out = {}
    for f in brand["fonts"].values():
        for rel in f.get("files") or []:
            st = (bdir / rel).stat()
            out[rel] = _data_url(str(bdir / rel), st.st_mtime_ns, st.st_size)
    return out


# frame plan --------------------------------------------------------------------------------------------------
def frames(ms: float, fps: int) -> int:
    return int(round(ms * fps / 1000))


def plan(sb: dict, fps: int) -> dict:
    """Clips on a frame grid. start_k = start_k-1 + dur_k-1 - overlap_k. An in-page transition is rendered in the
    incoming clip (the previous clip is cut short by the overlap); an xfade one overlaps two full clips."""
    scenes = sb["scenes"]
    durs = [max(1, frames(s["duration_ms"], fps)) for s in scenes]
    clips = []
    for k, s in enumerate(scenes):
        tr = s["params"].get("transition_in") or {"type": "cut", "dur_ms": 0}
        d = frames(tr.get("dur_ms", 0), fps) if k else 0
        # leave the previous clip at least one frame of its own between its incoming and outgoing overlaps
        d = max(0, min(d, durs[k] - 1, durs[k - 1] - 1 - (clips[k - 1]["overlap_f"] if k else 0))) if k else 0
        mode = "cut" if d == 0 else "page" if tr["type"] in IN_PAGE else "xfade" if tr["type"] in XFADE else "cut"
        if mode == "cut":
            d = 0
        clips.append({"id": s["id"], "ref_scene": s.get("ref_scene"), "dur_f": durs[k], "overlap_f": d, "mode": mode,
                      "transition": tr if mode != "cut" else None})
    start = 0
    for k, c in enumerate(clips):
        if k:
            start += clips[k - 1]["dur_f"] - c["overlap_f"]
        c["start_f"] = start
        nxt = clips[k + 1] if k + 1 < len(clips) else None
        c["frames"] = c["dur_f"] - (nxt["overlap_f"] if nxt and nxt["mode"] == "page" else 0)
        if c["mode"] == "page":
            c["under"] = {"id": clips[k - 1]["id"], "offset_ms": (clips[k - 1]["dur_f"] - c["overlap_f"]) * 1000 / fps}
    total = clips[-1]["start_f"] + clips[-1]["dur_f"]
    return {"fps": fps, "frames": total, "duration_ms": round(total * 1000 / fps, 3), "clips": clips}


# pages -------------------------------------------------------------------------------------------------------
def page_config(sb: dict, k: int, aspect: str, brand: dict, base_brand: str, under_offset_ms: float | None) -> dict:
    s = sb["scenes"][k]
    keep = ("id", "template", "duration_ms", "params", "copy")
    cfg = {"aspect": aspect, "scene": {x: s[x] for x in keep}, "brand": {"fonts": brand["fonts"]},
           "base": {"brand": base_brand}}
    if under_offset_ms is not None:
        prev = sb["scenes"][k - 1]
        cfg["under"] = {"scene": {x: prev[x] for x in keep}, "offset_ms": under_offset_ms}
        cfg["transition"] = s["params"]["transition_in"]
    return cfg


def page_html(cfg: dict, brand: dict, bdir: Path, gsap: Path) -> str:
    used = list(dict.fromkeys([*([cfg["under"]["scene"]["template"]] if "under" in cfg else []), cfg["scene"]["template"]]))
    inline = {"templates": {}, "fonts": _font_urls(brand, bdir)}
    css = [(ROOT / "engine/motion/base.css").read_text()]
    for t in used:
        tdir = ROOT / "templates" / t
        inline["templates"][t] = {"meta": read_json(tdir / "template.json"), "html": (tdir / "template.html").read_text()}
        css.append((tdir / "template.css").read_text())
    data = json.dumps({**cfg, "inline": inline}, ensure_ascii=False, sort_keys=True).replace("</", "<\\/")
    return ("<!doctype html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
            f"<title>{cfg['scene']['id']} {cfg['scene']['template']}</title>\n"
            f"<!-- generated by clonemotion generate (compose v{COMPOSE_VERSION}); do not edit -->\n"
            "<style>\n" + "\n".join(css) + "</style>\n"
            "<script>\n" + gsap.read_text() + "\n</script>\n"
            f"<script>window.__CM_CONFIG__ = {data};</script>\n"
            "</head>\n<body>\n<div id=\"cm-stage\" class=\"cm-stage\"></div>\n"
            "<script>\n" + bundle(used) + "</script>\n</body>\n</html>\n")


def assets_of(cfg: dict) -> list[str]:
    out = []
    for s in [cfg["scene"], *([cfg["under"]["scene"]] if "under" in cfg else [])]:
        out += list((s["params"].get("assets") or {}).values())
    return sorted(set(out))


def load_storyboard(name: str) -> tuple[Path, dict, Path, dict]:
    from engine import brand as br
    from engine import validate
    pdir, _ = proj.load(name)
    path = pdir / "storyboard" / "storyboard.json"
    if not path.exists():
        raise CliError(f"no storyboard in {name}", "not_found", fix=f"clonemotion storyboard {name}")
    try:
        sb = read_json(path)
    except ValueError as e:
        raise CliError(f"storyboard.json is not JSON: {e}", "bad_storyboard") from e
    bdir, brand = br.load(name)
    spath = pdir / "analysis" / "motion-spec.json"
    spec = read_json(spath) if spath.exists() else None
    try:
        errs = validate.storyboard_errors(sb, brand, bdir, spec)
    except CliError:                                      # jsonschema missing: semantic checks still apply
        errs = validate.storyboard_semantic(sb, brand, bdir, spec)
    if errs:
        raise CliError(f"storyboard has {len(errs)} error(s): {errs[0]['path']} {errs[0]['msg']}", "bad_storyboard",
                       fix=f"clonemotion validate {name}")
    return pdir, sb, bdir, brand


def generate(name: str, fmt: str | None = None, force: bool = False) -> dict:
    pdir, sb, bdir, brand = load_storyboard(name)
    aspect = FORMATS[fmt] if fmt else sb["aspect"]
    fmt = fmt_of(aspect)
    built = mb.build(force)
    gsap = mb.require_gsap()
    pl = plan(sb, 30)
    outdir = pdir / "scenes" / fmt
    pages, written = [], []
    for k, c in enumerate(pl["clips"]):
        sdir = outdir / c["id"]
        rel_brand = "../../../brand/"
        cfg = page_config(sb, k, aspect, brand, rel_brand, c["under"]["offset_ms"] if c["mode"] == "page" else None)
        html = page_html(cfg, brand, bdir, gsap)
        scene = {"v": f"scene/{COMPOSE_VERSION}", "id": c["id"], "format": fmt, "ref_scene": c["ref_scene"],
                 "template": cfg["scene"]["template"], "duration_ms": cfg["scene"]["duration_ms"],
                 "transition_in": c["transition"], "mode_in": c["mode"], "under": c.get("under"),
                 "assets": assets_of(cfg), "page": "index.html",
                 "page_sha1": hashlib.sha1(html.encode()).hexdigest()}
        for fname, text in (("index.html", html), ("scene.json", json.dumps(scene, separators=(",", ":")) + "\n")):
            f = sdir / fname
            if force or not f.exists() or f.read_text() != text:
                write_atomic(f, text)
                written.append(f"{c['id']}/{fname}")
        pages.append({"id": c["id"], "page": str(sdir / "index.html"), "template": scene["template"], "mode_in": c["mode"]})
    return {"ok": True, "cmd": "generate", "project": name, "format": fmt, "dir": f"scenes/{fmt}",
            "compiled": built, "written": written, "scenes": pages,
            "duration_ms": pl["duration_ms"], "transitions": [[c["id"], c["mode"], (c["transition"] or {}).get("type", "cut")]
                                                             for c in pl["clips"]]}

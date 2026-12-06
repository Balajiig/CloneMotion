"""analyze / status / inspect: cached analysis stages driven by the project manifest.

Stage chain: metadata -> frames -> {sheets, colors}. Each key = sha1(previous key + params + analyzer version),
so a new video or new params invalidates exactly the stages that depend on it.
"""
from __future__ import annotations

import io
import os
import shutil
from pathlib import Path

from engine import project as proj
from engine.common import (ANALYZER_VERSION, EXIT_MISSING_DEP, CliError, fmt_ms, log, read_json, sha1_str,
                           video_key, write_atomic, write_json)

STAGES = ("metadata", "frames", "sheets", "colors")
PARAMS = {
    "frames": {"rate_cap": 8, "cv_w": 320, "rep_w": 960, "seg_thr": 10.0, "jpeg_q": 88},
    "sheets": {"cols": 4, "rows": 3, "max_w": 1600, "max_sheets": 3, "jpeg_q": 85},
    "colors": {"k": 5, "thumb_w": 64, "palette_k": 8, "merge_de": 12.0},
}


def stage_keys(vkey: str) -> dict:
    km = sha1_str("metadata", vkey, ANALYZER_VERSION)
    kf = sha1_str("frames", km, PARAMS["frames"], ANALYZER_VERSION)
    return {"metadata": km[:16], "frames": kf[:16],
            "sheets": sha1_str("sheets", kf, PARAMS["sheets"], ANALYZER_VERSION)[:16],
            "colors": sha1_str("colors", kf, PARAMS["colors"], ANALYZER_VERSION)[:16]}


def _cv():
    try:
        import cv2
        import numpy as np
        return cv2, np
    except ImportError as e:
        raise CliError(str(e), "missing_dep", EXIT_MISSING_DEP,
                       fix="python3 -m pip install opencv-python-headless numpy") from e


def ingest(src: Path, pdir: Path, vkey: str) -> Path:
    """Hard-link (or copy) the video into input/; no-op when the same content is already there."""
    dest = pdir / "input" / src.name
    if dest.exists():
        if dest.resolve() == src.resolve() or video_key(dest) == vkey:
            return dest
        dest.unlink()
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(src, dest)
    except OSError:
        shutil.copy2(src, dest)
    return dest


def _fresh(m: dict, pdir: Path, stage: str, key: str) -> bool:
    st = m["stages"].get(stage) or {}
    return (st.get("status") == "done" and st.get("key") == key
            and all((pdir / o).exists() for o in st.get("outputs", [])))


def _done(m: dict, pdir: Path, stage: str, key: str, outputs: list[Path]) -> None:
    m["stages"][stage] = {"status": "done", "key": key, "outputs": [str(o.relative_to(pdir)) for o in outputs]}
    proj.save(pdir, m)


def analyze(video: str, name: str | None = None, force: bool = False) -> dict:
    src = Path(video).expanduser()
    if not src.is_file():
        raise CliError(f"video not found: {video}", "not_found")
    name = name or proj.slug(src.stem)
    pdir = proj.project_dir(name)
    if not (pdir / "manifest.json").exists():
        proj.init(name)
    pdir, m = proj.load(name)
    cv2, np = _cv()
    from engine.analyzer import colors as col
    from engine.analyzer import metadata, sampling, sheets

    vkey = video_key(src)
    dest = ingest(src, pdir, vkey)
    m["input"] = {"file": str(dest.relative_to(pdir)), "vkey": vkey, "size": dest.stat().st_size}
    keys = stage_keys(vkey)
    cache = pdir / "cache" / vkey
    an = pdir / "analysis"
    computed, cached = [], []
    run = lambda s: force or not _fresh(m, pdir, s, keys[s])

    def fail(stage: str, e: Exception):
        m["stages"][stage] = {"status": "failed", "error": str(e)[:500]}
        proj.save(pdir, m)

    # metadata ---------------------------------------------------------------------------------------------
    probe_path = cache / "probe.json"
    if run("metadata"):
        log(f"[metadata] ffprobe {dest.name}")
        try:
            meta = metadata.probe(dest)
        except CliError as e:
            fail("metadata", e)
            raise
        write_json(probe_path, meta)
        _done(m, pdir, "metadata", keys["metadata"], [probe_path])
        computed.append("metadata")
    else:
        meta = read_json(probe_path)
        cached.append("metadata")

    # frames (samples + coarse segments + representative JPEGs + meta.json) --------------------------------
    pf = PARAMS["frames"]
    npz = cache / f"samples-{keys['frames']}.npz"
    if run("frames"):
        idx, rate = sampling.schedule(meta["fps"], meta["frames"], pf["rate_cap"])
        log(f"[frames] sampling {len(idx)} frames at {rate:g} fps, {pf['cv_w']} px")
        samples = sampling.decode_samples(dest, idx, meta["w"], meta["h"], pf["cv_w"])
        idx = idx[:len(samples)]
        t_ms = [sampling.frame_ms(i, meta["fps"]) for i in idx]
        d = sampling.diffs(samples)
        segs = sampling.segments(t_ms, d, meta["dur_ms"], pf["seg_thr"])
        buf = io.BytesIO()
        np.savez_compressed(buf, samples=samples, idx=np.array(idx), t_ms=np.array(t_ms), diff=d)
        for old in cache.glob("samples-*.npz"):
            old.unlink()
        write_atomic(npz, buf.getvalue())
        fdir = an / "frames"
        fdir.mkdir(parents=True, exist_ok=True)
        for old in fdir.glob("*.jpg"):
            old.unlink()
        frame_paths = []
        for s in segs:
            i = idx[s["rep"]]
            img = sampling.grab_frame(dest, i, meta["fps"], meta["w"], meta["h"], pf["rep_w"])
            p = fdir / f"{s['id']}_{t_ms[s['rep']]:06d}ms.jpg"
            write_atomic(p, cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, pf["jpeg_q"]])[1].tobytes())
            s["rep_ms"], s["rep_frame"], s["file"] = t_ms[s["rep"]], i, str(p.relative_to(pdir))
            del s["rep"]
            frame_paths.append(p)
        meta_out = {"v": "meta/1", "vkey": vkey, "file": m["input"]["file"], **meta,
                    "analysis": {"rate": rate, "w": samples.shape[2], "h": samples.shape[1], "n": len(idx),
                                 "seg_thr": pf["seg_thr"], "src": "measured"},
                    "samples_ms": t_ms,
                    "segments": segs, "segments_note": "coarse (sample-level); precise scenes come from `scenes`"}
        write_json(an / "meta.json", meta_out)
        _done(m, pdir, "frames", keys["frames"], [npz, an / "meta.json", *frame_paths])
        computed.append("frames")
    else:
        cached.append("frames")
    meta_out = read_json(an / "meta.json")
    lazy = {}

    def samples_data():
        if not lazy:
            with np.load(npz) as z:
                lazy.update(samples=z["samples"], t_ms=z["t_ms"].tolist())
        return lazy["samples"], lazy["t_ms"]

    def seg_of(t: int) -> str:
        return next((s["id"] for s in reversed(meta_out["segments"]) if t >= s["t0_ms"]), "S1")

    # sheets -----------------------------------------------------------------------------------------------
    ps = PARAMS["sheets"]
    if run("sheets"):
        samples, t_ms = samples_data()
        picks = sheets.pick(len(samples), ps["cols"] * ps["rows"] * ps["max_sheets"])
        log(f"[sheets] {len(picks)} tiles")
        paths = sheets.render(samples, picks, [sheets.label(t_ms[k], seg_of(t_ms[k])) for k in picks],
                              an / "sheets", ps["jpeg_q"])
        _done(m, pdir, "sheets", keys["sheets"], paths)
        computed.append("sheets")
    else:
        cached.append("sheets")

    # colors -----------------------------------------------------------------------------------------------
    pc = PARAMS["colors"]
    if run("colors"):
        samples, t_ms = samples_data()
        log(f"[colors] k-means k={pc['k']} on {len(samples)} thumbnails")
        per = [col.sample_colors(img, pc["k"], pc["thumb_w"]) for img in samples]
        glob = col.global_palette(per, pc["palette_k"], pc["merge_de"])
        r = lambda v: [round(x, 1) for x in v]
        palette = {"v": "palette/1", "space": "Lab", "k": pc["k"], "src": "measured",
                   "global": [{"hex": col.lab_to_hex(c), "share": round(s, 4), "lab": r(c)} for c, s in glob],
                   "samples": [{"t": t, "c": [[col.lab_to_hex(c), round(s, 3)] for c, s in cols]}
                               for t, cols in zip(t_ms, per)]}
        write_json(an / "palette.json", palette)
        _done(m, pdir, "colors", keys["colors"], [an / "palette.json"])
        computed.append("colors")
    else:
        cached.append("colors")

    proj.save(pdir, m)
    pal = read_json(an / "palette.json")
    return {"ok": True, "cmd": "analyze", "project": name, "vkey": vkey, "computed": computed, "cached": cached,
            "segments": len(meta_out["segments"]), "palette": [p["hex"] for p in pal["global"][:6]],
            "sheets": m["stages"]["sheets"]["outputs"], "frames": len(meta_out["segments"]),
            "meta": "analysis/meta.json"}


def status(name: str) -> dict:
    pdir, m = proj.load(name)
    inp = m.get("input")
    path = pdir / inp["file"] if inp else None
    live = video_key(path) if path and path.exists() else None
    keys = stage_keys(live) if live else {}
    rows = []
    for s in STAGES:
        st = m["stages"].get(s) or {}
        if not live or st.get("status") != "done" or not all((pdir / o).exists() for o in st.get("outputs", [])):
            state = "failed" if st.get("status") == "failed" else "missing"
        elif st.get("key") != keys[s]:
            state = "stale"
        else:
            state = "done"
        rows.append({"stage": s, "status": state, "key": st.get("key", "")})
    return {"ok": True, "cmd": "status", "project": name,
            "input": inp["file"] if inp else None, "input_present": bool(live),
            "input_changed": bool(live and inp and live != inp["vkey"]), "stages": rows}


def inspect(name: str, scene: str | None = None) -> dict:
    pdir, m = proj.load(name)
    st = {r["stage"]: r["status"] for r in status(name)["stages"]}
    out = {"ok": True, "cmd": "inspect", "project": name, "stages": st}
    mp, pp = pdir / "analysis" / "meta.json", pdir / "analysis" / "palette.json"
    if not mp.exists():
        out["hint"] = f"run: clonemotion analyze <video> --project {name}"
        return out
    meta = read_json(mp)
    segs = meta["segments"]
    pal = read_json(pp) if pp.exists() else None
    if scene:
        seg = next((s for s in segs if s["id"] == scene), None)
        if seg is None:
            raise CliError(f"no segment {scene} (have {', '.join(s['id'] for s in segs)})", "not_found")
        out["segment"] = seg
        if pal:
            hist = {}
            inside = [p for p in pal["samples"] if seg["t0_ms"] <= p["t"] < seg["t1_ms"]]
            for p in inside:
                for hx, s in p["c"]:
                    hist[hx] = hist.get(hx, 0) + s / max(1, len(inside))
            out["colors"] = [[h, round(s, 3)] for h, s in sorted(hist.items(), key=lambda x: -x[1])[:5]]
        return out
    out.update({
        "input": meta["file"], "vkey": meta["vkey"][:12],
        "video": {k: meta[k] for k in ("w", "h", "fps", "dur_ms", "frames", "codec", "has_audio", "vfr")},
        "sampling": {k: meta["analysis"][k] for k in ("rate", "n", "w", "h")},
        "segments": [[s["id"], s["t0_ms"], s["t1_ms"], s["in"]] for s in segs],
        "palette": [[p["hex"], p["share"]] for p in pal["global"]] if pal else None,
        "sheets": (m["stages"].get("sheets") or {}).get("outputs", []),
        "frames": [s["file"] for s in segs],
    })
    return out


def human(summary: dict) -> str:
    """Short text rendering of a summary for non --json use."""
    c = summary["cmd"]
    if c == "status":
        lines = [f"project {summary['project']}  input {summary['input'] or '-'}"
                 + ("  (input changed since last analyze)" if summary["input_changed"] else "")]
        lines += [f"  {r['stage']:<9} {r['status']:<8} {r['key']}" for r in summary["stages"]]
        return "\n".join(lines)
    if c == "analyze":
        return (f"analyzed {summary['project']}: computed {summary['computed'] or 'nothing'}, "
                f"cached {summary['cached'] or 'nothing'}\n  segments {summary['segments']}  "
                f"palette {' '.join(summary['palette'])}\n  sheets " + " ".join(summary["sheets"]))
    if c == "inspect":
        if "segment" in summary:
            s = summary["segment"]
            return (f"{s['id']} {fmt_ms(s['t0_ms'])}-{fmt_ms(s['t1_ms'])} in={s['in']} rep={s['file']}\n"
                    f"  colors {summary.get('colors')}")
        if "video" not in summary:
            return f"{summary['project']}: {summary['stages']}  {summary.get('hint', '')}"
        v = summary["video"]
        lines = [f"{summary['project']}  {summary['input']}  {v['w']}x{v['h']} @{v['fps']:g} "
                 f"{fmt_ms(v['dur_ms'])}  audio={v['has_audio']}",
                 "segments " + "  ".join(f"{i} {fmt_ms(a)}-{fmt_ms(b)} ({t})" for i, a, b, t in summary["segments"]),
                 "palette  " + " ".join(f"{h}:{s:.2f}" for h, s in (summary["palette"] or [])),
                 "sheets   " + " ".join(summary["sheets"]),
                 "stages   " + " ".join(f"{k}={v}" for k, v in summary["stages"].items())]
        return "\n".join(lines)
    return str(summary)

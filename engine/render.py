"""clonemotion render: one Chromium page per clip, seek(t) -> screenshot -> ffmpeg image2pipe -> H.264 clip,
cached per clip by render key, then concatenated (stream copy, or a filter graph when xfade is needed).

Render key = sha1(page html + bytes of referenced brand assets + frames/fps/size/quality + RENDER_VERSION).
The page html already contains the scene, the under scene + transition, template code/CSS, GSAP and the brand
fonts/colours, so any change to those re-renders exactly the clips that show them.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import time
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path

from engine import compose
from engine.brand import luminance
from engine.common import EXIT_MISSING_DEP, CliError, log, read_json, write_atomic, write_json

RENDER_VERSION = "1"
ENC = {False: {"fps": 30, "crf": 18, "preset": "medium", "shot": "png"},
       True: {"fps": 15, "crf": 23, "preset": "veryfast", "shot": "jpeg"}}


def _deps() -> None:
    if not shutil.which("ffmpeg"):
        raise CliError("ffmpeg not found", "missing_dep", EXIT_MISSING_DEP, fix="sudo apt install ffmpeg")
    try:
        import playwright.sync_api  # noqa: F401
    except ImportError as e:
        raise CliError("playwright (python) not installed", "missing_dep", EXIT_MISSING_DEP,
                       fix="python3 -m pip install playwright && python3 -m playwright install chromium") from e


def workers(n_jobs: int) -> int:
    return max(1, min(n_jobs, max(2, min(4, (os.cpu_count() or 2) // 2))))


def clip_key(page: Path, bdir: Path, assets: list[str], frames: int, fps: int, size: tuple, preview: bool) -> str:
    h = hashlib.sha1(page.read_bytes())
    for rel in assets:
        h.update(rel.encode() + b"\0" + hashlib.sha1((bdir / rel).read_bytes()).digest())
    h.update(json.dumps([frames, fps, list(size), preview, ENC[preview], RENDER_VERSION]).encode())
    return h.hexdigest()


def ffmpeg_encode_cmd(out: Path, fps: int, preview: bool) -> list[str]:
    e = ENC[preview]
    return ["ffmpeg", "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(fps),
            "-c:v", "png" if e["shot"] == "png" else "mjpeg", "-i", "-",
            "-c:v", "libx264", "-preset", e["preset"], "-crf", str(e["crf"]), "-pix_fmt", "yuv420p",
            "-r", str(fps), "-movflags", "+faststart", "-an", str(out)]


# Deterministic capture: no GPU, no async image decode (checker imaging), no partial raster, every compositor stage
# finished before a frame is drawn, fixed colour profile and text rendering.
CHROMIUM_ARGS = ["--disable-gpu", "--disable-checker-imaging", "--disable-partial-raster",
                 "--run-all-compositor-stages-before-draw", "--disable-threaded-animation", "--disable-lcd-text",
                 "--force-color-profile=srgb", "--font-render-hinting=none", "--hide-scrollbars"]


def launch(pw):
    return pw.chromium.launch(args=CHROMIUM_ARGS)


def open_page(browser, page_path: Path, size: tuple, scale: tuple | None):
    page = browser.new_page(viewport={"width": size[0], "height": size[1]})
    if scale:
        page.add_init_script(f"window.__CM_SCALE__ = [{scale[0]}, {scale[1]}];")
    page.goto(page_path.as_uri())
    page.wait_for_function("window.__cm && (window.__cm.ready || window.__cm.error)", timeout=30000)
    err = page.evaluate("window.__cm.error || null")
    if err:
        raise RuntimeError(f"{page_path.parent.name}: scene failed to load: {err}")
    return page


def shot(page, t_ms: float, kind: str) -> bytes:
    page.evaluate("(t) => window.__cm.seek(t)", t_ms)
    return page.screenshot(type=kind, quality=90) if kind == "jpeg" else page.screenshot(type="png")


def render_clip(job: dict) -> dict:
    """Worker (separate process): own Chromium, frames 0..n-1 of one clip -> ffmpeg -> clip mp4."""
    from playwright.sync_api import sync_playwright
    t0 = time.monotonic()
    out, tmp = Path(job["out"]), Path(job["out"] + ".tmp.mp4")
    kind, fps = ENC[job["preview"]]["shot"], job["fps"]
    ff = subprocess.Popen(ffmpeg_encode_cmd(tmp, fps, job["preview"]), stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        with sync_playwright() as p:
            browser = launch(p)
            try:
                page = open_page(browser, Path(job["page"]), tuple(job["size"]), job.get("scale"))
                for i in range(job["frames"]):
                    ff.stdin.write(shot(page, i * 1000 / fps, kind))
            finally:
                browser.close()
        ff.stdin.close()
        err = ff.stderr.read().decode(errors="replace")
        if ff.wait() != 0:
            raise RuntimeError(f"ffmpeg failed for {job['id']}: {err[-300:]}")
    except BaseException:
        ff.kill()
        tmp.unlink(missing_ok=True)
        raise
    os.replace(tmp, out)
    return {"id": job["id"], "frames": job["frames"], "secs": round(time.monotonic() - t0, 1)}


def _concat(clips: list[dict], files: list[Path], out: Path, fps: int, preview: bool, tmpdir: Path) -> str:
    tmp = out.with_suffix(".tmp.mp4")
    if all(c["mode"] != "xfade" for c in clips):
        lst = tmpdir / "concat.txt"
        write_atomic(lst, "".join(f"file '{f.resolve()}'\n" for f in files))
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy",
               "-movflags", "+faststart", "-an", str(tmp)]
        how = "copy"
    else:
        e = ENC[preview]
        parts = [f"[{i}:v]settb=AVTB,setpts=PTS-STARTPTS[v{i}]" for i in range(len(files))]   # no fps=: it pads a frame
        cur, length = "v0", clips[0]["frames"]
        for i in range(1, len(files)):
            c, nxt = clips[i], f"s{i}"
            if c["mode"] == "xfade":
                off = (length - c["overlap_f"]) / fps
                parts.append(f"[{cur}][v{i}]xfade=transition={compose.XFADE[c['transition']['type']]}:"
                             f"duration={c['overlap_f'] / fps:.6f}:offset={off:.6f}[{nxt}]")
                length += c["frames"] - c["overlap_f"]
            else:
                parts.append(f"[{cur}][v{i}]concat=n=2:v=1:a=0[{nxt}]")
                length += c["frames"]
            cur = nxt
        cmd = ["ffmpeg", "-y", "-loglevel", "error", *sum((["-i", str(f)] for f in files), []),
               "-filter_complex", ";".join(parts), "-map", f"[{cur}]", "-c:v", "libx264", "-preset", e["preset"],
               "-crf", str(e["crf"]), "-pix_fmt", "yuv420p", "-r", str(fps), "-movflags", "+faststart", "-an", str(tmp)]
        how = "xfade"
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise CliError(f"concat failed: {p.stderr.strip()[-300:]}", "ffmpeg_failed")
    os.replace(tmp, out)
    return how


def _select(sb: dict, scenes: str | None) -> set[str] | None:
    if not scenes:
        return None
    want, ids = set(), {s["id"] for s in sb["scenes"]}
    for tok in (t.strip() for t in scenes.split(",") if t.strip()):
        hit = {s["id"] for s in sb["scenes"] if s["id"] == tok or s.get("ref_scene") == tok}
        if not hit:
            raise CliError(f"--scenes: {tok} matches no storyboard scene ({', '.join(sorted(ids))} or their ref S ids)",
                           "usage", 2)
        want |= hit
    return want


def render(name: str, preview: bool = False, fmt: str | None = None, scenes: str | None = None,
           force: bool = False) -> dict:
    if fmt and fmt not in compose.FORMATS:
        raise CliError(f"--format must be one of {', '.join(compose.FORMATS)}", "usage", 2)
    _deps()
    gen = compose.generate(name, fmt)
    pdir, sb, bdir, brand = compose.load_storyboard(name)
    fmt = gen["format"]
    aspect = compose.FORMATS[fmt]
    e = ENC[preview]
    fps = e["fps"]
    size = compose.PREVIEW_SIZES[aspect] if preview else compose.SIZES[aspect]
    native = compose.SIZES[aspect]
    scale = (size[0] / native[0], size[1] / native[1]) if preview else None
    pl = compose.plan(sb, fps)
    want = _select(sb, scenes)
    rdir = pdir / "render" / (fmt + ("-preview" if preview else ""))
    cdir = rdir / "clips"
    cdir.mkdir(parents=True, exist_ok=True)
    state_path = rdir / "render.json"
    state = read_json(state_path) if state_path.exists() else {"clips": {}}
    jobs, cached, missing, files = [], [], [], []
    for c in pl["clips"]:
        page = pdir / "scenes" / fmt / c["id"] / "index.html"
        meta = read_json(page.parent / "scene.json")
        key = clip_key(page, bdir, meta["assets"], c["frames"], fps, size, preview)
        out = cdir / f"{c['id']}.{key[:12]}.mp4"
        files.append(out)
        c["key"] = key
        if not force and out.exists() and state["clips"].get(c["id"], {}).get("key") == key:
            cached.append(c["id"])
        elif want is None or c["id"] in want:
            jobs.append({"id": c["id"], "page": str(page), "out": str(out), "frames": c["frames"], "fps": fps,
                         "size": list(size), "scale": list(scale) if scale else None, "preview": preview})
        else:
            missing.append(c["id"])
    done = []
    if jobs:
        n = workers(len(jobs))
        log(f"render {name} {fmt}{' preview' if preview else ''}: {len(jobs)} clip(s), {n} worker(s), "
            f"{sum(j['frames'] for j in jobs)} frames")
        try:
            with ProcessPoolExecutor(max_workers=n, mp_context=get_context("spawn")) as ex:
                for r in ex.map(render_clip, jobs):
                    log(f"  {r['id']}: {r['frames']} frames in {r['secs']} s")
                    done.append(r)
        except Exception as e:          # worker errors (page load, ffmpeg) -> exit 1 with the cause
            write_json(state_path, state)
            raise CliError(f"render failed: {str(e).splitlines()[0][:300]}", "render_failed",
                           fix=f"open scenes/{fmt}/<B>/index.html in Chromium to debug; rerun keeps finished clips") from e
        for j in jobs:
            for old in cdir.glob(f"{j['id']}.*.mp4"):
                if old.name != Path(j["out"]).name:
                    old.unlink()
    for c in pl["clips"]:
        if c["id"] not in missing:
            state["clips"][c["id"]] = {"key": c["key"], "file": f"clips/{c['id']}.{c['key'][:12]}.mp4", "frames": c["frames"]}
    out = rdir / f"{name}_{fmt}{'_preview' if preview else ''}.mp4"
    summary = {"ok": True, "cmd": "render", "project": name, "format": fmt, "preview": preview, "fps": fps,
               "size": list(size), "rendered": [r["id"] for r in done], "cached": cached, "missing": missing,
               "frames": pl["frames"], "duration_ms": pl["duration_ms"], "workers": workers(len(jobs)) if jobs else 0}
    if missing:
        write_json(state_path, state)
        summary.update(out=None, note=f"partial render: clips {', '.join(missing)} not rendered yet; run without --scenes")
        return summary
    concat_key = hashlib.sha1(json.dumps([[c["key"], c["mode"], c["overlap_f"]] for c in pl["clips"]]).encode()).hexdigest()
    if force or not out.exists() or state.get("out_key") != concat_key or done:
        how = _concat(pl["clips"], files, out, fps, preview, rdir)
        concatenated = True
    else:
        how, concatenated = state.get("concat", "copy"), False
    state.update(out_key=concat_key, concat=how)
    write_json(state_path, state)
    bgs = {s["params"]["colors"]["bg"] for s in sb["scenes"]}
    sidecar = {"v": f"render/{RENDER_VERSION}", "project": name, "format": fmt, "preview": preview, "w": size[0],
               "h": size[1], "fps": fps, "frames": pl["frames"], "duration_ms": pl["duration_ms"], "codec": "h264",
               "pix_fmt": "yuv420p", "audio": False, "dark_bg_ok": any(luminance(b) < 0.01 for b in bgs),
               "clips": [[c["id"], c["start_f"], c["frames"], c["mode"]] for c in pl["clips"]]}
    write_json(out.with_suffix(".json"), sidecar)
    summary.update(out=str(out.relative_to(pdir)), path=str(out), concat=how, concatenated=concatenated,
                   transitions=[[c["id"], c["mode"], (c["transition"] or {}).get("type", "cut")] for c in pl["clips"]])
    return summary

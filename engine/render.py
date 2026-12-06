"""clonemotion render: clips -> frame-range parts rendered in parallel Chromium pages (seek(t) -> CDP screenshot ->
ffmpeg image2pipe), cached by key, then joined by stream copy and (optionally) muxed with the narration mix.

Clip key = sha1(page html + bytes of referenced brand assets + frames/fps/size/quality + RENDER_VERSION). The page
already contains the scene, the under scene + transition, template code/CSS, GSAP and the brand fonts/colours.
Each clip is cut into fixed CHUNK-frame parts (keys derive from the clip key, so they do not depend on the worker
count) and xfade boundaries get their own short tail/head parts plus an xfade part. The final join is therefore
always `-c copy`: unchanged scenes are never re-encoded.
"""
from __future__ import annotations

import atexit
import base64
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

RENDER_VERSION = "2"
CHUNK = 90                                   # frames per part (3 s final, 6 s preview)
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
    """CM_WORKERS, else 2-4 by CPU count (one Chromium + one x264 per worker), never more than the jobs."""
    env = os.environ.get("CM_WORKERS", "")
    cap = int(env) if env.isdigit() and int(env) > 0 else max(2, min(4, (os.cpu_count() or 2) - 1))
    return max(1, min(n_jobs, cap))


def clip_key(page: Path, bdir: Path, assets: list[str], frames: int, fps: int, size: tuple, preview: bool) -> str:
    h = hashlib.sha1(page.read_bytes())
    for rel in assets:
        h.update(rel.encode() + b"\0" + hashlib.sha1((bdir / rel).read_bytes()).digest())
    h.update(json.dumps([frames, fps, list(size), preview, ENC[preview], RENDER_VERSION]).encode())
    return h.hexdigest()


def _k(*parts) -> str:
    return hashlib.sha1(json.dumps(parts).encode()).hexdigest()[:12]


def parts(pl: dict, keys: dict[str, str], chunk: int = CHUNK) -> tuple[list[dict], list[dict], list[str]]:
    """Frame-range parts per clip, xfade parts, and the output order (file names).
    A clip with an incoming xfade owns a head part [0, d); with an outgoing xfade a tail part [n-d, n); the body
    in between is chunked at multiples of `chunk`. Output: body parts, with xfade(tail_k-1, head_k) before body_k."""
    clips, frame_parts, xfades, order = pl["clips"], [], [], []
    for k, c in enumerate(clips):
        n, ck = c["frames"], keys[c["id"]]
        head = c["overlap_f"] if c["mode"] == "xfade" else 0
        nxt = clips[k + 1] if k + 1 < len(clips) else None
        tail = nxt["overlap_f"] if nxt and nxt["mode"] == "xfade" else 0
        name = lambda a, b: f"{c['id']}.{ck[:12]}.{a:04d}-{b:04d}.mp4"
        if head:
            frame_parts.append({"clip": c["id"], "a": 0, "b": head, "file": name(0, head), "role": "head"})
            prev = clips[k - 1]
            tail_file = f"{prev['id']}.{keys[prev['id']][:12]}.{prev['frames'] - head:04d}-{prev['frames']:04d}.mp4"
            x = {"clip": c["id"], "tail": tail_file, "head": name(0, head), "frames": head,
                 "type": compose.XFADE[c["transition"]["type"]],
                 "file": f"{c['id']}.xfade.{_k(tail_file, name(0, head), c['transition']['type'], head)}.mp4"}
            xfades.append(x)
            order.append(x["file"])
        a = head
        while a < n - tail:
            b = min(n - tail, (a // chunk + 1) * chunk)
            frame_parts.append({"clip": c["id"], "a": a, "b": b, "file": name(a, b), "role": "body"})
            order.append(name(a, b))
            a = b
        if tail:
            frame_parts.append({"clip": c["id"], "a": n - tail, "b": n, "file": name(n - tail, n), "role": "tail"})
    return frame_parts, xfades, order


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


class Shooter:
    """seek(t) then a CDP viewport capture. optimizeForSpeed only lowers PNG compression effort: the decoded
    pixels are identical to page.screenshot (checked in tests), at about half the cost per 1080p frame."""

    def __init__(self, page, kind: str):
        self.page, self.kind = page, kind
        self.cdp = page.context.new_cdp_session(page)
        self.opts = {"format": kind, "optimizeForSpeed": True, **({"quality": 90} if kind == "jpeg" else {})}

    def __call__(self, t_ms: float) -> bytes:
        self.page.evaluate("(t) => window.__cm.seek(t)", t_ms)
        return base64.b64decode(self.cdp.send("Page.captureScreenshot", self.opts)["data"])


def shot(page, t_ms: float, kind: str) -> bytes:
    """Reference capture path (Playwright screenshot); the renderer uses Shooter."""
    page.evaluate("(t) => window.__cm.seek(t)", t_ms)
    return page.screenshot(type=kind, quality=90) if kind == "jpeg" else page.screenshot(type="png")


_PW = _BROWSER = None


def _shutdown() -> None:
    global _PW, _BROWSER
    try:
        if _BROWSER is not None:
            _BROWSER.close()
        if _PW is not None:
            _PW.stop()
    finally:
        _PW = _BROWSER = None


def _browser():
    """One Chromium per worker process, reused for every part that worker renders."""
    global _PW, _BROWSER
    if _BROWSER is None:
        from playwright.sync_api import sync_playwright
        _PW = sync_playwright().start()
        _BROWSER = launch(_PW)
        atexit.register(_shutdown)
    return _BROWSER


def render_part(job: dict) -> dict:
    """Worker: frames [a, b) of one clip page -> ffmpeg -> part mp4 (written atomically)."""
    t0 = time.monotonic()
    out, tmp = Path(job["out"]), Path(job["out"] + ".tmp.mp4")
    kind, fps = ENC[job["preview"]]["shot"], job["fps"]
    ff = subprocess.Popen(ffmpeg_encode_cmd(tmp, fps, job["preview"]), stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    page = None
    try:
        page = open_page(_browser(), Path(job["page"]), tuple(job["size"]), job.get("scale"))
        snap = Shooter(page, kind)
        for i in range(job["a"], job["b"]):
            ff.stdin.write(snap(i * 1000 / fps))
        ff.stdin.close()
        err = ff.stderr.read().decode(errors="replace")
        if ff.wait() != 0:
            raise RuntimeError(f"ffmpeg failed for {job['id']}: {err[-300:]}")
    except BaseException:
        ff.kill()
        tmp.unlink(missing_ok=True)
        raise
    finally:
        if page is not None:
            page.close()
    os.replace(tmp, out)
    return {"id": job["id"], "a": job["a"], "b": job["b"], "secs": round(time.monotonic() - t0, 1)}


def _ffmpeg(cmd: list[str], tmp: Path, out: Path, what: str) -> None:
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise CliError(f"{what} failed: {p.stderr.strip()[-300:]}", "ffmpeg_failed")
    os.replace(tmp, out)


def _xfade(x: dict, cdir: Path, fps: int, preview: bool) -> None:
    """Only the overlap frames are re-encoded: xfade(tail of clip k-1, head of clip k) -> d frames."""
    e, out = ENC[preview], cdir / x["file"]
    tmp = out.with_suffix(".tmp.mp4")
    graph = (f"[0:v]settb=AVTB,setpts=PTS-STARTPTS[a];[1:v]settb=AVTB,setpts=PTS-STARTPTS[b];"
             f"[a][b]xfade=transition={x['type']}:duration={x['frames'] / fps:.6f}:offset=0[v]")
    _ffmpeg(["ffmpeg", "-y", "-loglevel", "error", "-i", str(cdir / x["tail"]), "-i", str(cdir / x["head"]),
             "-filter_complex", graph, "-map", "[v]", "-frames:v", str(x["frames"]), "-c:v", "libx264",
             "-preset", e["preset"], "-crf", str(e["crf"]), "-pix_fmt", "yuv420p", "-r", str(fps),
             "-movflags", "+faststart", "-an", str(tmp)], tmp, out, f"xfade {x['clip']}")


def _join(files: list[Path], out: Path, tmpdir: Path) -> None:
    lst = tmpdir / "concat.txt"
    write_atomic(lst, "".join(f"file '{f.resolve()}'\n" for f in files))
    tmp = out.with_suffix(".tmp.mp4")
    _ffmpeg(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy",
             "-movflags", "+faststart", "-an", str(tmp)], tmp, out, "concat")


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


def _publish(video: Path, out: Path) -> None:
    """Silent output = the joined video itself (hard link when possible)."""
    tmp = out.with_suffix(".tmp.mp4")
    tmp.unlink(missing_ok=True)
    try:
        os.link(video, tmp)
    except OSError:
        shutil.copyfile(video, tmp)
    os.replace(tmp, out)


def render(name: str, preview: bool = False, fmt: str | None = None, scenes: str | None = None,
           force: bool = False, music: str | None = None, silent: bool = False) -> dict:
    from engine import audio
    if fmt and fmt not in compose.FORMATS:
        raise CliError(f"--format must be one of {', '.join(compose.FORMATS)}", "usage", 2)
    _deps()
    gen = compose.generate(name, fmt)
    pdir, sb, bdir, brand = compose.load_storyboard(name)
    if music:
        audio.set_music(pdir, music)
    fmt = gen["format"]
    aspect = compose.FORMATS[fmt]
    fps = ENC[preview]["fps"]
    size = compose.PREVIEW_SIZES[aspect] if preview else compose.SIZES[aspect]
    native = compose.SIZES[aspect]
    scale = (size[0] / native[0], size[1] / native[1]) if preview else None
    pl = compose.plan(sb, fps)
    want = _select(sb, scenes)
    rdir = pdir / "render" / (fmt + ("-preview" if preview else ""))
    cdir = rdir / "clips"
    cdir.mkdir(parents=True, exist_ok=True)
    keys, pages = {}, {}
    for c in pl["clips"]:
        page = pdir / "scenes" / fmt / c["id"] / "index.html"
        meta = read_json(page.parent / "scene.json")
        keys[c["id"]] = clip_key(page, bdir, meta["assets"], c["frames"], fps, size, preview)
        pages[c["id"]] = page
    fparts, xfades, order = parts(pl, keys)
    redo = lambda cid, f: (force and (want is None or cid in want)) or not (cdir / f).exists()
    stale = {p["clip"] for p in fparts if redo(p["clip"], p["file"])} | {x["clip"] for x in xfades if redo(x["clip"], x["file"])}
    todo = stale if want is None else stale & want
    missing = sorted(stale - todo, key=lambda i: int(i[1:]))
    jobs = [{"id": p["clip"], "page": str(pages[p["clip"]]), "out": str(cdir / p["file"]), "a": p["a"], "b": p["b"],
             "fps": fps, "size": list(size), "scale": list(scale) if scale else None, "preview": preview}
            for p in fparts if p["clip"] in todo and redo(p["clip"], p["file"])]
    jobs.sort(key=lambda j: j["a"] - j["b"])                   # longest parts first keeps workers busy
    n_workers = workers(len(jobs)) if jobs else 0
    t_render = time.monotonic()
    if jobs:
        log(f"render {name} {fmt}{' preview' if preview else ''}: {len(todo)} clip(s) in {len(jobs)} part(s), "
            f"{n_workers} worker(s), {sum(j['b'] - j['a'] for j in jobs)} frames")
        try:
            with ProcessPoolExecutor(max_workers=n_workers, mp_context=get_context("spawn")) as ex:
                for r in ex.map(render_part, jobs):
                    log(f"  {r['id']} [{r['a']}, {r['b']}): {r['secs']} s")
        except Exception as e:          # worker errors (page load, ffmpeg) -> exit 1 with the cause
            raise CliError(f"render failed: {str(e).splitlines()[0][:300]}", "render_failed",
                           fix=f"open scenes/{fmt}/<B>/index.html in Chromium to debug; rerun keeps finished parts") from e
    for x in xfades:
        if x["clip"] in todo and redo(x["clip"], x["file"]):
            if not (cdir / x["tail"]).exists():          # the previous clip was not rendered (--scenes)
                missing.append(x["clip"])
                continue
            _xfade(x, cdir, fps, preview)
    render_s = round(time.monotonic() - t_render, 1)
    keep = {p["file"] for p in fparts} | {x["file"] for x in xfades}
    for cid in {c["id"] for c in pl["clips"]} - set(missing):     # drop superseded parts of complete clips
        for old in cdir.glob(f"{cid}.*.mp4"):
            if old.name not in keep:
                old.unlink()
    rendered = sorted(todo, key=lambda i: int(i[1:]))
    summary = {"ok": True, "cmd": "render", "project": name, "format": fmt, "preview": preview, "fps": fps,
               "size": list(size), "rendered": rendered, "parts": len(jobs),
               "cached": [c["id"] for c in pl["clips"] if c["id"] not in stale], "missing": missing,
               "frames": pl["frames"], "duration_ms": pl["duration_ms"], "workers": n_workers, "render_s": render_s}
    if missing:
        summary.update(out=None, note=f"partial render: clips {', '.join(missing)} not rendered yet; run without --scenes")
        return summary
    state_path = rdir / "render.json"
    state = read_json(state_path) if state_path.exists() else {}
    video = rdir / "video.mp4"
    join_key = _k(order)
    joined = force or not video.exists() or state.get("join_key") != join_key
    if joined:
        _join([cdir / f for f in order], video, rdir)
    out = rdir / f"{name}_{fmt}{'_preview' if preview else ''}.mp4"
    mix = None if silent else audio.mix(pdir, sb, pl, rdir, force)
    out_key = _k(join_key, mix["key"] if mix else None)
    published = force or not out.exists() or state.get("out_key") != out_key
    if published:
        if mix:
            audio.mux(video, Path(mix["file"]), out)
        else:
            _publish(video, out)
    write_json(state_path, {"join_key": join_key, "out_key": out_key, "keys": keys, "order": order})
    bgs = {s["params"]["colors"]["bg"] for s in sb["scenes"]}
    sidecar = {"v": f"render/{RENDER_VERSION}", "project": name, "format": fmt, "preview": preview, "w": size[0],
               "h": size[1], "fps": fps, "frames": pl["frames"], "duration_ms": pl["duration_ms"], "codec": "h264",
               "pix_fmt": "yuv420p", "audio": bool(mix), "dark_bg_ok": any(luminance(b) < 0.01 for b in bgs),
               "clips": [[c["id"], c["start_f"], c["frames"], c["mode"]] for c in pl["clips"]]}
    if mix:
        sidecar.update(loudness_lufs=mix["lufs"], audio_codec="aac", narration=mix["segments"], music=mix["music"])
    write_json(out.with_suffix(".json"), sidecar)
    summary.update(out=str(out.relative_to(pdir)), path=str(out), joined=joined, published=published,
                   audio=({k: mix[k] for k in ("segments", "music", "lufs", "cached")} if mix else None),
                   transitions=[[c["id"], c["mode"], (c["transition"] or {}).get("type", "cut")] for c in pl["clips"]])
    if mix and mix.get("warnings"):
        summary["warnings"] = mix["warnings"]
    return summary

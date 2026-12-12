"""analyze / status / inspect: cached analysis stages driven by the project manifest.

Stage chain (each key = sha1(upstream keys + params + analyzer version)):
  metadata -> frames -> scenes -> sheets
                    \\-> colors      scenes -> motion, text
  spec <- scenes + colors + motion + text + annotations.json content
A stage is skipped when its manifest key matches and all its outputs exist; --force recomputes all.
"""
from __future__ import annotations

import hashlib
import io
import os
import shutil
from pathlib import Path

from engine import project as proj
from engine.common import (ANALYZER_VERSION, EXIT_MISSING_DEP, CliError, fmt_ms, log, read_json, sha1_str,
                           video_key, write_atomic, write_json)

STAGES = ("metadata", "frames", "scenes", "sheets", "beats", "colors", "motion", "text", "spec")
PARAMS = {
    "frames": {"rate_cap": 8, "cv_w": 320},
    "scenes": {"v": "2", "small_w": 160, "k_mad": 6.0, "floor": 0.05, "min_scene_ms": 400, "refine_ms": 500,
               "rep_w": 960, "jpeg_q": 88, "blur_x": [0.35, 0.05, 0.3], "incoming": [0.1, 0.5, 2.0, 0.7, 3.0]},
    "sheets": {"cols": 4, "rows": 3, "max_w": 1600, "max_sheets": 3, "jpeg_q": 85},
    "beats": {"v": "3", "dec_w": 320, "thumb_w": 64, "grid": [48, 8], "floor": 0.25, "k": 3.0, "merge": 2, "quiet": 4,
              "spike": [3.0, 2.0, 2.0], "e_min": [4.0, 8.0], "state": [3, 5.0], "ambient": [4.0, 3], "surge": [8, 1.5], "stagger": [12, 2, 0.7],
              "hyst": [1.0, 0.03], "cap": [6.0, 3.0, 4, 0.2, 0.5, 1, 200], "cell_floor": [1.0, 6.0, 99, 2.0],
              "cont": [8, 0.4, 0.3, 4, 0.35], "strip": [12, 360, 6], "join_net": [500, 1.0, 128],
              "pix": [[16, 32, 64], 16, 4.0, 6], "event": [0.0002, 12, 3, 0.2], "region": [200, 1.0, 0.2, 250, 100, 0.6, 0.5]},
    "colors": {"k": 5, "thumb_w": 64, "palette_k": 8, "merge_de": 12.0},
    "motion": {"w": 480, "fps": 12, "diff_thr": 40, "eps": 0.01, "settle": 0.006},
    "text": {"grad": "ellipse3", "close": 0.035, "min_density": 0.09},
    "spec": {"v": "motion-spec/1"},
}
UPSTREAM = {"frames": ["metadata"], "scenes": ["frames"], "sheets": ["scenes"], "beats": ["scenes"], "colors": ["frames"],
            "motion": ["scenes"], "text": ["scenes"], "spec": ["scenes", "colors", "motion", "text"]}


def annotations_hash(pdir: Path | None) -> str:
    p = pdir / "analysis" / "annotations.json" if pdir else None
    return hashlib.sha1(p.read_bytes()).hexdigest() if p and p.exists() else "-"


def stage_keys(vkey: str, pdir: Path | None = None) -> dict:
    keys = {"metadata": sha1_str("metadata", vkey, ANALYZER_VERSION)}
    for s in STAGES[1:]:
        extra = annotations_hash(pdir) if s == "spec" else None
        keys[s] = sha1_str(s, [keys[u] for u in UPSTREAM[s]], PARAMS[s], extra, ANALYZER_VERSION)
    return {k: v[:16] for k, v in keys.items()}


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


def _clear(d: Path, pattern: str) -> None:
    d.mkdir(parents=True, exist_ok=True)
    for old in d.glob(pattern):
        old.unlink()


class Run:
    """One analyze invocation: lazily loaded intermediate data shared between stages."""

    def __init__(self, pdir: Path, dest: Path, vkey: str, keys: dict):
        self.pdir, self.dest, self.vkey, self.keys = pdir, dest, vkey, keys
        self.an, self.cache = pdir / "analysis", pdir / "cache" / vkey
        self._samples = None

    @property
    def npz(self) -> Path:
        return self.cache / f"samples-{self.keys['frames']}.npz"

    def samples(self):
        if self._samples is None:
            import numpy as np
            with np.load(self.npz) as z:
                self._samples = (z["samples"], z["t_ms"].tolist(), z["idx"].tolist())
        return self._samples

    def j(self, rel: str):
        return read_json(self.pdir / rel)

    # stages ----------------------------------------------------------------------------------------------
    def metadata(self) -> list[Path]:
        from engine.analyzer import metadata
        log(f"[metadata] ffprobe {self.dest.name}")
        meta = metadata.probe(self.dest)
        write_json(self.cache / "probe.json", meta)
        return [self.cache / "probe.json"]

    def frames(self) -> list[Path]:
        cv2, np = _cv()
        from engine.analyzer import sampling
        pf = PARAMS["frames"]
        meta = read_json(self.cache / "probe.json")
        idx, rate = sampling.schedule(meta["fps"], meta["frames"], pf["rate_cap"])
        log(f"[frames] sampling {len(idx)} frames at {rate:g} fps, {pf['cv_w']} px")
        samples = sampling.decode_samples(self.dest, idx, meta["w"], meta["h"], pf["cv_w"])
        idx = idx[:len(samples)]
        t_ms = [sampling.frame_ms(i, meta["fps"]) for i in idx]
        buf = io.BytesIO()
        np.savez_compressed(buf, samples=samples, idx=np.array(idx), t_ms=np.array(t_ms))
        _clear(self.cache, "samples-*.npz")
        write_atomic(self.npz, buf.getvalue())
        self._samples = (samples, t_ms, idx)
        out = {"v": "meta/1", "vkey": self.vkey, "file": str(self.dest.relative_to(self.pdir)), **meta,
               "analysis": {"rate": rate, "w": samples.shape[2], "h": samples.shape[1], "n": len(idx),
                            "src": "measured"}, "samples_ms": t_ms}
        write_json(self.an / "meta.json", out)
        return [self.npz, self.an / "meta.json"]

    def scenes(self) -> list[Path]:
        cv2, np = _cv()
        from engine.analyzer import sampling, scenes
        meta = self.j("analysis/meta.json")
        samples, t_ms, idx = self.samples()
        log("[scenes] detecting boundaries + typing transitions")
        res = scenes.detect(self.dest, meta, samples, t_ms, idx)
        ps = PARAMS["scenes"]
        fdir = self.an / "frames"
        _clear(fdir, "*.jpg")
        outs = []
        for s in res["scenes"]:
            c0, c1 = s["clean"]
            back = int(round(min(300, 0.1 * (s["t1_ms"] - s["t0_ms"])) * meta["fps"] / 1000))
            i = max(c0, c1 - back)
            img = sampling.grab_frame(self.dest, i, meta["fps"], meta["w"], meta["h"], ps["rep_w"])
            p = fdir / f"{s['id']}_{sampling.frame_ms(i, meta['fps']):06d}ms.jpg"
            write_atomic(p, cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, ps["jpeg_q"]])[1].tobytes())
            s["rest_frame"], s["file"] = i, str(p.relative_to(self.pdir))
            outs.append(p)
        write_json(self.an / "scenes.json", res)
        return [self.an / "scenes.json", *outs]

    def sheets(self) -> list[Path]:
        from engine.analyzer import sheets
        ps = PARAMS["sheets"]
        samples, t_ms, _ = self.samples()
        sc = self.j("analysis/scenes.json")["scenes"]
        seg = lambda t: next((s["id"] for s in reversed(sc) if t >= s["t0_ms"]), "S1")
        picks = sheets.pick(len(samples), ps["cols"] * ps["rows"] * ps["max_sheets"])
        log(f"[sheets] {len(picks)} tiles")
        return sheets.render(samples, picks, [sheets.label(t_ms[k], seg(t_ms[k])) for k in picks],
                             self.an / "sheets", ps["jpeg_q"])

    def beats(self) -> list[Path]:
        _cv()
        from engine.analyzer import beats as bt
        meta = self.j("analysis/meta.json")
        log("[beats] native-fps activity curve + beat segmentation")
        data = bt.detect(self.dest, meta, self.j("analysis/scenes.json")["scenes"])
        outs = bt.write_outputs(self.an, data, self.pdir.name)
        nb = sum(len(sc["beats"]) for sc in data["scenes"])
        log(f"[beats] {nb} beats; filmstrips -> analysis/sheets/beats/")
        return outs + bt.strips(self.dest, meta, data, self.an / "sheets" / "beats", self.pdir.name)

    def colors(self) -> list[Path]:
        from engine.analyzer import colors as col
        pc = PARAMS["colors"]
        samples, t_ms, _ = self.samples()
        log(f"[colors] k-means k={pc['k']} on {len(samples)} thumbnails")
        per = [col.sample_colors(img, pc["k"], pc["thumb_w"]) for img in samples]
        glob = col.global_palette(per, pc["palette_k"], pc["merge_de"])
        r = lambda v: [round(x, 1) for x in v]
        write_json(self.an / "palette.json", {
            "v": "palette/1", "space": "Lab", "k": pc["k"], "src": "measured",
            "global": [{"hex": col.lab_to_hex(c), "share": round(s, 4), "lab": r(c)} for c, s in glob],
            "samples": [{"t": t, "c": [[col.lab_to_hex(c), round(s, 3)] for c, s in cols]}
                        for t, cols in zip(t_ms, per)]})
        return [self.an / "palette.json"]

    def motion(self) -> list[Path]:
        _cv()
        from engine.analyzer import elements
        meta = self.j("analysis/meta.json")
        out = []
        for s in self.j("analysis/scenes.json")["scenes"]:
            log(f"[motion] {s['id']} {fmt_ms(s['t0_ms'])}-{fmt_ms(s['t1_ms'])}")
            out.append(elements.analyze_scene(self.dest, meta, s))
        write_json(self.an / "elements.json", {"v": "elements/1", "scenes": out})
        return [self.an / "elements.json"]

    def text(self) -> list[Path]:
        cv2, _ = _cv()
        from engine.analyzer import text
        res = []
        for s in self.j("analysis/scenes.json")["scenes"]:
            img = cv2.imread(str(self.pdir / s["file"]))
            res.append({"id": s["id"], "frame": s["file"], "regions": text.regions(img)})
        log(f"[text] {sum(len(r['regions']) for r in res)} text regions")
        write_json(self.an / "text.json", {"v": "text/1", "src": "measured", "scenes": res})
        return [self.an / "text.json"]

    def spec(self) -> list[Path]:
        from engine.analyzer import spec as sp
        ap = self.an / "annotations.json"
        notes = read_json(ap) if ap.exists() else {}
        spec, warnings = sp.build(self.j("analysis/meta.json"), self.j("analysis/palette.json"),
                                  self.j("analysis/scenes.json"), self.j("analysis/elements.json"),
                                  self.j("analysis/text.json"), notes)
        for w in warnings:
            log(f"[spec] warning: {w}")
        write_json(self.an / "motion-spec.json", spec)
        write_atomic(self.an / "scenes.md", sp.scenes_md(spec))
        return [self.an / "motion-spec.json", self.an / "scenes.md"]


LOTTIE_STAGES = ("lottie", "spec")


def lottie_keys(vkey: str, pdir: Path | None = None) -> dict:
    from engine.analyzer.lottie import LOTTIE_VERSION
    k = sha1_str("lottie", vkey, LOTTIE_VERSION, ANALYZER_VERSION)
    return {"lottie": k[:16], "spec": sha1_str("spec", k, PARAMS["spec"], annotations_hash(pdir), ANALYZER_VERSION)[:16]}


def analyze_lottie(src: Path, name: str, force: bool = False) -> dict:
    """Lottie input: keyframes are read from the file (stage lottie), then the spec is built from them (stage spec).
    There are no decoded frames, so sheets / beats / filmstrips do not exist for such a project."""
    from engine.analyzer import lottie
    from engine.analyzer import spec as sp
    pdir = proj.project_dir(name)
    if not (pdir / "manifest.json").exists():
        proj.init(name)
    pdir, m = proj.load(name)
    vkey = video_key(src)
    dest = ingest(src, pdir, vkey)
    m["input"] = {"file": str(dest.relative_to(pdir)), "vkey": vkey, "size": dest.stat().st_size, "kind": "lottie"}
    keys = lottie_keys(vkey, pdir)
    an = pdir / "analysis"
    computed, cached = [], []
    for stage in LOTTIE_STAGES:
        if not force and _fresh(m, pdir, stage, keys[stage]):
            cached.append(stage)
            continue
        try:
            if stage == "lottie":
                log(f"[lottie] reading keyframes from {dest.name}")
                data = lottie.parse(lottie.load(dest))
                write_json(an / "lottie.json", data)
                write_json(an / "meta.json", {
                    "v": "meta/1", "vkey": vkey, "file": str(dest.relative_to(pdir)), "w": data["w"], "h": data["h"],
                    "fps": data["fr"], "dur_ms": data["dur_ms"], "frames": data["frames"], "codec": "lottie",
                    "has_audio": False, "vfr": False, "analysis": {"src": "measured", "kind": "lottie"}, "samples_ms": []})
                outputs = [an / "lottie.json", an / "meta.json"]
            else:
                ap = an / "annotations.json"
                spec, warnings = lottie.to_spec(read_json(an / "lottie.json"), read_json(an / "meta.json"),
                                                read_json(ap) if ap.exists() else {})
                for w in warnings:
                    log(f"[spec] warning: {w}")
                write_json(an / "motion-spec.json", spec)
                write_atomic(an / "scenes.md", sp.scenes_md(spec))
                write_json(an / "scenes.json", {"v": "scenes/lottie", "scenes": [
                    {"id": s["id"], "t0_ms": s["t0_ms"]["v"], "t1_ms": s["t1_ms"]["v"], "file": None,
                     "in": None if i == 0 else {"type": s["transition_in"]["type"]["v"], "conf": s["transition_in"]["type"]["conf"]}}
                    for i, s in enumerate(spec["scenes"])]})
                outputs = [an / "motion-spec.json", an / "scenes.md", an / "scenes.json"]
        except CliError as e:
            m["stages"][stage] = {"status": "failed", "error": e.msg[:500]}
            proj.save(pdir, m)
            raise
        m["stages"][stage] = {"status": "done", "key": keys[stage], "outputs": [str(o.relative_to(pdir)) for o in outputs]}
        proj.save(pdir, m)
        computed.append(stage)
    spec = read_json(an / "motion-spec.json")
    return {"ok": True, "cmd": "analyze", "project": name, "vkey": vkey, "kind": "lottie", "computed": computed,
            "cached": cached, "scenes": [[s["id"], s["t0_ms"]["v"], s["t1_ms"]["v"],
                                          s["transition_in"]["type"]["v"] if i else "start"] for i, s in enumerate(spec["scenes"])],
            "palette": [p["hex"]["v"] for p in spec["palette"][:6]], "sheets": [], "spec": "analysis/motion-spec.json",
            "scenes_md": "analysis/scenes.md",
            "note": "Lottie: keyframes read from the file (measured, conf 1.0); no frames, so no sheets, beats or filmstrips"}


def analyze(video: str, name: str | None = None, force: bool = False) -> dict:
    src = Path(video).expanduser()
    if not src.is_file():
        raise CliError(f"video not found: {video}", "not_found")
    name = name or proj.slug(src.stem)
    from engine.analyzer.lottie import is_lottie
    if is_lottie(src):
        return analyze_lottie(src, name, force)
    pdir = proj.project_dir(name)
    if not (pdir / "manifest.json").exists():
        proj.init(name)
    pdir, m = proj.load(name)
    _cv()
    vkey = video_key(src)
    dest = ingest(src, pdir, vkey)
    m["input"] = {"file": str(dest.relative_to(pdir)), "vkey": vkey, "size": dest.stat().st_size}
    keys = stage_keys(vkey, pdir)
    run = Run(pdir, dest, vkey, keys)
    computed, cached = [], []
    for stage in STAGES:
        if not force and _fresh(m, pdir, stage, keys[stage]):
            cached.append(stage)
            continue
        try:
            outputs = getattr(run, stage)()
        except CliError as e:
            m["stages"][stage] = {"status": "failed", "error": e.msg[:500]}
            proj.save(pdir, m)
            raise
        m["stages"][stage] = {"status": "done", "key": keys[stage],
                              "outputs": [str(o.relative_to(pdir)) for o in outputs]}
        proj.save(pdir, m)
        computed.append(stage)
    proj.save(pdir, m)
    sc = read_json(pdir / "analysis" / "scenes.json")["scenes"]
    pal = read_json(pdir / "analysis" / "palette.json")
    return {"ok": True, "cmd": "analyze", "project": name, "vkey": vkey, "computed": computed, "cached": cached,
            "scenes": [[s["id"], s["t0_ms"], s["t1_ms"], s["in"]["type"] if s["in"] else "start"] for s in sc],
            "palette": [p["hex"] for p in pal["global"][:6]],
            "sheets": m["stages"]["sheets"]["outputs"], "spec": "analysis/motion-spec.json",
            "scenes_md": "analysis/scenes.md"}


def _analysed(name: str) -> tuple[Path, dict, Run]:
    pdir, m = proj.load(name)
    inp = m.get("input")
    if not inp or not (pdir / inp["file"]).exists():
        raise CliError(f"{name} has no analysed input video", "not_found",
                       fix=f"clonemotion analyze <video> --project {name}")
    if inp.get("kind") == "lottie":
        raise CliError(f"{name} was analysed from a Lottie file: it has no frames for beats or filmstrips", "not_supported",
                       fix="render the Lottie to MP4 (e.g. with the reanimate skill) and analyze that into another project")
    dest = pdir / inp["file"]
    vkey = video_key(dest)
    keys = stage_keys(vkey, pdir)
    for up in ("metadata", "frames", "scenes"):
        if not _fresh(m, pdir, up, keys[up]):
            raise CliError(f"{name}: stage {up} is missing or stale", "stale",
                           fix=f"clonemotion analyze {inp['file']} --project {name}  (from the project folder)")
    return pdir, m, Run(pdir, dest, vkey, keys)


def beats(name: str, force: bool = False) -> dict:
    """Run (or reuse) the beats stage of an analysed project."""
    pdir, m, run = _analysed(name)
    key = run.keys["beats"]
    cached = not force and _fresh(m, pdir, "beats", key)
    if not cached:
        outs = run.beats()
        m["stages"]["beats"] = {"status": "done", "key": key, "outputs": [str(o.relative_to(pdir)) for o in outs]}
        proj.save(pdir, m)
    data = read_json(pdir / "analysis" / "beats.json")
    rows = [[b["id"], b["t0_ms"], b["t1_ms"], b["kind"], b["what"]] for sc in data["scenes"] for b in sc["beats"]]
    return {"ok": True, "cmd": "beats", "project": name, "cached": cached, "fps": data["fps"], "thr": data["thr"],
            "scenes": len(data["scenes"]), "beats": rows, "md": "analysis/beats.md", "json": "analysis/beats.json",
            "filmstrips": "analysis/sheets/beats/"}


def sheet(name: str, start_ms: float | None, end_ms: float | None, fps: float | None = None, crop: str | None = None,
          tiles: int = 12, beat: str | None = None, force: bool = False) -> dict:
    """Labelled filmstrip of exact frames in a time range (or one beat), cached by key."""
    from engine.analyzer import filmstrip as fs
    from engine.common import EXIT_USAGE
    if not 1 <= tiles <= fs.MAX_TILES:
        raise CliError(f"--tiles must be 1-{fs.MAX_TILES}", "usage", EXIT_USAGE)
    pdir, _, run = _analysed(name)
    meta = read_json(pdir / "analysis" / "meta.json")
    n, sfps = meta["frames"], meta["fps"]
    if beat:
        bp = pdir / "analysis" / "beats.json"
        if not bp.exists():
            raise CliError("no beats yet", "not_found", fix=f"clonemotion beats {name}")
        b = next((b for sc in read_json(bp)["scenes"] for b in sc["beats"] if b["id"] == beat), None)
        if b is None:
            raise CliError(f"unknown beat {beat}", "not_found", fix=f"see {name}/analysis/beats.md for beat ids")
        f0, f1 = b.get("strip") or ((b["f0"], b["f1"]) if b["first"] is None else
                                    (max(b["first"] - 1, 0), min(b["last"] + 1, n - 1)))
    else:
        if start_ms is None or end_ms is None or end_ms <= start_ms:
            raise CliError("give --start MS and --end MS (end > start), or --beat Sn.Bk", "usage", EXIT_USAGE)
        f0 = max(0, int(round(start_ms * sfps / 1000)))
        f1 = min(n - 1, int(round(end_ms * sfps / 1000)))
        if f0 >= n:
            raise CliError(f"--start is past the end of the video ({fmt_ms(n * 1000 / sfps)})", "usage", EXIT_USAGE)
    step = max(1, int(round(sfps / fps))) if fps else None
    frames = fs.pick_range(f0, f1, tiles, step)
    if len(frames) > tiles:
        raise CliError(f"{len(frames)} frames at --fps {fps:g} > --tiles {tiles}: narrow the range or lower --fps",
                       "usage", EXIT_USAGE)
    box = None
    if crop:
        try:
            box = tuple(int(v) for v in crop.split(","))
            assert len(box) == 4 and box[2] > 0 and box[3] > 0
        except (ValueError, AssertionError):
            raise CliError("--crop must be x,y,w,h in source pixels", "usage", EXIT_USAGE) from None
        x, y, w, h = box
        if x < 0 or y < 0 or x + w > meta["w"] or y + h > meta["h"]:
            raise CliError(f"--crop outside the {meta['w']}x{meta['h']} frame", "usage", EXIT_USAGE)
    key = sha1_str("sheet", run.vkey, frames, box, fs.MAX_W, "1")[:12]
    out = pdir / "analysis" / "sheets" / "range" / f"{key}.jpg"
    cached = out.exists() and not force
    if not cached:
        _cv()
        imgs = fs.frames(run.dest, frames, meta, box)
        head = (f"{name} {beat + ' ' if beat else ''}{fmt_ms(frames[0] * 1000 / sfps)}-{fmt_ms(frames[-1] * 1000 / sfps)}"
                f" f{frames[0]}-f{frames[-1]}" + (f" every {step} frame(s)" if step else f" {len(frames)} tiles")
                + (f" crop {crop}" if crop else ""))
        fs.write(out, fs.render([("", frames)], imgs, sfps, head))
    import cv2
    h, w = cv2.imread(str(out)).shape[:2]
    return {"ok": True, "cmd": "sheet", "project": name, "out": str(out.relative_to(pdir)), "cached": cached,
            "frames": frames, "size": [w, h], "crop": list(box) if box else None}


def status(name: str) -> dict:
    pdir, m = proj.load(name)
    inp = m.get("input")
    path = pdir / inp["file"] if inp else None
    live = video_key(path) if path and path.exists() else None
    is_l = bool(inp and inp.get("kind") == "lottie")
    keys = (lottie_keys if is_l else stage_keys)(live, pdir) if live else {}
    rows = []
    for s in (LOTTIE_STAGES if is_l else STAGES):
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


def _brief_motion(m: dict) -> str:
    v = lambda k: m[k]["v"]
    if v("type") in ("none", "cut"):
        return v("type")
    d = "" if v("dir") == "none" else f" {v('dir')}"
    return f"{v('type')}{d} {v('t0')}+{v('dur')} {v('ease')} ({m['ease']['src'][0]}{m['ease']['conf']})"


def inspect(name: str, scene: str | None = None) -> dict:
    pdir, m = proj.load(name)
    st = {r["stage"]: r["status"] for r in status(name)["stages"]}
    out = {"ok": True, "cmd": "inspect", "project": name, "stages": st}
    an = pdir / "analysis"
    if not (an / "meta.json").exists():
        out["hint"] = f"run: clonemotion analyze <video> --project {name}"
        return out
    meta = read_json(an / "meta.json")
    spec = read_json(an / "motion-spec.json") if (an / "motion-spec.json").exists() else None
    scn = read_json(an / "scenes.json")["scenes"] if (an / "scenes.json").exists() else []
    if scene:
        s = next((x for x in (spec or {}).get("scenes", []) if x["id"] == scene), None)
        raw = next((x for x in scn if x["id"] == scene), None)
        if s is None or raw is None:
            raise CliError(f"no scene {scene} (have {', '.join(x['id'] for x in scn) or 'none'})", "not_found")
        ti = s["transition_in"]
        out["scene"] = {
            "id": scene, "t0_ms": s["t0_ms"]["v"], "t1_ms": s["t1_ms"]["v"], "bg": s["bg"]["colors"]["v"],
            "transition_in": {k: ti[k]["v"] for k in ti} | {"conf": ti["type"]["conf"]},
            "rest_frame": raw["file"],
            "elements": [{"id": e["id"], "role": e["role"]["v"], "bbox": e["bbox_norm"]["v"],
                          "entry": _brief_motion(e["entry"]), "exit": _brief_motion(e["exit"]),
                          **({"text": e["text"]["content"]["v"] or "?"} if "text" in e else {}),
                          **({"path_pts": len(e["path"])} if "path" in e else {})} for e in s["elements"]]}
        return out
    pal = read_json(an / "palette.json") if (an / "palette.json").exists() else None
    out.update({
        "input": meta["file"], "vkey": meta["vkey"][:12],
        "video": {k: meta[k] for k in ("w", "h", "fps", "dur_ms", "frames", "codec", "has_audio", "vfr")},
        "scenes": [[s["id"], s["t0_ms"], s["t1_ms"], s["in"]["type"] if s["in"] else "start",
                    len(next((x["elements"] for x in spec["scenes"] if x["id"] == s["id"]), [])) if spec else None]
                   for s in scn],
        "palette": [[p["hex"], p["share"]] for p in pal["global"]] if pal else None,
        "sheets": (m["stages"].get("sheets") or {}).get("outputs", []),
        "frames": [s["file"] for s in scn],
        "spec": "analysis/motion-spec.json" if spec else None,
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
                f"cached {summary['cached'] or 'nothing'}\n  scenes "
                + "  ".join(f"{i} {fmt_ms(a)}-{fmt_ms(b)} ({t})" for i, a, b, t in summary["scenes"])
                + f"\n  palette {' '.join(summary['palette'])}\n  sheets " + " ".join(summary["sheets"])
                + f"\n  spec {summary['spec']}  table {summary['scenes_md']}")
    if c == "inspect":
        if "scene" in summary:
            s = summary["scene"]
            lines = [f"{s['id']} {fmt_ms(s['t0_ms'])}-{fmt_ms(s['t1_ms'])} bg {s['bg']} in {s['transition_in']}"]
            lines += [f"  {e['id']} {e['role']} entry: {e['entry']} exit: {e['exit']}" for e in s["elements"]]
            return "\n".join(lines)
        if "video" not in summary:
            return f"{summary['project']}: {summary['stages']}  {summary.get('hint', '')}"
        v = summary["video"]
        return "\n".join([
            f"{summary['project']}  {summary['input']}  {v['w']}x{v['h']} @{v['fps']:g} {fmt_ms(v['dur_ms'])}  "
            f"audio={v['has_audio']}",
            "scenes   " + "  ".join(f"{i} {fmt_ms(a)}-{fmt_ms(b)} ({t}, {n} el)" for i, a, b, t, n in summary["scenes"]),
            "palette  " + " ".join(f"{h}:{s:.2f}" for h, s in (summary["palette"] or [])),
            "sheets   " + " ".join(summary["sheets"]),
            "stages   " + " ".join(f"{k}={v}" for k, v in summary["stages"].items())])
    if c == "validate":
        lines = [f"{f['file']}: " + ("valid" if f["ok"] else "INVALID") + (f" ({f['scenes']} scenes)" if "scenes" in f else "")
                 for f in summary["files"]]
        lines += [f"  error {e['file']} {e['path']}: {e['msg']}" for e in summary["errors"]]
        lines += [f"  warning {w['file']} {w['path']}: {w['msg']}" for w in summary.get("warnings", [])]
        return "\n".join(lines)
    if c == "brand validate":
        lines = [f"{summary['file']}: " + ("valid" if summary["ok"] else "INVALID") + f"  text/bg contrast {summary['contrast']}"]
        lines += [f"  error {e['path']}: {e['msg']}" for e in summary["errors"]]
        return "\n".join(lines + [f"  warning {w['path']}: {w['msg']}" for w in summary["warnings"]])
    if c == "brand init":
        return f"brand profile {summary['path']}" + (" (already existed)" if summary.get("cached") else
                                                     " (template: edit it, add assets)" if summary.get("template") else
                                                     f" ({summary['copied']} files copied)")
    if c == "storyboard":
        lines = [f"storyboard {summary['project']} {summary['aspect']}: draft {summary['draft']} table {summary['table']}"
                 + ("" if summary["storyboard_written"] else "  (kept existing storyboard.json; --force overwrites)")]
        lines += [f"  {b} <- {r} {t} {fmt_ms(d)}" for b, r, t, d in summary["scenes"]]
        lines += [f"  warning: {w}" for w in summary["warnings"]]
        lines += [f"  error {e['path']}: {e['msg']}" for e in summary["errors"]]
        if not summary["schema_checked"]:
            lines.append("  schema not checked: python3 -m pip install jsonschema")
        return "\n".join(lines)
    if c == "generate":
        lines = [f"generated {summary['dir']}: {len(summary['scenes'])} scene page(s), {len(summary['written'])} file(s) written"
                 + (", runtime recompiled" if summary["compiled"] else "") + f", total {fmt_ms(summary['duration_ms'])}"]
        lines += [f"  {s['id']} {s['template']} in: {m} ({t})" for s, (_, m, t) in zip(summary["scenes"], summary["transitions"])]
        return "\n".join(lines)
    if c == "render":
        head = (f"render {summary['project']} {summary['format']}{' preview' if summary['preview'] else ''} "
                f"{summary['size'][0]}x{summary['size'][1]}@{summary['fps']}: rendered {summary['rendered'] or 'none'}, "
                f"cached {summary['cached'] or 'none'}")
        if summary.get("out") is None:
            return head + "\n  " + summary["note"]
        a = summary.get("audio")
        aud = (f"audio: {len(a['segments'])} narration segment(s)" + (f" + {a['music']}" if a["music"] else "")
               + f", {a['lufs']['measured']} LUFS") if a else "silent"
        lines = [head + f" ({summary['parts']} part(s), {summary['workers']} worker(s), {summary['render_s']} s)",
                 f"  out {summary['out']} ({summary['frames']} frames, {fmt_ms(summary['duration_ms'])}, {aud})"]
        return "\n".join(lines + [f"  warning: {w}" for w in summary.get("warnings", [])])
    if c == "voice":
        lines = [f"voice {summary['project']} ({summary['engine']}): synthesized {summary['synthesized'] or 'none'}, "
                 f"cached {summary['cached'] or 'none'} -> {summary['voice.json']}"]
        lines += [f"  {i}: {ms / 1000:.2f} s, word timings {src}" for i, ms, src in summary["segments"]]
        lines += [f"  retimed {i}: {a} -> {b} ms" for i, a, b in summary["retimed"]] or ["  no scene durations changed"]
        lines.append(f"  total {fmt_ms(summary['duration_ms'])}" + (f" (target {fmt_ms(summary['target_ms'])})"
                                                                     if summary.get("target_ms") else ""))
        return "\n".join(lines + [f"  warning: {w}" for w in summary["warnings"]])
    if c == "compare":
        lines = [f"compare {summary['project']}: {summary['report']}, sheets {', '.join(summary['sheets'])}"]
        for k, label in (("matched", "matched"), ("similar", "only similar"), ("differs", "differs"),
                         ("intended", "different on purpose")):
            lines += [f"  {label}: {x}" for x in summary["summary"][k]]
        if summary.get("video"):
            lines.append(f"  video {summary['video']['mp4']} ({summary['video']['duration_ms'] / 1000:.1f} s), gif {summary['video']['gif']}")
        return "\n".join(lines)
    if c == "beats":
        lines = [f"beats {summary['project']}: {len(summary['beats'])} beats in {summary['scenes']} scenes"
                 f" ({'cached' if summary['cached'] else 'computed'}) -> {summary['md']}, {summary['filmstrips']}"]
        lines += [f"  {i} {fmt_ms(a)}-{fmt_ms(b)} {k}: {w}" for i, a, b, k, w in summary["beats"]]
        return "\n".join(lines)
    if c == "sheet":
        return (f"sheet {summary['project']}: {summary['out']} ({summary['size'][0]}x{summary['size'][1]}, "
                f"{len(summary['frames'])} frames f{summary['frames'][0]}-f{summary['frames'][-1]}"
                f"{', cached' if summary['cached'] else ''})")
    if c == "demo":
        return "\n".join([f"demo {summary['project']}: {summary['reference']} + {summary['brand']} -> {summary['preview']}"
                          f" in {summary['total_s']} s"] + [f"  {x['step']}: {x['s']} s" for x in summary["steps"]]
                         + [f"  next: {n}" for n in summary["next"]])
    if c == "validate-video":
        g = summary["got"]
        lines = [f"{summary['file']}: " + ("valid" if summary["ok"] else "INVALID")
                 + f"  {g['codec']} {g['pix_fmt']} {g['w']}x{g['h']} @{g['fps']} fps, {g['frames']} frames, "
                 f"{g['duration_ms']} ms, audio={g['audio']}, faststart={g['faststart']}"
                 + (f", {g['audio_codec']} {g['audio_ms']} ms, {g.get('lufs')} LUFS" if g.get("audio_codec") else "")]
        lines += [f"  error: {e}" for e in summary["errors"]] + [f"  warning: {w}" for w in summary["warnings"]]
        return "\n".join(lines)
    return str(summary)

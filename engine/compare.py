"""clonemotion compare: reference vs rendered output -> qa/<fmt>/compare.md + compare.json + side-by-side sheets.

The output is measured by the same analyzer stages as the reference (run on the rendered MP4 inside qa/<fmt>/,
cached by its video key), so both sides carry the same evidence. Three comparisons per metric where they apply:
reference vs measured output (did the motion carry over), plan vs measured output (did the render do what the
storyboard says), and brand vs output colours. Every row is `match`, `similar` or `differs`; the report keeps
"matched" and "only similar" apart and says which differences are intended (brand swap, retiming).
"""
from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
from pathlib import Path

from engine import compose
from engine import project as proj
from engine.brand import lab
from engine.common import CliError, fmt_ms, log, read_json, video_key, write_atomic, write_json

COMPARE_VERSION = "1"
QA_STAGES = ("metadata", "frames", "scenes", "colors", "motion", "text", "spec")
DE_MATCH, DE_SIMILAR = 5.0, 12.0            # CIE76 Delta E thresholds
SHARE_SIMILAR = 0.05                        # scene share of total within 5 points = same proportion
GROUPS = [{"fade", "dissolve"}, {"slide", "push", "wipe"}, {"zoom", "mask"}, {"cut", "none"}]
TILE, GAP, LABEL_H = 360, 10, 26


# measuring the output ----------------------------------------------------------------------------------------
def measure(video: Path, qdir: Path, force: bool = False) -> dict:
    """Run the analyzer stages on `video` in qdir (cached per stage key, like a project)."""
    from engine.analyzer import pipeline as pl
    state_p = qdir / "qa.json"
    m = read_json(state_p) if state_p.exists() and not force else {"stages": {}}
    vkey = video_key(video)
    dest = pl.ingest(video, qdir, vkey)
    keys = pl.stage_keys(vkey, None)
    run = pl.Run(qdir, dest, vkey, keys)
    done = []
    for stage in QA_STAGES:
        if not force and pl._fresh(m, qdir, stage, keys[stage]):
            continue
        outs = getattr(run, stage)()
        m["stages"][stage] = {"status": "done", "key": keys[stage], "outputs": [str(o.relative_to(qdir)) for o in outs]}
        write_json(state_p, m)
        done.append(stage)
    for d in (qdir / "cache").iterdir() if (qdir / "cache").is_dir() else []:
        if d.name != vkey:
            shutil.rmtree(d, ignore_errors=True)
    for f in (qdir / "input").iterdir():
        if f != dest:
            f.unlink()
    return {"spec": read_json(qdir / "analysis" / "motion-spec.json"), "computed": done,
            "palette": read_json(qdir / "analysis" / "palette.json")}


# helpers -----------------------------------------------------------------------------------------------------
def de(a: str, b: str) -> float:
    return round(math.dist(lab(a), lab(b)), 1)


def ease_parts(e: str) -> tuple[str, str]:
    if not e or e in ("none", "linear"):
        return (e or "none", "")
    name, _, mode = e.partition(".")
    return name, mode


def grade_ease(ref: str, got: str) -> str:
    if ref == got:
        return "match"
    (rn, rm), (gn, gm) = ease_parts(ref), ease_parts(got)
    return "similar" if rm and rm == gm else "differs"


def grade_transition(a: str, b: str) -> str:
    a, b = ("cut" if a == "none" else a), ("cut" if b == "none" else b)
    if a == b:
        return "match"
    return "similar" if any(a in g and b in g for g in GROUPS) else "differs"


def _v(x):
    return x["v"] if isinstance(x, dict) and "v" in x else x


# metrics -----------------------------------------------------------------------------------------------------
MIN_TYPE_CONF = 0.5                         # a measured transition type below this is reported as uncertain


def boundaries(pl: dict, out_spec: dict, raw: dict | None = None) -> tuple[list[dict], list[float]]:
    """Planned scene starts (ms) matched to measured cuts/transitions in the output: nearest unused boundary within
    250 ms plus the transition overlap (a fade may be measured anywhere inside its overlap)."""
    fps = pl["fps"]
    planned = [{"id": c["id"], "start_ms": c["start_f"] * 1000 / fps, "overlap_ms": c["overlap_f"] * 1000 / fps,
                "mode": c["mode"]} for c in pl["clips"]]
    for p in planned:                     # the analyzer puts a gradual transition's boundary mid-way through it
        p["boundary_ms"] = p["start_ms"] + p["overlap_ms"] / 2
    meas = [_v(s["t0_ms"]) for s in out_spec["scenes"][1:]]
    spans = [((s.get("in") or {}).get("span_ms") or [m, m]) for s, m in zip((raw or {}).get("scenes", [{}] * 99)[1:], meas)]
    used = set()
    for k, p in enumerate(planned):
        p["measured_ms"] = 0.0 if k == 0 else None
        if k == 0:
            continue
        tol = 250 + p["overlap_ms"] / 2
        gap = lambda i: max(0.0, spans[i][0] - p["boundary_ms"], p["boundary_ms"] - spans[i][1], 0.0) \
            if spans[i][1] > spans[i][0] else abs(meas[i] - p["boundary_ms"])
        best = min((i for i in range(len(meas)) if i not in used), key=gap, default=None)
        if best is not None and gap(best) <= tol:
            used.add(best)
            p["measured_ms"] = meas[best]
            p["unc_ms"] = (spans[best][1] - spans[best][0]) / 2        # gradual transitions: where inside the span
            p["measured_scene"] = out_spec["scenes"][best + 1]["id"]
    extra = [t for i, t in enumerate(meas) if i not in used]
    return planned, extra


def timing_rows(sb: dict, spec: dict, planned: list[dict], total_out: float, sample_ms: float) -> list[dict]:
    ref = {s["id"]: s for s in spec["scenes"]}
    ref_total = sum(_v(ref[s["ref_scene"]]["t1_ms"]) - _v(ref[s["ref_scene"]]["t0_ms"])
                    for s in sb["scenes"] if s.get("ref_scene") in ref) or 1
    rows = []
    for k, (s, p) in enumerate(zip(sb["scenes"], planned)):
        nxt = planned[k + 1] if k + 1 < len(planned) else None
        plan_ms = (nxt["boundary_ms"] if nxt else total_out) - (p["boundary_ms"] if k else 0)
        meas_ms = None
        if p["measured_ms"] is not None and (nxt is None or nxt["measured_ms"] is not None):
            meas_ms = (nxt["measured_ms"] if nxt else total_out) - p["measured_ms"]
        r = ref.get(s.get("ref_scene"))
        ref_ms = _v(r["t1_ms"]) - _v(r["t0_ms"]) if r else None
        row = {"id": s["id"], "ref": s.get("ref_scene"), "ref_ms": ref_ms, "plan_ms": round(plan_ms), "out_ms":
               None if meas_ms is None else round(meas_ms)}
        unc = (p.get("unc_ms", 0) if k else 0) + ((nxt or {}).get("unc_ms", 0))
        row["render"] = ("n/a" if meas_ms is None else "match" if abs(meas_ms - plan_ms) <= sample_ms + unc + 1
                         else "similar" if abs(meas_ms - plan_ms) <= 2 * sample_ms + unc + 1 else "differs")
        if ref_ms is not None and meas_ms is not None:
            d_share = meas_ms / total_out - ref_ms / ref_total
            row.update(delta_ms=round(meas_ms - ref_ms), d_share=round(d_share, 3))
            row["vs_ref"] = ("match" if abs(meas_ms - ref_ms) <= sample_ms + unc + 1 else
                             "similar" if abs(d_share) <= SHARE_SIMILAR else "differs")
        else:
            row["vs_ref"] = "n/a"
        rows.append(row)
    return rows


def transition_rows(sb: dict, spec: dict, planned: list[dict], out_spec: dict) -> list[dict]:
    ref = {s["id"]: s for s in spec["scenes"]}
    outs = {s["id"]: s for s in out_spec["scenes"]}
    rows = []
    for s, p in list(zip(sb["scenes"], planned))[1:]:
        r = ref.get(s.get("ref_scene"))
        ref_t = _v(r["transition_in"]["type"]) if r else None
        plan_t = (s["params"].get("transition_in") or {}).get("type", "cut")
        o = outs.get(p.get("measured_scene"))
        out_t = _v(o["transition_in"]["type"]) if o else None
        conf = o["transition_in"]["type"]["conf"] if o else 0
        sure = out_t is not None and conf >= MIN_TYPE_CONF
        rows.append({"id": s["id"], "ref": ref_t, "plan": plan_t,
                     "out": out_t if sure or out_t is None else f"{out_t}? (conf {conf})",
                     "vs_ref": grade_transition(ref_t, out_t) if ref_t and sure else "n/a",
                     "render": grade_transition(plan_t, out_t) if sure else "n/a"})
    return rows


def easing_rows(sb: dict, spec: dict, planned: list[dict], out_spec: dict, sample_ms: float) -> list[dict]:
    """Beats that took their timing from a reference element (beat.ref) with a measured ease."""
    els = {e["id"]: e for s in spec["scenes"] for e in s["elements"]}
    out_els = [e for s in out_spec["scenes"] for e in s["elements"] if _v(e["entry"]["type"]) != "none"]
    rows = []
    for s, p in zip(sb["scenes"], planned):
        for name, b in (s["params"].get("beats") or {}).items():
            e = els.get(b.get("ref") or "")
            if not e or e["entry"]["ease"]["src"] == "assumed":
                continue
            t_abs = p["start_ms"] + b["t_ms"]
            # the output element must start near the beat AND move the same way (type group + direction); otherwise
            # the beat is not separable in the output (e.g. merged with a panel moving with it) -> "n/a", not "differs"
            grp = lambda ty: "slide" if ty in ("slide", "move") else ty
            near = [x for x in out_els if abs(_v(x["entry"]["t0"]) - t_abs) <= 2 * sample_ms + 50
                    and grp(_v(x["entry"]["type"])) == grp(_v(e["entry"]["type"])) and _v(x["entry"]["dir"]) == b.get("dir", "none")]
            m = min(near, key=lambda x: abs(_v(x["entry"]["t0"]) - t_abs), default=None)
            ref_e, out_e = _v(e["entry"]["ease"]), (_v(m["entry"]["ease"]) if m else None)
            rows.append({"id": s["id"], "beat": name, "ref_el": e["id"], "ref": ref_e, "plan": b["ease"], "out": out_e,
                         "ref_t": round(_v(e["entry"]["t0"]) - _v(next(x for x in spec["scenes"] if any(
                             y["id"] == e["id"] for y in x["elements"]))["t0_ms"])),
                         "plan_t": b["t_ms"], "out_t": None if not m else round(_v(m["entry"]["t0"]) - p["start_ms"]),
                         "ref_dur": round(_v(e["entry"]["dur"])), "plan_dur": b.get("dur_ms"),
                         "out_dur": None if not m else round(_v(m["entry"]["dur"])),
                         "vs_ref": grade_ease(ref_e, out_e) if out_e and out_e != "none" else "n/a",
                         "plan_vs_ref": grade_ease(ref_e, b["ease"])})
    return rows


def palette_rows(sb: dict, spec: dict, planned: list[dict], out_spec: dict, brand: dict, out_pal: dict) -> dict:
    ref = {s["id"]: s for s in spec["scenes"]}
    outs = {s["id"]: s for s in out_spec["scenes"]}
    first_out = out_spec["scenes"][0]["id"] if out_spec["scenes"] else None
    scenes = []
    for k, (s, p) in enumerate(zip(sb["scenes"], planned)):
        o = outs.get(first_out if k == 0 else p.get("measured_scene"))
        out_bg = _v(o["bg"]["colors"])[0] if o else None
        r = ref.get(s.get("ref_scene"))
        ref_bg = _v(r["bg"]["colors"])[0] if r else None
        plan_bg = s["params"]["colors"]["bg"]
        row = {"id": s["id"], "plan_bg": plan_bg, "out_bg": out_bg, "ref_bg": ref_bg}
        if out_bg:
            row["de_plan"] = de(plan_bg, out_bg)
            row["render"] = "match" if row["de_plan"] <= DE_MATCH else "similar" if row["de_plan"] <= DE_SIMILAR else "differs"
        if out_bg and ref_bg:
            row["de_ref"] = de(ref_bg, out_bg)
            lr, lo = lab(ref_bg)[0], lab(out_bg)[0]
            row["lightness"] = "match" if (lr < 50) == (lo < 50) else "differs"
        scenes.append(row)
    brand_hex = list(dict.fromkeys(brand["colors"].values()))
    on_brand = 0.0
    glob = []
    for c in out_pal["global"][:8]:
        near = min(brand_hex, key=lambda b: de(b, c["hex"]))
        d = de(near, c["hex"])
        glob.append({"hex": c["hex"], "share": c["share"], "brand": near, "de": d})
        if d <= DE_SIMILAR:
            on_brand += c["share"]
    ref_hex = [_v(p["hex"]) for p in spec["palette"][:6]]
    ref_to_out = [min(de(rh, g["hex"]) for g in glob) for rh in ref_hex] if glob else []
    return {"scenes": scenes, "output": glob, "on_brand_share": round(on_brand, 3),
            "ref_min_de": round(sum(ref_to_out) / len(ref_to_out), 1) if ref_to_out else None}


# contact sheet -----------------------------------------------------------------------------------------------
def _grab(video: Path, t_ms: float):
    import cv2
    import numpy as np
    p = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t_ms / 1000:.3f}", "-i", str(video), "-frames:v", "1",
                        "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True)
    return cv2.imdecode(np.frombuffer(p.stdout, np.uint8), cv2.IMREAD_COLOR) if p.stdout else None


def _tile(img, label: str):
    import cv2
    import numpy as np
    t = np.full((TILE + LABEL_H, TILE, 3), 32, np.uint8)
    if img is not None:
        h, w = img.shape[:2]
        s = min(TILE / w, TILE / h)
        im = cv2.resize(img, (max(1, int(w * s)), max(1, int(h * s))), interpolation=cv2.INTER_AREA)
        y, x = LABEL_H + (TILE - im.shape[0]) // 2, (TILE - im.shape[1]) // 2
        t[y:y + im.shape[0], x:x + im.shape[1]] = im
    cv2.putText(t, label, (6, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (235, 235, 235), 1, cv2.LINE_AA)
    return t


def sheets(pairs: list[tuple], qdir: Path) -> list[Path]:
    """Rows of [REF | OUT] pairs, two pairs per row, two rows per sheet (<= 4 scenes, 1500 px wide), max 3 sheets."""
    import cv2
    import numpy as np
    for old in qdir.glob("compare-*.jpg"):
        old.unlink()
    out = []
    per = 4
    for n, i in enumerate(range(0, min(len(pairs), 3 * per), per)):
        rows = []
        chunk = pairs[i:i + per]
        for j in range(0, len(chunk), 2):
            cells = []
            for ref_t, out_t in chunk[j:j + 2]:
                cells += [ref_t, np.full((TILE + LABEL_H, 4, 3), 90, np.uint8), out_t,
                          np.full((TILE + LABEL_H, 3 * GAP, 3), 0, np.uint8)]
            rows.append(np.hstack(cells))
        w = max(r.shape[1] for r in rows)
        rows = [np.pad(r, ((0, GAP), (0, w - r.shape[1]), (0, 0))) for r in rows]
        p = qdir / f"compare-{n + 1}.jpg"
        write_atomic(p, cv2.imencode(".jpg", np.vstack(rows), [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes())
        out.append(p)
    return out


# report ------------------------------------------------------------------------------------------------------
def _count(rows: list[dict], key: str) -> dict:
    c = {"match": 0, "similar": 0, "differs": 0, "n/a": 0}
    for r in rows:
        c[r.get(key, "n/a")] += 1
    return c


def verdict(t: list, tr: list, ez: list, pal: dict, n_ref: int, n_out: int, retimed: bool) -> dict:
    matched, similar, differs, intended = [], [], [], []
    (matched if n_ref == n_out else differs).append(f"scene count: reference {n_ref}, output {n_out} (measured)")
    for label, rows, key in (("render timing vs storyboard", t, "render"), ("transition type vs reference", tr, "vs_ref"),
                             ("transitions rendered as planned", tr, "render"), ("easing family vs reference", ez, "vs_ref"),
                             ("background vs planned brand colour", pal["scenes"], "render"),
                             ("background lightness vs reference", pal["scenes"], "lightness")):
        c = _count(rows, key)
        n = c["match"] + c["similar"] + c["differs"]
        if not n:
            continue
        msg = f"{label}: {c['match']}/{n} match" + (f", {c['similar']} similar" if c["similar"] else "") + \
              (f", {c['differs']} differ" if c["differs"] else "") + \
              (f" ({c['n/a']} not measurable in the output)" if c["n/a"] else "")
        (matched if c["match"] == n else similar if not c["differs"] else differs).append(msg)
    c = _count(t, "vs_ref")
    n = c["match"] + c["similar"] + c["differs"]
    if n:
        msg = (f"scene timing vs reference: {c['match']}/{n} exact, {c['similar']} same share of the total "
               f"(within {int(SHARE_SIMILAR * 100)} points)" + (f", {c['differs']} differ" if c["differs"] else ""))
        if retimed and not c["differs"] and c["similar"]:
            msg += " - retimed on purpose (--duration-ms / narration)"
        (matched if c["match"] == n else similar if not c["differs"] else differs).append(msg)
    if pal["ref_min_de"] is not None:
        intended.append(f"palette vs reference: mean Delta E {pal['ref_min_de']} from each reference colour to the "
                        f"nearest output colour (brand swap; originality)")
    intended.append(f"output palette on brand: {round(pal['on_brand_share'] * 100)}% of pixels within Delta E "
                    f"{DE_SIMILAR:g} of a brand colour")
    return {"matched": matched, "similar": similar, "differs": differs, "intended": intended}


def report_md(name: str, fmt: str, preview: bool, data: dict) -> str:
    v, t, tr, ez, pal = data["verdict"], data["timing"], data["transitions"], data["easing"], data["palette"]
    L = [f"# Compare: {name} ({fmt}{' preview' if preview else ''})", "",
         f"Reference: {data['ref']['file']}, {fmt_ms(data['ref']['dur_ms'])}, {data['ref']['scenes']} scenes. "
         f"Output: {data['out']['file']}, {fmt_ms(data['out']['dur_ms'])}, {data['out']['scenes']} scenes "
         "(both measured by the same analyzer).", "", "## What matched"]
    L += [f"- {x}" for x in v["matched"]] or ["- nothing exactly"]
    L += ["", "## Only similar"] + ([f"- {x}" for x in v["similar"]] or ["- none"])
    L += ["", "## Differs"] + ([f"- {x}" for x in v["differs"]] or ["- none"])
    L += ["", "## Different on purpose"] + [f"- {x}" for x in v["intended"]]
    L += ["", "## Scenes (ms)", "| id | ref | ref dur | planned | measured | delta | share delta | vs ref | render |",
          "|---|---|---|---|---|---|---|---|---|"]
    L += [f"| {r['id']} | {r['ref']} | {r['ref_ms']} | {r['plan_ms']} | {r['out_ms']} | {r.get('delta_ms', '')} | "
          f"{r.get('d_share', '')} | {r['vs_ref']} | {r['render']} |" for r in t]
    L += ["", "## Transitions", "| into | reference | planned | measured | vs ref | render |", "|---|---|---|---|---|---|"]
    L += [f"| {r['id']} | {r['ref']} | {r['plan']} | {r['out']} | {r['vs_ref']} | {r['render']} |" for r in tr]
    if ez:
        L += ["", "## Easing (beats timed from a reference element)",
              "| beat | ref element | ref ease @t | planned @t | measured @t | vs ref |", "|---|---|---|---|---|---|"]
        L += [f"| {r['id']}.{r['beat']} | {r['ref_el']} | {r['ref']} @{r['ref_t']} | {r['plan']} @{r['plan_t']} | "
              + (f"{r['out']} @{r['out_t']}" if r["out"] else "not separable") + f" | {r['vs_ref']} |" for r in ez]
    L += ["", "## Backgrounds (Lab Delta E, CIE76)", "| id | planned | measured | dE plan | reference | dE ref | lightness |",
          "|---|---|---|---|---|---|---|"]
    L += [f"| {r['id']} | {r['plan_bg']} | {r['out_bg']} | {r.get('de_plan', '')} | {r['ref_bg']} | {r.get('de_ref', '')} | "
          f"{r.get('lightness', '')} |" for r in pal["scenes"]]
    if data["extra_cuts"]:
        L += ["", "Extra boundaries measured in the output (strong in-scene motion or a missed plan): "
              + ", ".join(fmt_ms(x) for x in data["extra_cuts"])]
    L += ["", f"Sheets (REF left, OUT right per scene): {', '.join(data['sheets'])}",
          f"n/a = not measurable in the output (merged with nearby motion, or type confidence < {MIN_TYPE_CONF}).",
          "Thresholds: timing match = within one analysis sample; similar = same share of total within 5 points; "
          f"colour match dE <= {DE_MATCH:g}, similar <= {DE_SIMILAR:g}; easing similar = same in/out mode."]
    return "\n".join(L) + "\n"


def run(name: str, fmt: str | None = None, preview: bool = False, force: bool = False, video_out: bool = False) -> dict:
    from engine import brand as br
    if fmt and fmt not in compose.FORMATS:
        raise CliError(f"--format must be one of {', '.join(compose.FORMATS)}", "usage", 2)
    pdir, _ = proj.load(name)
    spath, sbp = pdir / "analysis" / "motion-spec.json", pdir / "storyboard" / "storyboard.json"
    if not spath.exists():
        raise CliError(f"no motion spec in {name}", "not_found", fix=f"clonemotion analyze <video> --project {name}")
    if not sbp.exists():
        raise CliError(f"no storyboard in {name}", "not_found", fix=f"clonemotion storyboard {name}")
    spec, sb = read_json(spath), read_json(sbp)
    _, brand = br.load(name)
    fmt = fmt or compose.fmt_of(sb["aspect"])
    tag = fmt + ("-preview" if preview else "")
    video = pdir / "render" / tag / f"{name}_{fmt}{'_preview' if preview else ''}.mp4"
    if not video.exists() or not video.with_suffix(".json").exists():
        raise CliError(f"no render at {video.relative_to(pdir)}", "not_found",
                       fix=f"clonemotion render {name}{' --preview' if preview else ''} --format {fmt}")
    sidecar = read_json(video.with_suffix(".json"))
    qdir = pdir / "qa" / tag
    log(f"[compare] measuring {video.name} with the analyzer")
    meas = measure(video, qdir, force)
    out_spec = meas["spec"]
    meta = read_json(qdir / "analysis" / "meta.json")
    sample_ms = 1000 / meta["analysis"]["rate"]
    total_out = sidecar["duration_ms"]
    pl = compose.plan(sb, sidecar["fps"])
    if [[c["id"], c["start_f"], c["frames"], c["mode"]] for c in pl["clips"]] != sidecar["clips"]:
        raise CliError("the storyboard changed since this render", "stale_render",
                       fix=f"clonemotion render {name}{' --preview' if preview else ''} --format {fmt}")
    planned, extra = boundaries(pl, out_spec, read_json(qdir / "analysis" / "scenes.json"))
    t = timing_rows(sb, spec, planned, total_out, sample_ms)
    tr = transition_rows(sb, spec, planned, out_spec)
    ez = easing_rows(sb, spec, planned, out_spec, sample_ms)
    pal = palette_rows(sb, spec, planned, out_spec, brand, meas["palette"])
    ref_files = {s["id"]: s.get("file") for s in read_json(pdir / "analysis" / "scenes.json")["scenes"]}
    import cv2
    pairs = []
    for s, row, p in zip(sb["scenes"], t, planned):
        r = s.get("ref_scene")
        ref_img = cv2.imread(str(pdir / ref_files[r])) if r and ref_files.get(r) else None
        m = re.search(r"_(\d+)ms\.jpg$", ref_files.get(r) or "") if r else None
        ref_rest = int(m.group(1)) if m else 0
        rest = p["start_ms"] + max(0, row["plan_ms"] - min(300, 0.1 * row["plan_ms"]))
        pairs.append((_tile(ref_img, f"REF {r or '-'} {ref_rest / 1000:.2f}s"),
                      _tile(_grab(video, rest), f"OUT {s['id']} {rest / 1000:.2f}s {s['template'][:14]}")))
    sheet_files = [str(f.relative_to(pdir)) for f in sheets(pairs, qdir)]
    retimed = bool(sb.get("target_ms")) or any(s.get("visual_ms") for s in sb["scenes"])
    data = {"v": f"compare/{COMPARE_VERSION}", "ref": {"file": spec["source"]["file"], "dur_ms": _v(spec["video"]["dur_ms"]),
                                                      "scenes": len(spec["scenes"])},
            "out": {"file": str(video.relative_to(pdir)), "dur_ms": total_out, "scenes": len(out_spec["scenes"])},
            "timing": t, "transitions": tr, "easing": ez, "palette": pal,
            "extra_cuts": [round(x) for x in extra], "sheets": sheet_files}
    data["verdict"] = verdict(t, tr, ez, pal, len(spec["scenes"]), len(out_spec["scenes"]), retimed)
    write_json(qdir / "compare.json", data)
    md = report_md(name, fmt, preview, data)
    write_atomic(qdir / "compare.md", md)
    out = {"ok": True, "cmd": "compare", "project": name, "format": fmt, "preview": preview,
           "report": str((qdir / "compare.md").relative_to(pdir)), "json": str((qdir / "compare.json").relative_to(pdir)),
           "sheets": sheet_files, "measured": meas["computed"] or "cached",
           "verdict": {k: len(v) for k, v in data["verdict"].items()}, "summary": data["verdict"]}
    if video_out:
        from engine import compare_video
        out["video"] = compare_video.render(pdir, qdir, pdir / spec["source"]["file"], video, sb, spec, planned, data, force)
    return out

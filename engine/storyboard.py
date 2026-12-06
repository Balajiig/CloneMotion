"""clonemotion storyboard: deterministic draft that maps each reference scene onto a template.

From the motion spec it takes only timing, structure, easing, entry direction and layout ratios. Colours, fonts,
assets and copy come from the brand profile. Writes storyboard/draft.json + draft.md + mapping.json every run, and
storyboard/storyboard.json only when absent (or --force): that file is Claude's to edit (workflows/storyboard.md).
"""
from __future__ import annotations

import json
import re

from engine import brand as br
from engine import project as proj
from engine.common import ROOT, CliError, fmt_ms, read_json, sha1_str, write_atomic, write_json

STORYBOARD_VERSION = "1"
AMBIENT = 0.03          # default scene drift; holds stay alive (set 0 in storyboard.json for none)
ASPECTS = ("16:9", "9:16", "1:1")
TEMPLATES = ROOT / "templates"
EASE_RE = re.compile(r"^(none|linear|(power[0-4]|sine|expo|circ|back|elastic|bounce)\.(in|out|inOut))$")
BEAT_TYPES = {"fade": "fade", "slide": "slide", "move": "move", "scale": "scale", "pop": "pop", "wipe": "wipe",
              "mask": "wipe", "draw": "draw"}
KEEP_TYPES = {"draw", "pop", "wipe"}
DIRS = {"none", "left", "right", "up", "down", "in", "out"}
TRANSITIONS = {"none", "cut", "fade", "dissolve", "wipe", "slide", "push", "zoom", "mask", "other"}


def templates() -> dict[str, dict]:
    out = {}
    for d in sorted(TEMPLATES.iterdir()):
        if (d / "template.json").is_file():
            out[d.name] = read_json(d / "template.json")
    return out


# reference scene features ------------------------------------------------------------------------------------
def _area(e: dict) -> float:
    return e["bbox_norm"]["v"][2] * e["bbox_norm"]["v"][3]


def text_element(scene: dict) -> dict | None:
    texts = [e for e in scene["elements"] if "text" in e]
    return max(texts, key=lambda e: (e["role"]["v"] == "headline", _area(e)), default=None)


def mover(scene: dict) -> dict | None:
    ms = [e for e in scene["elements"] if "text" not in e and e["entry"]["type"]["v"] in BEAT_TYPES]
    return max(ms, key=_area, default=None)


def pick_template(scene: dict, i: int, n: int) -> tuple[str, str]:
    roles = {e["role"]["v"] for e in scene["elements"]}
    if n > 1 and i == n - 1:
        return "call-to-action", "last scene closes the video"
    for role, tpl in (("logo", "logo-reveal"), ("product", "product-showcase"), ("image", "image-reveal")):
        if role in roles:
            return tpl, f"reference has a {role} element"
    m = mover(scene)
    shapes = [e for e in scene["elements"] if "text" not in e]
    if scene["transition_in"]["type"]["v"] == "zoom" or (m and m["entry"]["type"]["v"] == "scale" and _area(m) >= 0.1):
        return "zoom-transition", "reference zooms (zoom transition or a large scale-in)"
    small = sorted(_area(e) for e in shapes if _area(e) < 0.02)
    if len(small) >= 3 and small[-1] <= 2.5 * small[0] and text_element(scene):
        return "icon-animation", f"{len(small)} similar small elements beside text (icon row)"
    if len(shapes) >= 3:
        return "floating-elements", f"{len(shapes)} decorative elements around the copy"
    if m and m["role"]["v"] == "shape" and m["entry"]["type"]["v"] in ("pop", "scale", "draw"):
        return "shape-animation", f"shape {m['id']} {m['entry']['type']['v']}s in"
    if m:
        w, h = m["bbox_norm"]["v"][2:]
        horiz = m["entry"]["dir"]["v"] in ("left", "right")
        if horiz and w >= 2 * h and m["entry"]["type"]["v"] in ("slide", "wipe", "move"):
            return "image-reveal", f"wide element {m['id']} enters {m['entry']['dir']['v']} (split reveal)"
        if w * h >= 0.02:
            return "product-showcase", f"large element {m['id']} {m['entry']['type']['v']}s in"
    return "kinetic-typography", "text-led scene"


def _beat_from(el: dict, scene_t0: int, dur_ms: int, default: dict) -> dict | None:
    en = el["entry"]
    typ = BEAT_TYPES.get(en["type"]["v"])
    if not typ:
        return None
    if default["type"] in KEEP_TYPES:            # template signature effect keeps its type; reference gives timing
        typ = default["type"]
    t = int(round(min(max(en["t0"]["v"] - scene_t0, 0), dur_ms - 1)))
    d = int(round(min(en["dur"]["v"], dur_ms - t)))
    ease = en["ease"]["v"] if EASE_RE.match(en["ease"]["v"]) and en["ease"]["v"] != "none" else default["ease"]
    srcs = {en["t0"]["src"], en["ease"]["src"], en["type"]["src"]}
    src = "assumed" if "assumed" in srcs else "inferred" if "inferred" in srcs else "measured"
    b = {"type": typ, "t_ms": t, "dur_ms": d, "ease": ease,
         "dir": "none" if typ == "fade" else en["dir"]["v"] if en["dir"]["v"] in DIRS and en["dir"]["v"] != "none"
         else default.get("dir", "none"),
         "ref": el["id"], "src": src, "conf": round(min(en["t0"]["conf"], en["ease"]["conf"]), 2)}
    path = el.get("path") or []
    if en["type"]["v"] == "move" and len(path) >= 2:
        b["path"] = [[round(path[0]["x"], 3), round(path[0]["y"], 3)], [round(path[-1]["x"], 3), round(path[-1]["y"], 3)]]
    return b


def _default_beat(d: dict, dur_ms: int) -> dict:
    b = {"type": d["type"], "t_ms": int(round(d["t"] * dur_ms)), "dur_ms": int(round(d["dur"] * dur_ms)),
         "ease": d["ease"], "dir": d.get("dir", "none"), "src": "assumed", "conf": 0.3}
    if d.get("path"):
        b["path"] = d["path"]
    return b


def beats(meta: dict, scene: dict, dur_ms: int) -> dict:
    t0 = scene["t0_ms"]["v"]
    sources = {"text": text_element(scene), "mover": mover(scene)}
    for role in ("logo", "product", "image"):          # product/image may borrow the main mover; a logo may not
        own = next((e for e in scene["elements"] if e["role"]["v"] == role), None)
        sources[role] = own or (sources["mover"] if role != "logo" else None)
    out, used = {}, set()
    for name, d in meta["beats"].items():
        el = sources.get(d.get("from", ""))
        b = _beat_from(el, t0, dur_ms, d) if el is not None and el["id"] not in used else None
        if b:
            used.add(el["id"])
        out[name] = b or _default_beat(d, dur_ms)
    return out


# copy --------------------------------------------------------------------------------------------------------
def _fit(text: str, n: int) -> str:
    if len(text) <= n:
        return text
    cut = text[:n + 1].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return cut or text[:n]


class CopyPool:
    """Rotates brand lines (headline, tagline, bullets) so consecutive scenes do not repeat."""

    def __init__(self, brand: dict):
        m = brand["messaging"]
        self.lines = [m["headline"], m["tagline"], *(m.get("bullets") or [])]
        self.bullets = list(m.get("bullets") or [])
        self.i = 0

    def next(self, exclude: tuple = ()) -> str:
        for _ in range(len(self.lines)):
            s = self.lines[self.i % len(self.lines)]
            self.i += 1
            if s not in exclude:
                return s
        return self.lines[0]


def copy_for(tpl: str, meta: dict, brand: dict, pool: CopyPool) -> dict:
    slots = meta["copy"]
    c: dict[str, str] = {}
    if tpl == "call-to-action":
        c = {"headline": brand["messaging"]["tagline"], "cta": brand["cta"]["text"]}
    elif tpl == "logo-reveal":
        c = {"tagline": brand["messaging"]["tagline"]}
    elif tpl == "icon-animation":
        bullets = (pool.bullets or [pool.next()])[:3]
        c = {"headline": pool.next(tuple(bullets)), **{f"i{k + 1}": b for k, b in enumerate(bullets)}}
    elif tpl == "product-showcase":
        bullets = pool.bullets[:3]
        c = {"headline": pool.next(tuple(bullets)), **{f"b{k + 1}": b for k, b in enumerate(bullets)}}
    else:
        c = {"headline": pool.next()}
        if "sub" in slots:
            c["sub"] = pool.next((c["headline"],))
    return {k: _fit(v, slots[k]["max"]) for k, v in c.items() if k in slots}


ICON_WORDS = (("clock", r"hour|day|time|minute|week|fresh|morning|today"), ("leaf", r"natur|organic|plant|farm|green|leaf|fruit"),
              ("drop", r"water|juice|drink|liquid|pour|press"), ("bolt", r"fast|quick|power|energy|instant"),
              ("box", r"box|ship|deliver|crate|pack|bottle|refill"), ("heart", r"love|care|health|kind"),
              ("star", r"best|award|top|quality|premium"), ("arrow", r"next|grow|go|move|up"))


def icons_for(copy: dict) -> list[str]:
    """One built-in icon per label, by keyword (first match not used yet), else check/spark/star."""
    out = []
    for k in ("i1", "i2", "i3"):
        if not copy.get(k):
            continue
        hit = next((n for n, rx in ICON_WORDS if n not in out and re.search(rx, copy[k].lower())), None)
        out.append(hit or next(n for n in ("check", "spark", "star", "arrow") if n not in out))
    return out


def narration_for(copy: dict) -> str:
    """Default narration line from the scene copy (Claude rewrites it in storyboard.json)."""
    parts = []
    for v in copy.values():
        v = v.strip()
        if v and v not in parts:
            parts.append(v if re.search(r"[.!?]$", v) else v + ".")
    return _fit(" ".join(parts), 400)


# draft -------------------------------------------------------------------------------------------------------
def draft(name: str, spec: dict, brand: dict, aspect: str) -> tuple[dict, dict]:
    tmpls = templates()
    cmap = br.map_colors(spec, brand)
    pool = CopyPool(brand)
    n = len(spec["scenes"])
    scenes, mapping = [], {"v": f"mapping/{STORYBOARD_VERSION}", "ref_roles": cmap["ref_roles"], "scenes": [],
                           "warnings": list(cmap["warnings"])}
    counters = {"image": 0, "product": 0}
    for i, sc in enumerate(spec["scenes"]):
        tpl, why = pick_template(sc, i, n)
        meta = tmpls[tpl]
        dur = max(200, int(round(sc["t1_ms"]["v"] - sc["t0_ms"]["v"])))
        col = cmap["scenes"][sc["id"]]
        te = text_element(sc)
        fonts = {"headline": br.font_role(te["text"]["font_class"]["v"] if te else None, "headline", brand),
                 "body": "body", "cta": "heading"}
        assets = {}
        for slot in meta["assets"]:
            k = counters.get(slot, 0)
            path = br.asset_for(slot, brand, k, br.is_dark(col["bg"]))
            if path:
                assets[slot] = path
                if slot in counters:
                    counters[slot] += 1
            elif meta["assets"][slot].get("required"):
                mapping["warnings"].append(f"B{i + 1}: brand has no {slot} asset for {tpl}")
        ti = sc["transition_in"]
        trans = {"type": ti["type"]["v"] if ti["type"]["v"] in TRANSITIONS else "cut",
                 "dur_ms": int(min(5000, ti["dur_ms"]["v"]))}
        if EASE_RE.match(ti["ease"]["v"]):
            trans["ease"] = ti["ease"]["v"]
        if ti["dir"]["v"] in DIRS:
            trans["dir"] = ti["dir"]["v"]
        params = {"colors": {k: col[k] for k in ("bg", "text", "primary", "accent")}, "fonts": fonts, "assets": assets,
                  "transition_in": trans, "beats": beats(meta, sc, dur),
                  "seed": int(sha1_str(name, f"B{i + 1}")[:8], 16) & 0x7FFFFFFF, "ambient": AMBIENT}
        if te:
            bb = te["bbox_norm"]["v"]
            params["layout"] = {"align": te["text"]["align"]["v"] if te["text"]["align"]["v"] in ("left", "center", "right")
                                else "center", "y": round(min(0.9, max(0.1, bb[1] + bb[3] / 2)), 3)}
        copy = copy_for(tpl, meta, brand, pool)
        if tpl == "icon-animation":
            params["icons"] = icons_for(copy)
        scenes.append({"id": f"B{i + 1}", "ref_scene": sc["id"], "template": tpl, "params": params,
                       "copy": copy, "duration_ms": dur, "narration": {"text": narration_for(copy)}})
        mapping["scenes"].append({"id": f"B{i + 1}", "ref": sc["id"], "template": tpl, "why": why,
                                  "ref_bg": col["ref_bg"], "bg": col["bg"], "contrast": col["contrast"]})
    sb = {"v": "storyboard/1", "project": name, "aspect": aspect, "fps": 30, "scenes": scenes}
    return sb, mapping


def draft_md(sb: dict, mapping: dict) -> str:
    from engine.compose import plan
    lines = [f"# Storyboard draft ({sb['aspect']}, {plan(sb, 30)['duration_ms'] / 1000:g} s composed)", "",
             "| id | ref | template | dur | beats (t+dur ease dir, src) | colours bg/text | copy |", "|---|---|---|---|---|---|---|"]
    for s, m in zip(sb["scenes"], mapping["scenes"]):
        bt = "<br>".join(f"{k}: {b['type']} {b['t_ms']}+{b['dur_ms']} {b['ease']}"
                         + (f" {b['dir']}" if b.get("dir", "none") != "none" else "") + f" ({b['src'][:4]}"
                         + (f" {b['ref']})" if b.get("ref") else ")") for k, b in s["params"]["beats"].items())
        cp = "<br>".join(f"{k}: {v}" for k, v in s["copy"].items())
        c = s["params"]["colors"]
        lines.append(f"| {s['id']} | {s['ref_scene']} | {s['template']} | {fmt_ms(s['duration_ms'])} | {bt} "
                     f"| {c['bg']}/{c['text']} ({m['contrast']}) | {cp} |")
    lines += ["", "Why: " + "; ".join(f"{m['id']} {m['why']}" for m in mapping["scenes"])]
    if mapping["warnings"]:
        lines += ["", "Warnings: " + "; ".join(mapping["warnings"])]
    lines += ["", "src: measured/inferred = timing from the reference element (ref), assumed = template default.",
              "Copy is a placeholder from brand messaging: rewrite it in storyboard.json (workflows/storyboard.md)."]
    return "\n".join(lines) + "\n"


def retime(sb: dict, target_ms: int, fps: int = 30) -> dict:
    """Scale scene holds so the composed video (sum of scenes minus transition overlaps) lasts target_ms.
    Beats keep their reference timing (clamped inside shorter scenes)."""
    from engine.compose import IN_PAGE, XFADE, frames, plan
    overlap = plan(sb, fps)
    over_f = sum(c["overlap_f"] for c in overlap["clips"])
    durs = [frames(s["duration_ms"], fps) for s in sb["scenes"]]
    want = frames(target_ms, fps) + over_f
    if want < 7 * len(durs):
        raise CliError(f"--duration-ms {target_ms} too short for {len(durs)} scenes", "usage", 2)
    new = [max(7, int(round(d * want / sum(durs)))) for d in durs]
    new[-1] += want - sum(new)
    for s, f in zip(sb["scenes"], new):
        s["duration_ms"] = int(round(f * 1000 / fps))
        for b in s["params"]["beats"].values():
            b["t_ms"] = min(b["t_ms"], s["duration_ms"] - 1)
            b["dur_ms"] = min(b["dur_ms"], s["duration_ms"] - b["t_ms"])
        tr = s["params"].get("transition_in")
        if tr and tr["type"] in IN_PAGE | set(XFADE):
            tr["dur_ms"] = min(tr["dur_ms"], s["duration_ms"] - 50)
    return sb


def run(name: str, aspect: str = "16:9", force: bool = False, duration_ms: int | None = None) -> dict:
    if aspect not in ASPECTS:
        raise CliError(f"aspect must be one of {', '.join(ASPECTS)}", "usage", 2)
    pdir, _ = proj.load(name)
    spath = pdir / "analysis" / "motion-spec.json"
    if not spath.exists():
        raise CliError(f"no motion spec in {name}", "not_found", fix=f"clonemotion analyze <video> --project {name}")
    bdir, brand = br.load(name)
    errs, _ = br.check_profile(brand, bdir)
    if errs:
        raise CliError(f"brand profile has {len(errs)} error(s): {errs[0]['path']} {errs[0]['msg']}", "bad_brand",
                       fix=f"clonemotion brand validate {name}")
    sb, mapping = draft(name, read_json(spath), brand, aspect)
    if duration_ms:
        sb = retime(sb, duration_ms)
        sb["target_ms"] = int(duration_ms)
    sdir = pdir / "storyboard"
    text = json.dumps(sb, indent=1, ensure_ascii=False) + "\n"
    old = (sdir / "draft.json").read_text() if (sdir / "draft.json").exists() else None
    if old != text:
        write_atomic(sdir / "draft.json", text)
        write_json(sdir / "mapping.json", mapping)
        write_atomic(sdir / "draft.md", draft_md(sb, mapping))
    final = sdir / "storyboard.json"
    wrote = force or not final.exists()
    if wrote:
        write_atomic(final, text)
    from engine import validate
    try:
        errors = validate.storyboard_errors(sb, brand, bdir, read_json(spath))
        checked = True
    except CliError:
        errors, checked = validate.storyboard_semantic(sb, brand, bdir, read_json(spath)), False
    return {"ok": not errors, "cmd": "storyboard", "project": name, "aspect": aspect,
            "draft": "storyboard/draft.json", "table": "storyboard/draft.md", "changed": old != text,
            "storyboard": "storyboard/storyboard.json", "storyboard_written": wrote, "schema_checked": checked,
            "scenes": [[s["id"], s["ref_scene"], s["template"], s["duration_ms"]] for s in sb["scenes"]],
            "warnings": mapping["warnings"], "errors": errors}

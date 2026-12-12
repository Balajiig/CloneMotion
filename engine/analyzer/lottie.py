"""Lottie input (.json / .lottie): the file holds the keyframes, so timing and easing are read, not estimated.

parse()   -> compact analysis/lottie.json: comp (fr, ip, op, w, h), markers, and per layer its in/out points and one
             track per animated transform property: segments [t0_ms, t1_ms, v0, v1, ease] in comp time.
to_spec() -> motion-spec.json (schemas/motion-spec.schema.json). Keyframe times, values and bezier handles are
             src measured, conf 1.0. Derived summaries (entry/exit type of a multi-segment chain, boxes under a parent
             transform, colours shares) carry a lower conf and say why in `note`.
Text layers keep only their font size: Lottie text strings are never copied (rule 2).
"""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

from engine.analyzer.easing import MODELS
from engine.common import ANALYZER_VERSION, CliError

LOTTIE_VERSION = "1"
KINDS = {0: "precomp", 1: "solid", 2: "image", 3: "null", 4: "shape", 5: "text"}
PROPS = {"o": "opacity", "p": "position", "s": "scale", "r": "rotation", "px": "x", "py": "y", "trim": "draw"}
BEZ_TOL = 0.02          # handles within this of a GSAP ease's cubic-bezier -> report the GSAP name


def load(path: Path) -> dict:
    """Read a .json Lottie or the first animation of a dotLottie (.lottie zip)."""
    try:
        if path.suffix.lower() == ".lottie":
            with zipfile.ZipFile(path) as z:
                names = z.namelist()
                first = None
                if "manifest.json" in names:
                    anims = json.loads(z.read("manifest.json")).get("animations") or []
                    if anims and f"animations/{anims[0].get('id')}.json" in names:
                        first = f"animations/{anims[0]['id']}.json"
                first = first or next((n for n in sorted(names) if n.startswith("animations/") and n.endswith(".json")), None)
                if first is None:
                    raise CliError(f"{path.name}: no animations/*.json inside", "bad_input")
                doc = json.loads(z.read(first))
        else:
            doc = json.loads(path.read_text())
    except (OSError, ValueError, zipfile.BadZipFile) as e:
        raise CliError(f"{path.name}: not a readable Lottie file ({e})", "bad_input") from e
    if not isinstance(doc, dict) or not all(k in doc for k in ("fr", "ip", "op", "w", "h", "layers")):
        raise CliError(f"{path.name}: not a Lottie animation (needs fr, ip, op, w, h, layers)", "bad_input")
    return doc


def is_lottie(path: Path) -> bool:
    return path.suffix.lower() in (".json", ".lottie")


# keyframes -----------------------------------------------------------------------------------------------------
def _first(v):
    return v[0] if isinstance(v, list) and v else v


def _vals(v) -> list[float]:
    v = v if isinstance(v, list) else [v]
    return [round(float(x), 4) for x in v]


def ease_name(o: dict | None, i: dict | None, hold: bool = False) -> str:
    """Segment easing from the out handle of keyframe k and the in handle of keyframe k+1."""
    if hold:
        return "steps(1)"
    if not o or not i:
        return "linear"
    x1, y1, x2, y2 = (float(_first(o.get("x", 0))), float(_first(o.get("y", 0))),
                      float(_first(i.get("x", 1))), float(_first(i.get("y", 1))))
    if abs(x1 - y1) < 1e-3 and abs(x2 - y2) < 1e-3:
        return "linear"
    for name, (_, _, bz) in MODELS.items():
        if bz and max(abs(a - b) for a, b in zip((x1, y1, x2, y2), bz)) <= BEZ_TOL:
            return name
    f = lambda v: f"{round(v, 3):g}"
    return f"cubic-bezier({f(x1)},{f(y1)},{f(x2)},{f(y2)})"


def segments(prop: dict, fr: float, st: float = 0.0, sr: float = 1.0, ip: float = 0.0) -> list[list] | None:
    """Animated property -> [[t0_ms, t1_ms, v0, v1, ease], ...] in comp ms from the comp in-point; None if static."""
    if not isinstance(prop, dict) or not prop.get("a") or not isinstance(prop.get("k"), list):
        return None
    kfs = [k for k in prop["k"] if isinstance(k, dict) and "t" in k]
    out = []
    ms = lambda t: round((st + float(t) * sr - ip) * 1000.0 / fr, 2)
    for a, b in zip(kfs, kfs[1:]):
        v0 = a.get("s")
        v1 = b.get("s", a.get("e"))          # old exports keep the end value on the start keyframe
        if v0 is None or v1 is None:
            continue
        out.append([ms(a["t"]), ms(b["t"]), _vals(v0), _vals(v1), ease_name(a.get("o"), b.get("i"), bool(a.get("h")))])
    return out or None


def static(prop, default):
    if not isinstance(prop, dict):
        return default
    k = prop.get("k", default)
    if prop.get("a") and isinstance(k, list) and k and isinstance(k[0], dict):
        k = k[0].get("s", default)
    return _vals(k)


def _trim(shapes: list) -> dict | None:
    for s in shapes or []:
        if s.get("ty") == "tm":
            return s
        if s.get("ty") == "gr":
            t = _trim(s.get("it"))
            if t:
                return t
    return None


def _size(layer: dict, assets: dict) -> tuple[list[float] | None, list[float]]:
    """Content size (w, h) in layer units + content centre offset; None when not knowable from the file."""
    ty = layer.get("ty")
    if ty == 1:
        return [float(layer.get("sw", 0)), float(layer.get("sh", 0))], [layer.get("sw", 0) / 2, layer.get("sh", 0) / 2]
    if ty in (0, 2):
        a = assets.get(layer.get("refId"), {})
        w, h = layer.get("w", a.get("w")), layer.get("h", a.get("h"))
        return ([float(w), float(h)], [w / 2, h / 2]) if w and h else (None, [0, 0])
    if ty == 4:
        boxes = []

        def walk(items):
            for s in items or []:
                if s.get("ty") in ("rc", "el"):
                    sz, pos = static(s.get("s"), [0, 0]), static(s.get("p"), [0, 0])
                    boxes.append((pos[0] - sz[0] / 2, pos[1] - sz[1] / 2, pos[0] + sz[0] / 2, pos[1] + sz[1] / 2))
                elif s.get("ty") == "gr":
                    walk(s.get("it"))
        walk(layer.get("shapes"))
        if boxes:
            x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
            x1, y1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
            return [x1 - x0, y1 - y0], [(x0 + x1) / 2, (y0 + y1) / 2]
    return None, [0, 0]


def _colors(layer: dict) -> list[str]:
    hx = lambda c: "#" + "".join(f"{int(round(max(0, min(1, float(v))) * 255)):02x}" for v in c[:3])
    if layer.get("ty") == 1 and isinstance(layer.get("sc"), str):
        return [layer["sc"][:7].lower()]
    out = []

    def walk(items):
        for s in items or []:
            if s.get("ty") == "fl":
                c = static(s.get("c"), None)
                if c and len(c) >= 3:
                    out.append(hx(c))
            elif s.get("ty") == "gr":
                walk(s.get("it"))
    walk(layer.get("shapes"))
    return out


def parse(doc: dict) -> dict:
    fr, ip = float(doc["fr"]), float(doc["ip"])
    cms = lambda f: round((float(f) - ip) * 1000 / fr, 2)
    assets = {a.get("id"): a for a in doc.get("assets") or []}
    layers = []
    for L in doc["layers"]:
        if L.get("hd") or L.get("td"):         # hidden or used only as a matte source
            continue
        st, sr = float(L.get("st", 0)), float(L.get("sr", 1) or 1)
        ks = L.get("ks") or {}
        tracks = {}
        for k in ("o", "r", "s"):
            seg = segments(ks.get(k), fr, st, sr, ip)
            if seg:
                tracks[k] = seg
        p = ks.get("p") or {}
        if p.get("s"):                         # split position: separate x / y properties
            for k, sub in (("px", p.get("x")), ("py", p.get("y"))):
                seg = segments(sub, fr, st, sr, ip)
                if seg:
                    tracks[k] = seg
        else:
            seg = segments(p, fr, st, sr, ip)
            if seg:
                tracks["p"] = seg
        tm = _trim(L.get("shapes"))
        if tm:
            seg = segments(tm.get("e"), fr, st, sr, ip)
            if seg:
                tracks["trim"] = seg
        size, centre = _size(L, assets)
        pos = (static(p, [0, 0]) if not p.get("s") else
               [static(p.get("x"), [0])[0], static(p.get("y"), [0])[0]])
        rec = {"ind": L.get("ind"), "nm": str(L.get("nm", ""))[:40], "ty": KINDS.get(L.get("ty"), "other"),
               "parent": L.get("parent"),
               "ip_ms": max(0.0, cms(L.get("ip", ip))), "op_ms": min(cms(doc["op"]), cms(L.get("op", doc["op"]))),
               "pos": pos[:2], "anchor": static(ks.get("a"), [0, 0])[:2], "scale": static(ks.get("s"), [100, 100])[:2],
               "opacity": static(ks.get("o"), [100])[0], "size": size, "centre": [round(c, 3) for c in centre],
               "colors": _colors(L), "tracks": tracks}
        if L.get("ty") == 5:
            try:
                d = L["t"]["d"]["k"][0]["s"]
                rec["font_px"] = float(d["s"])
                rec["align"] = {0: "left", 1: "right", 2: "center"}.get(d.get("j", 0), "left")
            except (KeyError, IndexError, TypeError):
                pass
        layers.append(rec)
    return {"v": f"lottie/{LOTTIE_VERSION}", "fr": fr, "w": int(doc["w"]), "h": int(doc["h"]),
            "dur_ms": cms(doc["op"]), "frames": int(round(float(doc["op"]) - ip)),
            "markers": [[cms(m.get("tm", 0)), str(m.get("cm", ""))[:40]]
                        for m in doc.get("markers") or []],
            "layers": layers}


# spec ----------------------------------------------------------------------------------------------------------
PRIORITY = ("trim", "s", "p", "px", "py", "o", "r")
GAP_MS = 1.0


def value_at(track: list[list], t: float) -> list[float]:
    """Value of a track at t (segment ends are exact; inside a segment linear, used only for rest boxes)."""
    if t <= track[0][0]:
        return track[0][2]
    for t0, t1, v0, v1, _ in track:
        if t <= t1:
            f = 0.0 if t1 <= t0 else (t - t0) / (t1 - t0)
            return [a + (b - a) * f for a, b in zip(v0, v1)]
    return track[-1][3]


def _moving(seg) -> bool:
    return any(abs(a - b) > 1e-6 for a, b in zip(seg[2], seg[3]))


def _chain(track: list[list], start: int, step: int) -> list[list]:
    """Consecutive moving segments from index `start` going forward (step 1) or backward (-1)."""
    out = [track[start]]
    j = start + step
    while 0 <= j < len(track) and _moving(track[j]):
        a, b = (out[-1], track[j]) if step > 0 else (track[j], out[-1])
        if abs(b[0] - a[1]) > GAP_MS:
            break
        out.append(track[j])
        j += step
    return out if step > 0 else out[::-1]


def _box(L: dict, comp: dict, layers: dict, t: float) -> tuple[list[float], float, str | None]:
    """Normalised [x, y, w, h] of the layer content at time t, its conf, and a note."""
    W, H = comp["w"], comp["h"]
    tr = L["tracks"]
    pos = list(value_at(tr["p"], t)[:2]) if "p" in tr else list(L["pos"])
    if "px" in tr:
        pos[0] = value_at(tr["px"], t)[0]
    if "py" in tr:
        pos[1] = value_at(tr["py"], t)[0]
    sc = value_at(tr["s"], t)[:2] if "s" in tr else L["scale"]
    sx, sy = sc[0] / 100.0, (sc[1] if len(sc) > 1 else sc[0]) / 100.0
    conf, note = 1.0, None
    par = layers.get(L["parent"]) if L.get("parent") is not None else None
    if par is not None:
        pos = [pos[0] + par["pos"][0] - par["anchor"][0], pos[1] + par["pos"][1] - par["anchor"][1]]
        conf, note = 0.7, "parent offset applied, parent scale/rotation ignored"
    if not L["size"]:
        return [_cl(pos[0] / W, -2, 3), _cl(pos[1] / H, -2, 3), 0.0, 0.0], 0.3, "content size not in the file: position only"
    w, h = L["size"]
    cx, cy = L["centre"]
    x0 = pos[0] + (cx - w / 2 - L["anchor"][0]) * sx
    y0 = pos[1] + (cy - h / 2 - L["anchor"][1]) * sy
    return [_cl(x0 / W, -2, 3), _cl(y0 / H, -2, 3), _cl(abs(w * sx) / W, 0, 4), _cl(abs(h * sy) / H, 0, 4)], conf, note


def _cl(v: float, lo: float, hi: float) -> float:
    return round(min(hi, max(lo, v)), 4)


def _dir(dx: float, dy: float) -> str:
    if abs(dx) < 1e-6 and abs(dy) < 1e-6:
        return "none"
    return ("right" if dx > 0 else "left") if abs(dx) >= abs(dy) else ("down" if dy > 0 else "up")


def _offframe(b: list[float]) -> bool:
    return b[0] + b[2] <= 0 or b[1] + b[3] <= 0 or b[0] >= 1 or b[1] >= 1


def classify(prop: str, chain: list[list], L: dict, comp: dict, layers: dict, entry: bool) -> tuple[str, str] | None:
    """(type, dir) of a chain, or None when it is not an entry (exit) of that kind."""
    v0, v1 = chain[0][2], chain[-1][3]
    if prop == "o":
        if entry and v0[0] <= 5 < v1[0]:
            return "fade", "none"
        if not entry and v1[0] <= 5 < v0[0]:
            return "fade", "none"
        return None
    if prop == "s":
        big, small = (v1[0], v0[0]) if entry else (v0[0], v1[0])
        if abs(small) < 0.5 * abs(big):
            peak = max(max(abs(x) for x in s[3][:1]) for s in chain[:-1]) if len(chain) > 1 else 0
            return ("pop" if entry and peak > abs(big) * 1.02 else "scale"), "none"
        return None
    if prop == "trim":
        return ("draw", "none") if entry and v1[0] > v0[0] else None
    if prop == "r":
        return "rotate", "cw" if v1[0] > v0[0] else "ccw"
    k = {"p": slice(0, 2), "px": slice(0, 1), "py": slice(0, 1)}[prop]
    d = [b - a for a, b in zip(v0[k], v1[k])]
    dx, dy = (d[0], d[1]) if prop == "p" else ((d[0], 0.0) if prop == "px" else (0.0, d[0]))
    far = _box(L, comp, layers, chain[0][0] if entry else chain[-1][1])[0]
    return ("slide" if _offframe(far) else "move"), _dir(dx, dy)


def _motion(chain_info, kind: str, t: float) -> dict:
    from engine.analyzer.spec import ev
    if chain_info is None:
        if kind == "cut":
            return {"type": ev("cut", "measured", 1.0), "t0": ev(round(t, 2), "measured", 1.0), "dur": ev(0, "measured", 1.0),
                    "ease": ev("none", "measured", 1.0), "dir": ev("none", "measured", 1.0)}
        return {"type": ev("none", "measured", 1.0), "t0": ev(round(t, 2), "measured", 1.0), "dur": ev(0, "measured", 1.0),
                "ease": ev("none", "measured", 1.0), "dir": ev("none", "measured", 1.0)}
    prop, chain, (typ, d) = chain_info
    t0, t1 = chain[0][0], chain[-1][1]
    single = len(chain) == 1
    ease = ev(chain[0][4], "measured" if single else "inferred", 1.0 if single else 0.6,
              f"{PROPS[prop]} keyframes" if single else f"first of {len(chain)} {PROPS[prop]} segments; see properties")
    return {"type": ev(typ, "measured", 1.0, f"from {PROPS[prop]} keyframes"), "t0": ev(t0, "measured", 1.0),
            "dur": ev(round(t1 - t0, 2), "measured", 1.0), "ease": ease, "dir": ev(d, "measured", 1.0)}


def entry_exit(L: dict, comp: dict, layers: dict, scene: tuple[float, float]) -> tuple[dict, dict, float]:
    """Entry / exit motion of a layer and the rest time (end of entry) used for its box."""
    tr = {k: [s for s in v] for k, v in L["tracks"].items()}
    starts = [(s[0], PRIORITY.index(k), k, i) for k, v in tr.items() for i, s in enumerate(v) if _moving(s)]
    entry = None
    if starts:
        t_first = min(s[0] for s in starts)
        for _, _, k, i in sorted(s for s in starts if s[0] - t_first <= GAP_MS):
            ch = _chain(tr[k], i, 1)
            c = classify(k, ch, L, comp, layers, True)
            if c:
                entry = (k, ch, c)
                break
    t_in = max(L["ip_ms"], scene[0])
    rest = entry[1][-1][1] if entry else t_in
    exit_ = None
    ends = [(-s[1], PRIORITY.index(k), k, i) for k, v in tr.items() for i, s in enumerate(v) if _moving(s) and s[0] >= rest - GAP_MS]
    if ends:
        t_last = -min(e[0] for e in ends)
        for _, _, k, i in sorted(e for e in ends if t_last + e[0] <= GAP_MS):
            ch = _chain(tr[k], i, -1)
            if ch[0][0] < rest - GAP_MS:
                continue
            c = classify(k, ch, L, comp, layers, False)
            if c:
                exit_ = (k, ch, c)
                break
    en = _motion(entry, "cut" if L["ip_ms"] > scene[0] + GAP_MS else "none", t_in)
    out_t = min(L["op_ms"], scene[1])
    ex = _motion(exit_, "cut" if L["op_ms"] < scene[1] - GAP_MS else "none", out_t if L["op_ms"] < scene[1] - GAP_MS else scene[1])
    return en, ex, rest


def to_spec(an: dict, meta: dict, notes: dict) -> tuple[dict, list[str]]:
    from engine.analyzer.spec import FONT_CLASSES, ROLES, ev, tag_origin
    comp = {"w": an["w"], "h": an["h"]}
    dur = an["dur_ms"]
    cuts = sorted({m[0] for m in an["markers"] if 0 < m[0] < dur})
    bounds = list(zip([0.0] + cuts, cuts + [dur]))
    by_ind = {L["ind"]: L for L in an["layers"] if L.get("ind") is not None}
    n = len(an["layers"])
    bg_layer = None
    for L in reversed(an["layers"]):              # bottom-most full-frame solid = background
        if L["ty"] == "solid" and L["size"]:
            b = _box(L, comp, by_ind, L["ip_ms"])[0]
            if b[2] * b[3] >= 0.9 and L["ip_ms"] <= 0 and L["op_ms"] >= dur:
                bg_layer = L
                break
    scenes, used, warnings = [], set(), []
    fonts = [L["font_px"] * L["scale"][1] / 100 for L in an["layers"] if "font_px" in L]
    for si, (t0, t1) in enumerate(bounds):
        sid = f"S{si + 1}"
        if bg_layer:
            bg = {"type": ev("solid", "measured", 1.0), "colors": ev(bg_layer["colors"][:1] or ["#000000"], "measured", 1.0,
                                                                   f"solid layer {bg_layer['ind']}")}
        else:
            bg = {"type": ev("solid", "assumed", 0.2), "colors": ev(["#ffffff"], "assumed", 0.2,
                                                                  "transparent comp, no full-frame solid layer")}
        tin = ({"type": ev("none", "measured", 1.0), "dur_ms": ev(0, "measured", 1.0), "dir": ev("none", "measured", 1.0),
                "ease": ev("none", "measured", 1.0)} if si == 0 else
               {"type": ev("cut", "inferred", 0.4, "scene boundary from a Lottie marker"), "dur_ms": ev(0, "inferred", 0.4),
                "dir": ev("none", "assumed", 0.5), "ease": ev("none", "assumed", 0.5)})
        elements = []
        for li, L in enumerate(an["layers"]):
            if L is bg_layer or L["ty"] == "null":
                continue
            first = max(L["ip_ms"], 0.0)
            if not (t0 <= first < t1) or L["op_ms"] <= first:
                continue
            eid = f"{sid}.L{L['ind'] if L.get('ind') is not None else li}"
            a = notes.get(eid, {})
            if a:
                used.add(eid)
            aconf = float(a.get("conf", 0.6))
            en, ex, rest = entry_exit(L, comp, by_ind, (t0, t1))
            box, bconf, bnote = _box(L, comp, by_ind, rest)
            if "role" in a and a["role"] in ROLES:
                role = ev(a["role"], "inferred", aconf)
            elif L["ty"] == "text":
                big = L["font_px"] * L["scale"][1] / 100 >= max(fonts, default=0) if "font_px" in L else False
                role = ev("headline" if big else "subhead", "inferred", 0.4)
            elif L["ty"] == "image":
                role = ev("image", "inferred", 0.5)
            else:
                role = ev("shape", "assumed", 0.3)
            layer = ev(int(a["layer"]), "inferred", aconf) if "layer" in a else ev(n - li, "measured", 1.0, "Lottie stacking order")
            el = {"id": eid, "role": role, "layer": layer, "bbox_norm": ev(box, "measured" if bconf >= 0.7 else "inferred", bconf, bnote),
                  "entry": en, "exit": ex, "effects": []}
            if L["ty"] == "text" or "text" in a:
                fc = a.get("font_class", "unknown")
                px = L.get("font_px")
                el["text"] = {
                    "content": ev(str(a["text"])[:200], "inferred", aconf, "evidence only, never output copy") if "text" in a
                    else ev("", "assumed", 0.0, "Lottie text is not copied; fill via annotations.json"),
                    "font_class": ev(fc if fc in FONT_CLASSES else "unknown", "inferred" if "font_class" in a else "assumed",
                                     aconf if "font_class" in a else 0.1),
                    "size_norm": ev(_cl(px * L["scale"][1] / 100 / an["h"], 0, 1), "measured", 0.8, "font size / comp height")
                    if px else ev(0, "assumed", 0.0),
                    "align": ev(L.get("align", "left"), "measured" if "align" in L else "assumed", 1.0 if "align" in L else 0.2)}
            pk = "p" if "p" in L["tracks"] else None
            if pk:
                pts = [(s[0], s[2]) for s in L["tracks"]["p"]] + [(L["tracks"]["p"][-1][1], L["tracks"]["p"][-1][3])]
                el["path"] = [{"t": t, "x": round(v[0] / an["w"], 4), "y": round(v[1] / an["h"], 4), "src": "measured", "conf": 1.0,
                               "origin": "lottie"} for t, v in pts][:240]
            elements.append(el)
        scenes.append({"id": sid, "t0_ms": ev(t0, "measured", 1.0 if si == 0 else 0.4),
                       "t1_ms": ev(t1, "measured", 1.0 if si == len(bounds) - 1 else 0.4),
                       "bg": bg, "transition_in": tin, "elements": elements})
    for k in notes:
        if k not in used:
            warnings.append(f"annotation for unknown element {k}")
    counts: dict[str, int] = {}
    for L in an["layers"]:
        for c in L["colors"]:
            counts[c] = counts.get(c, 0) + 1
    total = sum(counts.values()) or 1
    bg_hex = bg_layer["colors"][0] if bg_layer and bg_layer["colors"] else None
    pal = [{"hex": ev(h, "measured", 1.0), "share": ev(round(c / total, 4), "inferred", 0.3, "share of layer fills, not of pixels"),
            "role": ev("background", "measured", 1.0) if h == bg_hex else ev("other", "assumed", 0.3)}
           for h, c in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:12]]
    spec = {"v": "motion-spec/1", "source": {"vkey": meta["vkey"], "file": meta["file"], "analyzer": ANALYZER_VERSION},
            "video": {"w": ev(an["w"], "measured", 1.0), "h": ev(an["h"], "measured", 1.0), "fps": ev(an["fr"], "measured", 1.0),
                      "dur_ms": ev(dur, "measured", 1.0)},
            "palette": pal, "scenes": scenes}
    tag_origin(spec["video"], "lottie")
    tag_origin(spec["palette"], "lottie")
    tag_origin(spec["scenes"], "lottie")
    return spec, warnings

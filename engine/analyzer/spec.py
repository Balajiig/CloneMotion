"""Assemble motion-spec.json (schemas/motion-spec.schema.json) and analysis/scenes.md from stage outputs.

Claude-supplied meaning (role, text content, font class, layer) comes from analysis/annotations.json:
  {"S1.e1": {"role": "headline", "text": "...", "font_class": "sans", "layer": 2, "conf": 0.7}}
and is always recorded as src "inferred".
"""
from __future__ import annotations

from engine.analyzer.text import iou
from engine.common import ANALYZER_VERSION, fmt_ms

ROLES = {"headline", "subhead", "body", "logo", "product", "shape", "icon", "image", "cta", "decor", "other"}
FONT_CLASSES = {"sans", "serif", "mono", "display", "script", "unknown"}


def ev(v, src="measured", conf=0.9, note=None, origin=None) -> dict:
    """Evidence leaf. origin: 'lottie' | 'capture' when the value was read directly from that source (rule 1)."""
    out = {"v": v, "src": src, "conf": round(float(min(1.0, max(0.0, conf))), 2)}
    if note:
        out["note"] = note[:120]
    if origin:
        out["origin"] = origin
    return out


def tag_origin(obj, origin: str):
    """Mark every measured evidence leaf under obj as read from `origin` (lottie | capture); in place."""
    if isinstance(obj, dict):
        if {"v", "src", "conf"} <= obj.keys():
            if obj["src"] == "measured":
                obj["origin"] = origin
            return obj
        for x in obj.values():
            tag_origin(x, origin)
    elif isinstance(obj, list):
        for x in obj:
            tag_origin(x, origin)
    return obj


def _rgb(hx: str):
    return tuple(int(hx[i:i + 2], 16) for i in (1, 3, 5))


def _near(a: str, b: str, tol: int = 40) -> bool:
    return sum(abs(x - y) for x, y in zip(_rgb(a), _rgb(b))) <= tol


def _motion(m: dict) -> dict:
    t_src, t_conf = m.get("t_src", m["src"]), m.get("t_conf", m["conf"])
    note = None
    if m.get("bezier"):
        note = f"{m['bezier']} err={m['err']}" + (f"; {m['note']}" if m.get("note") else "")
    elif m.get("note"):
        note = m["note"]
    return {"type": ev(m["type"], m["src"], m["conf"]), "t0": ev(m["t0"], t_src, t_conf),
            "dur": ev(m["dur"], t_src, t_conf),
            "ease": ev(m["ease"], m["src"] if m["ease"] != "none" else "assumed",
                       m["conf"] if m["ease"] != "none" else 0.5, note),
            "dir": ev(m["dir"], m["src"] if m["dir"] != "none" else "assumed", m["conf"] if m["dir"] != "none" else 0.5)}


def _transition(tr: dict | None) -> dict:
    if tr is None:
        return {"type": ev("none", "measured", 1.0), "dur_ms": ev(0, "measured", 1.0),
                "dir": ev("none", "assumed", 0.5), "ease": ev("none", "assumed", 0.5)}
    conf = tr["conf"]
    e = tr.get("ease")
    if e:
        from engine.analyzer.easing import quality
        src, econf = quality(e["err"])
        ease = ev(e["ease"], src, econf, f"{e['bezier']} err={round(e['err'], 4)}")
    else:
        ease = ev("none", "assumed", 0.5) if tr["type"] == "cut" else ev("power1.inOut", "assumed", 0.2)
    return {"type": ev(tr["type"], "measured", conf), "dur_ms": ev(tr["dur_ms"], "measured", 0.9 if tr["type"] != "cut" else 0.95),
            "dir": ev(tr["dir"], "measured" if tr["dir"] != "none" else "assumed", conf if tr["dir"] != "none" else 0.5),
            "ease": ease}


def build(meta: dict, palette: dict, scenes: dict, motion: dict, text: dict, notes: dict) -> tuple[dict, list[str]]:
    warnings, used = [], set()
    els_by_scene = {s["id"]: s for s in motion["scenes"]}
    text_by_scene = {s["id"]: s["regions"] for s in text["scenes"]}
    bg_hexes = [els_by_scene[s["id"]]["bg"]["colors"][0] for s in scenes["scenes"]]
    out_scenes = []
    for sc in scenes["scenes"]:
        sm = els_by_scene[sc["id"]]
        regs = text_by_scene.get(sc["id"], [])
        tin = sc["in"]
        bconf = tin["conf"] if tin else 1.0
        bg = sm["bg"]
        elements = []
        text_sizes = []
        for e in sm["elements"]:
            reg = max(regs, key=lambda r: iou(r["bbox"], e["bbox"]), default=None)
            e["_text"] = reg if reg and iou(reg["bbox"], e["bbox"]) > 0.3 else None
            if e["_text"]:
                text_sizes.append(e["_text"]["size_norm"])
        biggest = max(text_sizes, default=None)
        order = sorted(sm["elements"], key=lambda e: -e["bbox"][2] * e["bbox"][3])
        for e in sm["elements"]:
            a = notes.get(e["id"], {})
            if a:
                used.add(e["id"])
            aconf = float(a.get("conf", 0.6))
            tr = e["_text"]
            if "role" in a and a["role"] in ROLES:
                role = ev(a["role"], "inferred", aconf)
            elif tr:
                role = ev("headline" if tr["size_norm"] == biggest else "subhead", "inferred", 0.4)
            else:
                role = ev("shape", "assumed", 0.3)
            layer = ev(int(a["layer"]), "inferred", aconf) if "layer" in a else \
                ev(order.index(e) + 1 + (len(order) if tr else 0), "assumed", 0.3)
            el = {"id": e["id"], "role": role, "layer": layer,
                  "bbox_norm": ev(e["bbox"], "measured", 0.85 if not e["clipped"] else 0.7),
                  "entry": _motion(e["entry"]), "exit": _motion(e["exit"]), "effects": []}
            if tr or "text" in a:
                fc = a.get("font_class", "unknown")
                el["text"] = {
                    "content": ev(str(a["text"])[:200], "inferred", aconf, "evidence only, never output copy")
                    if "text" in a else ev("", "assumed", 0.0, "fill via annotations.json"),
                    "font_class": ev(fc if fc in FONT_CLASSES else "unknown", "inferred" if "font_class" in a else "assumed",
                                     aconf if "font_class" in a else 0.1),
                    "size_norm": ev(tr["size_norm"], "measured", 0.6, "bbox height / frame height")
                    if tr else ev(round(e["bbox"][3], 4), "inferred", 0.4),
                    "align": ev(tr["align"] if tr else "center", "inferred", 0.5 if tr else 0.2)}
            if e.get("path"):
                el["path"] = [{"t": p[0], "x": p[1], "y": p[2], "src": "measured" if p[3] >= 0.9 else "inferred",
                               "conf": p[3]} for p in e["path"]]
            elements.append(el)
        out_scenes.append({
            "id": sc["id"], "t0_ms": ev(sc["t0_ms"], "measured", bconf),
            "t1_ms": ev(sc["t1_ms"], "measured", scenes["scenes"][int(sc["id"][1:])]["in"]["conf"]
                        if int(sc["id"][1:]) < len(scenes["scenes"]) else 1.0),
            "bg": {"type": ev(bg["type"], "measured", min(0.95, 0.4 + bg["share"])),
                   "colors": ev(bg["colors"], "measured", min(0.95, 0.4 + bg["share"]))},
            "transition_in": _transition(tin), "elements": elements})
    for k in notes:
        if k not in used:
            warnings.append(f"annotation for unknown element {k}")
    pal = [{"hex": ev(p["hex"], "measured", 0.9), "share": ev(p["share"], "measured", 0.9),
            "role": ev("background", "inferred", 0.7) if any(_near(p["hex"], b) for b in bg_hexes)
            else ev("other", "assumed", 0.3)} for p in palette["global"][:12]]
    spec = {"v": "motion-spec/1",
            "source": {"vkey": meta["vkey"], "file": meta["file"], "analyzer": ANALYZER_VERSION},
            "video": {"w": ev(meta["w"], "measured", 1.0), "h": ev(meta["h"], "measured", 1.0),
                      "fps": ev(meta["fps"], "measured", 1.0 if not meta["vfr"] else 0.7),
                      "dur_ms": ev(meta["dur_ms"], "measured", 1.0)},
            "palette": pal, "scenes": out_scenes}
    return spec, warnings


def _m(m: dict) -> str:
    v = lambda k: m[k]["v"]
    if v("type") == "none":
        return "with scene"
    if v("type") == "cut":
        return f"cut @{fmt_ms(v('t0'))}"
    d = "" if v("dir") == "none" else f" {v('dir')}"
    return f"{v('type')}{d} {fmt_ms(v('t0'))}+{v('dur')}ms {v('ease')} ({m['ease']['src'][:4]} {m['ease']['conf']})"


def scenes_md(spec: dict) -> str:
    lines = ["# Scenes", "", f"Source `{spec['source']['file']}` · {spec['video']['w']['v']}x{spec['video']['h']['v']} "
             f"@{spec['video']['fps']['v']:g} fps · {fmt_ms(spec['video']['dur_ms']['v'])}", "",
             "| id | time | bg | transition in | elements (entry) | conf |", "|---|---|---|---|---|---|"]
    for s in spec["scenes"]:
        ti = s["transition_in"]
        tr = ti["type"]["v"] if ti["type"]["v"] in ("none", "cut") else \
            f"{ti['type']['v']} {ti['dur_ms']['v']}ms {ti['ease']['v']}" + ("" if ti["dir"]["v"] == "none" else f" {ti['dir']['v']}")
        els = "<br>".join(f"{e['id'].split('.')[1]} {e['role']['v']}{'(text)' if 'text' in e else ''}: {_m(e['entry'])}"
                          for e in s["elements"]) or "-"
        confs = [s["t0_ms"]["conf"], ti["type"]["conf"]] + [e["entry"]["ease"]["conf"] for e in s["elements"]
                                                            if e["entry"]["type"]["v"] not in ("none", "cut")]
        lines.append(f"| {s['id']} | {fmt_ms(s['t0_ms']['v'])}-{fmt_ms(s['t1_ms']['v'])} | {', '.join(s['bg']['colors']['v'])} "
                     f"| {tr} | {els} | {min(confs):.2f} |")
    lines += ["", "conf = lowest confidence among boundary, transition type and fitted entry easings in that scene.",
              "Roles/text content are inferred (annotations.json) or assumed; times are source ms."]
    return "\n".join(lines) + "\n"

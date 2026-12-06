"""clonemotion validate: motion-spec, brand profile and storyboard against their JSON Schemas plus semantic checks."""
from __future__ import annotations

import re
from pathlib import Path

from engine import project as proj
from engine.common import EXIT_MISSING_DEP, ROOT, CliError, read_json

MAX_ERRORS = 20
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _schema_errors(doc: dict, schema_name: str) -> list[dict]:
    try:
        import jsonschema
    except ImportError as e:
        raise CliError("jsonschema not installed", "missing_dep", EXIT_MISSING_DEP,
                       fix="python3 -m pip install jsonschema") from e
    schema = read_json(ROOT / "schemas" / f"{schema_name}.schema.json")
    v = jsonschema.Draft202012Validator(schema)
    errs = sorted(v.iter_errors(doc), key=lambda e: list(e.absolute_path))
    return [{"path": "/".join(str(p) for p in e.absolute_path) or "/", "msg": e.message[:160]} for e in errs]


def semantic_errors(spec: dict) -> list[dict]:
    out = []
    scenes = spec.get("scenes", [])
    dur = spec.get("video", {}).get("dur_ms", {}).get("v")
    prev_t1 = 0
    for i, s in enumerate(scenes):
        p = f"scenes/{i}"
        try:
            t0, t1 = s["t0_ms"]["v"], s["t1_ms"]["v"]
        except (KeyError, TypeError):
            continue
        if t1 <= t0:
            out.append({"path": p, "msg": f"t1_ms {t1} <= t0_ms {t0}"})
        if t0 != prev_t1:
            out.append({"path": p, "msg": f"scene starts at {t0}, previous ends at {prev_t1} (gap/overlap)"})
        prev_t1 = t1
        if s.get("id") != f"S{i + 1}":
            out.append({"path": p, "msg": f"id {s.get('id')} should be S{i + 1}"})
        for j, e in enumerate(s.get("elements", [])):
            if not str(e.get("id", "")).startswith(f"{s.get('id')}."):
                out.append({"path": f"{p}/elements/{j}", "msg": f"element id {e.get('id')} not under {s.get('id')}"})
            ts = [pt.get("t") for pt in e.get("path", [])]
            if ts != sorted(ts):
                out.append({"path": f"{p}/elements/{j}/path", "msg": "path times not ascending"})
    if scenes and dur is not None and prev_t1 != dur:
        out.append({"path": "scenes", "msg": f"last scene ends at {prev_t1}, video is {dur} ms"})
    return out


def validate_spec(spec: dict) -> list[dict]:
    return (_schema_errors(spec, "motion-spec") + semantic_errors(spec))[:MAX_ERRORS]


def _norm(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()


def storyboard_semantic(sb: dict, brand: dict | None, bdir: Path | None, spec: dict | None) -> list[dict]:
    """Checks that need no jsonschema: templates, copy slots, assets, contrast, timing, originality."""
    from engine.brand import MIN_CONTRAST, contrast
    from engine.storyboard import templates
    tmpls, out = templates(), []
    ref_ids = {s["id"] for s in spec["scenes"]} if spec else None
    ref_text = {_norm(e["text"]["content"]["v"]) for s in (spec or {}).get("scenes", []) for e in s["elements"]
                if "text" in e and e["text"]["content"]["v"].strip()}
    for i, sc in enumerate(sb.get("scenes", [])):
        p = f"scenes/{i}"
        if sc.get("id") != f"B{i + 1}":
            out.append({"path": p, "msg": f"id {sc.get('id')} should be B{i + 1}"})
        meta = tmpls.get(sc.get("template"))
        if meta is None:
            out.append({"path": f"{p}/template", "msg": f"unknown template {sc.get('template')} ({', '.join(tmpls)})"})
            continue
        if ref_ids is not None and sc.get("ref_scene") is not None and sc["ref_scene"] not in ref_ids:
            out.append({"path": f"{p}/ref_scene", "msg": f"{sc['ref_scene']} not in the motion spec"})
        copy, prm = sc.get("copy") or {}, sc.get("params") or {}
        for k, slot in meta["copy"].items():
            if slot.get("required") and not copy.get(k):
                out.append({"path": f"{p}/copy/{k}", "msg": f"required by {meta['id']}"})
            if len(copy.get(k, "")) > slot["max"]:
                out.append({"path": f"{p}/copy/{k}", "msg": f"{len(copy[k])} chars > {slot['max']}"})
        for k in copy:
            if k not in meta["copy"]:
                out.append({"path": f"{p}/copy/{k}", "msg": f"{meta['id']} has no slot '{k}' ({', '.join(meta['copy'])})"})
            elif _norm(copy[k]) in ref_text:
                out.append({"path": f"{p}/copy/{k}", "msg": "copies reference text (originality rule)"})
        assets = prm.get("assets") or {}
        for k, a in meta["assets"].items():
            if a.get("required") and not assets.get(k):
                out.append({"path": f"{p}/params/assets/{k}", "msg": f"required by {meta['id']}"})
        for k, rel in assets.items():
            if bdir is not None and not (bdir / rel).is_file():
                out.append({"path": f"{p}/params/assets/{k}", "msg": f"not in brand/: {rel}"})
        for k in (prm.get("beats") or {}):
            if k not in meta["beats"]:
                out.append({"path": f"{p}/params/beats/{k}", "msg": f"{meta['id']} has no beat '{k}'"})
        for k, b in (prm.get("beats") or {}).items():
            if isinstance(b, dict) and b.get("t_ms", 0) + b.get("dur_ms", 0) > sc.get("duration_ms", 0):
                out.append({"path": f"{p}/params/beats/{k}", "msg": f"ends after the scene ({sc.get('duration_ms')} ms)"})
        narr = (sc.get("narration") or {}).get("text", "")
        if narr and any(r and r in _norm(narr) for r in ref_text if len(r) >= 4):
            out.append({"path": f"{p}/narration/text", "msg": "contains reference text (originality rule)"})
        col = prm.get("colors") or {}
        if HEX.match(str(col.get("text"))) and HEX.match(str(col.get("bg"))) and contrast(col["text"], col["bg"]) < MIN_CONTRAST:
            out.append({"path": f"{p}/params/colors", "msg": f"text/bg contrast {contrast(col['text'], col['bg'])} < {MIN_CONTRAST}"})
        on = meta.get("text_on")                       # copy drawn on another colour (e.g. a primary panel)
        if on and all(HEX.match(str(col.get(k))) for k in ("text", "bg", on)):
            best = max(contrast(col["text"], col[on]), contrast(col["bg"], col[on]))
            if best < MIN_CONTRAST:
                out.append({"path": f"{p}/params/colors/{on}", "msg": f"{meta['id']} sets copy on {on}: best contrast "
                            f"{best} < {MIN_CONTRAST} (pick a darker/lighter brand colour for {on})"})
        if brand:
            allowed = {c.lower() for c in brand["colors"].values()}
            for k, c in col.items():
                if str(c).lower() not in allowed:
                    out.append({"path": f"{p}/params/colors/{k}", "msg": f"{c} is not a brand colour"})
    return out


def storyboard_errors(sb: dict, brand: dict | None, bdir: Path | None, spec: dict | None) -> list[dict]:
    errs = _schema_errors(sb, "storyboard")
    for i, sc in enumerate(sb.get("scenes", [])):
        if isinstance(sc, dict) and isinstance(sc.get("params"), dict):
            errs += [{"path": f"scenes/{i}/params/" + e["path"].lstrip("/"), "msg": e["msg"]}
                     for e in _schema_errors(sc["params"], "template-params")]
    return (errs + storyboard_semantic(sb, brand, bdir, spec))[:MAX_ERRORS]


def _load(path: Path) -> tuple[dict | None, list[dict]]:
    try:
        return read_json(path), []
    except ValueError as e:
        return None, [{"path": "/", "msg": f"not JSON: {e}"}]


def run(name: str) -> dict:
    pdir, _ = proj.load(name)
    files = {"spec": pdir / "analysis" / "motion-spec.json", "brand": pdir / "brand" / "brand.json",
             "storyboard": pdir / "storyboard" / "storyboard.json"}
    if not any(f.exists() for f in files.values()):
        raise CliError(f"nothing to validate in {name}", "not_found", fix=f"clonemotion analyze <video> --project {name}")
    report, errors, warnings = [], [], []
    spec = brand = None
    if files["spec"].exists():
        spec, errs = _load(files["spec"])
        errs = errs or validate_spec(spec)
        report.append({"file": "analysis/motion-spec.json", "ok": not errs, "scenes": len((spec or {}).get("scenes", []))})
        errors += [{**e, "file": "analysis/motion-spec.json"} for e in errs]
    if files["brand"].exists():
        from engine.brand import check_profile
        brand, errs = _load(files["brand"])
        if brand is not None:
            errs = _schema_errors(brand, "brand-profile")
            sem, warns = check_profile(brand, files["brand"].parent)
            errs += sem
            warnings += [{**w, "file": "brand/brand.json"} for w in warns]
        report.append({"file": "brand/brand.json", "ok": not errs})
        errors += [{**e, "file": "brand/brand.json"} for e in errs]
    if files["storyboard"].exists():
        sb, errs = _load(files["storyboard"])
        errs = errs or storyboard_errors(sb, brand, files["brand"].parent if brand else None, spec)
        report.append({"file": "storyboard/storyboard.json", "ok": not errs,
                       "scenes": len((sb or {}).get("scenes", []))})
        errors += [{**e, "file": "storyboard/storyboard.json"} for e in errs]
    out = {"ok": not errors, "cmd": "validate", "project": name, "files": report, "errors": errors[:MAX_ERRORS],
           "warnings": warnings[:MAX_ERRORS]}
    if spec is not None:
        out["scenes"] = len(spec.get("scenes", []))
    return out

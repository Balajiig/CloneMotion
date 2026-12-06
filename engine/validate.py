"""clonemotion validate: motion-spec against its JSON Schema plus semantic checks."""
from __future__ import annotations

from engine import project as proj
from engine.common import EXIT_MISSING_DEP, ROOT, CliError, read_json

MAX_ERRORS = 20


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


def run(name: str) -> dict:
    pdir, _ = proj.load(name)
    path = pdir / "analysis" / "motion-spec.json"
    if not path.exists():
        raise CliError(f"no motion spec in {name}", "not_found", fix=f"clonemotion analyze <video> --project {name}")
    try:
        spec = read_json(path)
    except ValueError as e:
        return {"ok": False, "cmd": "validate", "project": name, "file": "analysis/motion-spec.json",
                "errors": [{"path": "/", "msg": f"not JSON: {e}"}]}
    errors = validate_spec(spec)
    return {"ok": not errors, "cmd": "validate", "project": name, "file": "analysis/motion-spec.json",
            "scenes": len(spec.get("scenes", [])), "errors": errors}

"""Project directories and manifest (schemas/project-manifest.schema.json)."""
from __future__ import annotations

import re
from pathlib import Path

from engine.common import (EXIT_USAGE, ROOT, VERSION, CliError, projects_dir, read_json, write_json)

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
SUBDIRS = ("input", "analysis", "brand", "storyboard", "scenes", "audio", "render", "cache")
SCHEMA_VERSIONS = {"motion-spec": "1", "brand-profile": "1", "storyboard": "1", "manifest": "1"}


def check_name(name: str) -> str:
    if not NAME_RE.match(name or ""):
        raise CliError(f"invalid project name '{name}' (use a-z, 0-9, _ or -, max 64)", "usage", EXIT_USAGE)
    return name


def slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9_-]+", "-", text.lower()).strip("-_")[:64]
    return s or "project"


def project_dir(name: str) -> Path:
    return projects_dir() / check_name(name)


def new_manifest(name: str) -> dict:
    return {"v": "manifest/1", "name": name, "input": None, "paths": {d: d for d in SUBDIRS}, "stages": {},
            "versions": {"clonemotion": VERSION, "schemas": dict(SCHEMA_VERSIONS)}}


def validate(manifest: dict) -> None:
    """Validate against the schema when jsonschema is installed (optional at runtime)."""
    try:
        import jsonschema
    except ImportError:
        return
    schema = read_json(ROOT / "schemas" / "project-manifest.schema.json")
    try:
        jsonschema.Draft202012Validator(schema).validate(manifest)
    except jsonschema.ValidationError as e:
        raise CliError(f"manifest invalid: {e.message}", "manifest_invalid") from e


def save(pdir: Path, manifest: dict) -> None:
    validate(manifest)
    write_json(pdir / "manifest.json", manifest)


def load(name: str) -> tuple[Path, dict]:
    pdir = project_dir(name)
    mpath = pdir / "manifest.json"
    if not mpath.exists():
        raise CliError(f"project '{name}' not found at {pdir}", "not_found",
                       fix=f"clonemotion init {name}")
    return pdir, read_json(mpath)


def init(name: str, force: bool = False) -> dict:
    pdir = project_dir(name)
    mpath = pdir / "manifest.json"
    existed = mpath.exists()
    for d in SUBDIRS:
        (pdir / d).mkdir(parents=True, exist_ok=True)
    if existed and not force:
        return {"ok": True, "cmd": "init", "project": name, "path": str(pdir), "cached": True}
    m = new_manifest(name)
    if existed:  # --force: keep the input reference, reset stage status
        m["input"] = read_json(mpath).get("input")
    save(pdir, m)
    return {"ok": True, "cmd": "init", "project": name, "path": str(pdir), "cached": False}

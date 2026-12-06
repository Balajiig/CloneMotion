"""Locate GSAP + the TypeScript compiler and keep dist/ (compiled engine/motion + templates) up to date."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from engine.common import EXIT_MISSING_DEP, ROOT, CliError

DIST = ROOT / "dist"


def gsap_path() -> Path | None:
    """engine/vendor/gsap.min.js, else $CM_GSAP (a local gsap.min.js; nothing is copied into the repo)."""
    vend = ROOT / "engine" / "vendor" / "gsap.min.js"
    if vend.is_file():
        return vend
    env = os.environ.get("CM_GSAP")
    return Path(env) if env and Path(env).is_file() else None


def tsc_cmd() -> list[str] | None:
    local = ROOT / "node_modules" / ".bin" / "tsc"
    if local.exists():
        return [str(local)]
    env = os.environ.get("CM_TSC")
    if env and Path(env).exists():
        return ["node", env] if env.endswith(".js") or "/bin/tsc" in env else [env]
    return [shutil.which("tsc")] if shutil.which("tsc") else None


def sources() -> list[Path]:
    return sorted([*(ROOT / "engine/motion/src").glob("*.ts"), *(ROOT / "templates").glob("*/template.ts")])


def stale() -> bool:
    for src in sources():
        if src.name.endswith(".d.ts"):
            continue
        out = DIST / src.relative_to(ROOT).with_suffix(".js")
        if not out.exists() or out.stat().st_mtime < src.stat().st_mtime:
            return True
    return False


def build(force: bool = False) -> bool:
    """Compile when stale. Returns True if tsc ran. Raises exit 3 if dist/ is stale and no compiler exists."""
    if not force and not stale():
        return False
    cmd = tsc_cmd()
    if cmd is None:
        raise CliError("compiled scene runtime (dist/) missing or stale and no TypeScript compiler found",
                       "missing_dep", EXIT_MISSING_DEP, fix="npm i && npm run build:motion")
    p = subprocess.run([*cmd, "-p", str(ROOT / "tsconfig.json")], capture_output=True, text=True, timeout=300)
    if p.returncode != 0:
        raise CliError("tsc failed: " + (p.stdout + p.stderr).strip()[-400:], "build_failed")
    return True


def require_gsap() -> Path:
    g = gsap_path()
    if g is None:
        raise CliError("GSAP not vendored (engine/vendor/gsap.min.js)", "missing_dep", EXIT_MISSING_DEP,
                       fix="npm i && npm run vendor:gsap")
    return g

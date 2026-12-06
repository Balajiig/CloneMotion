"""Test host for scene pages: compiles the TS (if needed) and serves an allow-list of paths to Chromium through
Playwright request routing (no server, no file:// module issues). Anything outside the allow-list (input/,
analysis/, cache/ ...) gets a 404, so a scene can never load reference pixels.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ORIGIN = "http://cm.local"
TYPES = {".html": "text/html", ".css": "text/css", ".js": "text/javascript", ".json": "application/json",
         ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
         ".webp": "image/webp", ".woff2": "font/woff2", ".woff": "font/woff", ".ttf": "font/ttf", ".otf": "font/otf"}
ALLOWED_TEMPLATE_FILES = {"template.html", "template.css", "template.json"}


def gsap_path() -> Path | None:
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


def build() -> str | None:
    """Compile engine/motion + templates into dist/. Returns an error string (skip reason) or None."""
    cmd = tsc_cmd()
    if cmd is None:
        return "TypeScript compiler not found: npm i && npm run build:motion"
    p = subprocess.run([*cmd, "-p", str(ROOT / "tsconfig.json")], capture_output=True, text=True, timeout=180)
    if p.returncode != 0:
        raise AssertionError("tsc failed:\n" + (p.stdout + p.stderr)[-2000:])
    return None


def resolve(path: str, brand_dir: Path) -> Path | None:
    parts = [p for p in path.split("?")[0].split("/") if p]
    if not parts or ".." in parts:
        return None
    if parts == ["engine", "vendor", "gsap.min.js"]:
        return gsap_path()
    if parts[:2] == ["engine", "motion"] and len(parts) == 3 and parts[2] in ("page.html", "base.css"):
        return ROOT.joinpath(*parts)
    if parts[0] == "dist":
        return ROOT.joinpath(*parts)
    if parts[0] == "templates" and len(parts) == 3 and parts[2] in ALLOWED_TEMPLATE_FILES:
        return ROOT.joinpath(*parts)
    if parts[0] == "brand":
        return brand_dir.joinpath(*parts[1:])
    return None


def install_routes(page, brand_dir: Path, blocked: list | None = None) -> None:
    def handle(route):
        url = route.request.url
        f = resolve(url[len(ORIGIN):], brand_dir) if url.startswith(ORIGIN) else None
        if f is None or not f.is_file():
            if blocked is not None:
                blocked.append(url)
            return route.fulfill(status=404, body="not allowed")
        route.fulfill(status=200, body=f.read_bytes(), headers={"content-type": TYPES.get(f.suffix, "application/octet-stream")})
    page.route("**/*", handle)


def open_scene(page, config: dict, brand_dir: Path, blocked: list | None = None, timeout_ms: int = 15000) -> dict:
    """Load one scene; returns window.__cm state (ready / error / duration_ms)."""
    install_routes(page, brand_dir, blocked)
    page.add_init_script(f"window.__CM_CONFIG__ = {__import__('json').dumps(config)};")
    page.goto(f"{ORIGIN}/engine/motion/page.html")
    page.wait_for_function("window.__cm && (window.__cm.ready || window.__cm.error)", timeout=timeout_ms)
    return page.evaluate("({ready: __cm.ready, error: __cm.error || null, duration_ms: __cm.duration_ms || null})")


def snap(page, t_ms: int) -> str:
    return page.evaluate("(t) => { __cm.seek(t); return __cm.snapshot(); }", t_ms)

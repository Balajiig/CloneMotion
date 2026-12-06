"""Test host for scene pages: compiles the TS (if needed) and serves an allow-list of paths to Chromium through
Playwright request routing (no server, no file:// module issues). Anything outside the allow-list (input/,
analysis/, cache/ ...) gets a 404, so a scene can never load reference pixels.
"""
from __future__ import annotations

from pathlib import Path

from engine.common import CliError
from engine.motion_build import build as _build
from engine.motion_build import gsap_path, stale, tsc_cmd  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
ORIGIN = "http://cm.local"
TYPES = {".html": "text/html", ".css": "text/css", ".js": "text/javascript", ".json": "application/json",
         ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
         ".webp": "image/webp", ".woff2": "font/woff2", ".woff": "font/woff", ".ttf": "font/ttf", ".otf": "font/otf"}
ALLOWED_TEMPLATE_FILES = {"template.html", "template.css", "template.json"}


def build() -> str | None:
    """Compile engine/motion + templates into dist/. Returns a skip reason or None."""
    if tsc_cmd() is None and stale():
        return "TypeScript compiler not found: npm i && npm run build:motion"
    try:
        _build()
    except CliError as e:
        raise AssertionError(e.msg) from e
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

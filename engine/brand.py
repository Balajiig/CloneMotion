"""Brand profile: init, validate, and mapping of reference roles onto brand colours, fonts and assets.

The brand profile (projects/<p>/brand/brand.json, schemas/brand-profile.schema.json) is the only source of
logos, copy, colours, fonts and imagery. Nothing here ever points at reference pixels.
"""
from __future__ import annotations

import itertools
import re
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path

from engine import project as proj
from engine.common import CliError, read_json, write_atomic

MIN_CONTRAST = 4.5                       # WCAG AA, normal text
GENERIC_FONTS = {"serif", "sans-serif", "monospace", "cursive", "fantasy", "system-ui", "ui-sans-serif",
                 "ui-serif", "ui-monospace"}
TEMPLATE = {
    "v": "brand-profile/1",
    "name": "Your Brand",
    "logo": {"path": "logo.svg", "path_on_dark": "logo-on-dark.svg", "min_height_norm": 0.08, "clearspace_ratio": 0.5},
    "colors": {"primary": "#1f5eff", "secondary": "#e8eefc", "accent": "#ffb020", "background": "#0b1020",
               "text": "#ffffff"},
    "fonts": {"heading": {"family": "DejaVu Sans", "files": [], "weights": [700], "fallbacks": ["Arial", "sans-serif"]},
              "body": {"family": "DejaVu Sans", "files": [], "weights": [400], "fallbacks": ["Arial", "sans-serif"]}},
    "images": [],
    "product_images": [],
    "messaging": {"headline": "Replace with your headline", "tagline": "Replace with your tagline",
                  "bullets": ["Replace with a short benefit"]},
    "cta": {"text": "Get started"},
    "guidelines": {"do": [], "dont": []},
}


# colour math -------------------------------------------------------------------------------------------------
def rgb(hx: str) -> tuple[int, int, int]:
    return tuple(int(hx[i:i + 2], 16) for i in (1, 3, 5))


def _lin(c: float) -> float:
    c /= 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def luminance(hx: str) -> float:
    r, g, b = (_lin(c) for c in rgb(hx))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return round((la + 0.05) / (lb + 0.05), 2)


def lab(hx: str) -> tuple[float, float, float]:
    r, g, b = (_lin(c) for c in rgb(hx))
    x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883
    f = lambda t: t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116
    fx, fy, fz = f(x), f(y), f(z)
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


def chroma(hx: str) -> float:
    _, a, b = lab(hx)
    return (a * a + b * b) ** 0.5


def is_dark(hx: str) -> bool:
    return contrast(hx, "#ffffff") >= contrast(hx, "#000000")


def _ranks(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda i: (values[i], i))
    out = [0.0] * len(values)
    for r, i in enumerate(order):
        out[i] = r / (len(values) - 1) if len(values) > 1 else 0.0
    return out


# profile checks ----------------------------------------------------------------------------------------------
@lru_cache(maxsize=1)
def installed_families() -> frozenset | None:
    if not shutil.which("fc-list"):
        return None
    try:
        out = subprocess.run(["fc-list", ":", "family"], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    return frozenset(f.strip().lower() for line in out.splitlines() for f in line.split(","))


def _asset_ok(bdir: Path, rel: str, where: str, errors: list, warnings: list) -> None:
    p = (bdir / rel).resolve()
    if bdir.resolve() not in p.parents:
        errors.append({"path": where, "msg": f"{rel} escapes the brand directory"})
    elif not p.is_file():
        errors.append({"path": where, "msg": f"asset missing: brand/{rel}"})
    elif p.suffix == ".svg":
        txt = p.read_text(errors="replace")
        if re.search(r"<script|(href|src)\s*=\s*[\"'](https?:|//)", txt, re.I):
            errors.append({"path": where, "msg": f"{rel}: SVG with scripts or external refs (not deterministic)"})


def check_profile(doc: dict, bdir: Path) -> tuple[list[dict], list[dict]]:
    """Semantic checks that do not need jsonschema: assets, contrast, fonts."""
    errors, warnings = [], []
    logo = doc.get("logo") or {}
    for k in ("path", "path_on_dark"):
        if logo.get(k):
            _asset_ok(bdir, logo[k], f"logo/{k}", errors, warnings)
    for group in ("images", "product_images"):
        for i, im in enumerate(doc.get(group) or []):
            if isinstance(im, dict) and im.get("path"):
                _asset_ok(bdir, im["path"], f"{group}/{i}/path", errors, warnings)
    cols = doc.get("colors") or {}
    if cols.get("text") and cols.get("background"):
        c = contrast(cols["text"], cols["background"])
        if c < MIN_CONTRAST:
            errors.append({"path": "colors", "msg": f"text {cols['text']} on background {cols['background']} "
                                                    f"contrast {c} < {MIN_CONTRAST}"})
    fams = installed_families()
    for role, f in (doc.get("fonts") or {}).items():
        where = f"fonts/{role}"
        fb = f.get("fallbacks") or []
        if not fb:
            errors.append({"path": where, "msg": "no fallbacks"})
        elif fb[-1].lower() not in GENERIC_FONTS:
            warnings.append({"path": where, "msg": f"last fallback '{fb[-1]}' is not a generic family"})
        files = f.get("files") or []
        for j, rel in enumerate(files):
            if not (bdir / rel).is_file():
                errors.append({"path": f"{where}/files/{j}", "msg": f"font file missing: brand/{rel}"})
        if not files and fams is not None and f.get("family", "").lower() not in fams:
            warnings.append({"path": where, "msg": f"'{f.get('family')}' has no files and is not installed; "
                                                   f"renders with {', '.join(fb) or 'browser default'}"})
    if not (doc.get("messaging") or {}).get("headline"):
        errors.append({"path": "messaging/headline", "msg": "missing"})
    return errors, warnings


def brand_dir(name: str) -> Path:
    pdir, _ = proj.load(name)
    return pdir / "brand"


def load(name: str) -> tuple[Path, dict]:
    bdir = brand_dir(name)
    path = bdir / "brand.json"
    if not path.exists():
        raise CliError(f"no brand profile in {name}", "not_found", fix=f"clonemotion brand init {name}")
    try:
        return bdir, read_json(path)
    except ValueError as e:
        raise CliError(f"brand.json is not JSON: {e}", "bad_brand") from e


def init(name: str, src: str | None = None, force: bool = False) -> dict:
    bdir = brand_dir(name)
    dst = bdir / "brand.json"
    if dst.exists() and not force:
        return {"ok": True, "cmd": "brand init", "project": name, "path": str(dst), "cached": True}
    copied = []
    if src:
        s = Path(src)
        sfile = s / "brand.json" if s.is_dir() else s
        if not sfile.is_file():
            raise CliError(f"no brand.json at {src}", "not_found")
        for f in sorted(sfile.parent.rglob("*")):
            if f.is_file():
                rel = f.relative_to(sfile.parent)
                (bdir / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(f, bdir / rel)
                copied.append(str(rel))
    else:
        import json
        write_atomic(dst, json.dumps(TEMPLATE, indent=2) + "\n")
    return {"ok": True, "cmd": "brand init", "project": name, "path": str(dst), "cached": False,
            "copied": len(copied), "template": not src}


def validate(name: str) -> dict:
    from engine.validate import _schema_errors
    bdir, doc = load(name)
    errors = _schema_errors(doc, "brand-profile")
    sem, warnings = check_profile(doc, bdir)
    errors += sem
    cols = doc.get("colors") or {}
    return {"ok": not errors, "cmd": "brand validate", "project": name, "file": "brand/brand.json",
            "contrast": contrast(cols["text"], cols["background"]) if cols.get("text") and cols.get("background") else None,
            "errors": errors[:20], "warnings": warnings[:20]}


# mapping -----------------------------------------------------------------------------------------------------
def reference_roles(spec: dict) -> dict:
    """bg per scene + global primary/accent/text from the spec palette (reference colours, evidence only)."""
    bgs = {s["id"]: s["bg"]["colors"]["v"][0] for s in spec["scenes"]}
    near = lambda a, b: sum(abs(x - y) for x, y in zip(rgb(a), rgb(b))) <= 40
    rest = [p["hex"]["v"] for p in spec.get("palette", []) if not any(near(p["hex"]["v"], b) for b in bgs.values())]
    text = max(rest, key=lambda h: (-chroma(h) + 2 * min(contrast(h, b) for b in bgs.values())), default=None) \
        if rest else None
    chromatic = [h for h in rest if h != text]
    primary = chromatic[0] if chromatic else None                      # palette is ordered by share
    accent = max((h for h in chromatic if h != primary), key=chroma, default=None)
    return {"bg": bgs, "primary": primary, "accent": accent, "text": text}


def _text_for(bg: str, colors: dict) -> tuple[str, float]:
    if contrast(colors["text"], bg) >= MIN_CONTRAST:
        return colors["text"], contrast(colors["text"], bg)
    cands = [colors[k] for k in ("text", "background", "secondary", "primary", "accent") if colors[k] != bg]
    best = max(cands, key=lambda c: (contrast(c, bg), -cands.index(c)))
    return best, contrast(best, bg)


def map_colors(spec: dict, brand: dict) -> dict:
    """Reference scene bgs -> brand colours by (luminance, chroma) rank; text/primary/accent per scene."""
    colors = brand["colors"]
    roles = reference_roles(spec)
    pool = list(dict.fromkeys(colors[k] for k in ("background", "primary", "secondary", "accent")))
    usable = [c for c in pool if _text_for(c, colors)[1] >= MIN_CONTRAST] or pool
    refs = list(dict.fromkeys(roles["bg"].values()))
    feat = lambda cs: list(zip(_ranks([lab(c)[0] for c in cs]), _ranks([chroma(c) for c in cs])))
    rf, pf = feat(refs), feat(usable)
    cost = lambda i, j: abs(rf[i][0] - pf[j][0]) + abs(rf[i][1] - pf[j][1])
    if len(refs) <= len(usable):
        best = min(itertools.permutations(range(len(usable)), len(refs)),
                   key=lambda perm: (round(sum(cost(i, j) for i, j in enumerate(perm)), 6), perm))
    else:
        best = [min(range(len(usable)), key=lambda j: (cost(i, j), j)) for i in range(len(refs))]
    bg_map = {refs[i]: usable[j] for i, j in enumerate(best)}
    scenes, warnings = {}, []
    for sid, ref_bg in roles["bg"].items():
        bg = bg_map[ref_bg]
        text, c = _text_for(bg, colors)
        if c < MIN_CONTRAST:
            warnings.append(f"{sid}: best text contrast on {bg} is {c} < {MIN_CONTRAST}")
        others = [colors[k] for k in ("primary", "accent", "secondary", "background", "text") if colors[k] != bg]
        primary = others[0]
        accent = next((x for x in [colors["accent"], colors["primary"], colors["secondary"]] if x not in (bg, primary)),
                      text)
        scenes[sid] = {"bg": bg, "text": text, "primary": primary, "accent": accent, "contrast": c,
                       "ref_bg": ref_bg}
    return {"scenes": scenes, "ref_roles": {k: roles[k] for k in ("primary", "accent", "text")},
            "warnings": warnings}


def font_role(font_class: str | None, element_role: str | None, brand: dict) -> str:
    """Spec font_class / element role -> brand font key (heading | body | mono)."""
    if font_class == "mono":
        return "mono" if "mono" in brand["fonts"] else "body"
    if font_class in ("display", "script") or element_role in ("headline", "cta", "logo"):
        return "heading"
    return "body"


def asset_for(slot: str, brand: dict, index: int, dark_bg: bool) -> str | None:
    if slot == "logo":
        logo = brand["logo"]
        return logo.get("path_on_dark") if dark_bg and logo.get("path_on_dark") else logo["path"]
    items = brand.get("product_images" if slot == "product" else "images") or []
    return items[index % len(items)]["path"] if items else None

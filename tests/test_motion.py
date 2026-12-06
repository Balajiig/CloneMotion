"""M3/M5: scene runtime + nine templates in Chromium. seek(t) must be a pure function of t (same DOM style
snapshot twice, after other seeks, and across page loads) in 16:9, 9:16 and 1:1, with every slot in frame."""
import json
import re
import subprocess

import pytest

from conftest import ROOT
import motion_host as mh

TEMPLATES = ["kinetic-typography", "logo-reveal", "product-showcase", "image-reveal", "call-to-action",
             "shape-animation", "floating-elements", "icon-animation", "zoom-transition"]
SIZES = {"16:9": (1920, 1080), "9:16": (1080, 1920), "1:1": (1080, 1080)}
FIX = ROOT / "tests/fixtures/brand"
BRAND = json.loads((FIX / "brand.json").read_text())
WORDS = "Fresh cold pressed juice from small valley farms delivered every single morning to your door".split()


def fill(n: int) -> str:
    """Longest copy that fits the slot: worst case for layout."""
    out = ""
    for w in WORDS * 3:
        if len(out) + len(w) + 1 > n:
            return out
        out = f"{out} {w}".strip()
    return out


def config(tpl: str, aspect: str, dur: int = 3000) -> dict:
    meta = json.loads((ROOT / "templates" / tpl / "template.json").read_text())
    c = BRAND["colors"]
    params = {"colors": {"bg": c["background"], "text": c["text"], "primary": c["primary"], "accent": c["accent"]},
              "fonts": {"headline": "heading", "body": "body"},
              "assets": {"logo": "logo-light.svg", "product": "products/bottle.svg", "image": "images/hills.svg"},
              "beats": {}, "seed": 4242, "icons": ["clock", "leaf", "box"]}
    return {"aspect": aspect, "brand": {"fonts": BRAND["fonts"]},
            "scene": {"id": "B1", "template": tpl, "duration_ms": dur, "params": params,
                      "copy": {k: fill(v["max"]) for k, v in meta["copy"].items()}}}


@pytest.fixture(scope="module")
def browser():
    if mh.gsap_path() is None:
        pytest.skip("GSAP not vendored: npm i && npm run vendor:gsap (or set CM_GSAP)")
    reason = mh.build()
    if reason:
        pytest.skip(reason)
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as p:
        from engine.render import launch
        b = launch(p)
        yield b
        b.close()


def load(browser, tpl, aspect, blocked=None):
    w, h = SIZES[aspect]
    page = browser.new_page(viewport={"width": w, "height": h})
    state = mh.open_scene(page, config(tpl, aspect), FIX, blocked)
    assert state["ready"], state
    return page


@pytest.mark.parametrize("aspect", list(SIZES))
@pytest.mark.parametrize("tpl", TEMPLATES)
def test_seek_is_deterministic_and_in_frame(browser, tpl, aspect):
    blocked = []
    page = load(browser, tpl, aspect, blocked)
    try:
        times = [0, 450, 1111, 2999]
        first = {t: mh.snap(page, t) for t in times}
        assert len(set(first.values())) > 1, "nothing animates"
        for t in times:
            assert mh.snap(page, t) == first[t]                       # same t twice
        for t in reversed(times):
            mh.snap(page, 3000)
            assert mh.snap(page, t) == first[t]                       # after seeking elsewhere
        mh.snap(page, 3000)
        out = page.evaluate("""() => {
          const st = document.getElementById('cm-stage').getBoundingClientRect();
          return Array.from(document.querySelectorAll('[data-slot]:not([data-empty]), img[data-asset]:not([data-empty])'))
            .map(e => { const r = e.getBoundingClientRect();
              return [e.dataset.slot || e.dataset.asset, r.left - st.left, r.top - st.top, st.right - r.right, st.bottom - r.bottom, r.width * r.height]; })
            .filter(([n, l, t, ri, b]) => Math.min(l, t, ri, b) < -1); }""")
        assert out == [], f"outside the frame at the end: {out}"
        assert blocked == []
    finally:
        page.close()


@pytest.mark.parametrize("tpl", TEMPLATES)
def test_same_frames_across_page_loads(browser, tpl):
    snaps = []
    for _ in range(2):
        page = load(browser, tpl, "16:9")
        snaps.append([mh.snap(page, t) for t in (0, 700, 1500, 2600)])
        page.close()
    assert snaps[0] == snaps[1]


def test_seed_changes_seeded_detail_only(browser):
    page = browser.new_page(viewport={"width": 1920, "height": 1080})
    cfg = config("kinetic-typography", "16:9")
    cfg["scene"]["params"]["seed"] = 99
    mh.open_scene(page, cfg, FIX)
    other = mh.snap(page, 300)
    page.close()
    page = load(browser, "kinetic-typography", "16:9")
    base = mh.snap(page, 300)
    end = mh.snap(page, 2999)
    page.close()
    assert other != base                                              # seeded word tilt differs mid-entry
    page = browser.new_page(viewport={"width": 1920, "height": 1080})
    mh.open_scene(page, cfg, FIX)
    assert mh.snap(page, 2999) == end                                 # but settles to the same layout
    page.close()


def test_unknown_template_reports_error(browser):
    page = browser.new_page(viewport={"width": 1920, "height": 1080})
    cfg = config("kinetic-typography", "16:9")
    cfg["scene"]["template"] = "nope"
    state = mh.open_scene(page, cfg, FIX)
    page.close()
    assert not state["ready"] and "unknown template nope" in state["error"]


def test_host_never_serves_reference_material(tmp_path):
    for path in ("/input/reference.mp4", "/analysis/frames/S1_0ms.jpg", "/cache/x/frames.npz", "/brand/../input/a.mp4",
                 "/templates/kinetic-typography/template.ts", "/engine/analyzer/spec.py"):
        assert mh.resolve(path, tmp_path) is None, path
    assert mh.resolve("/brand/logo.svg", tmp_path) == tmp_path / "logo.svg"


def test_motion_sources_avoid_nondeterminism():
    srcs = [*(ROOT / "engine/motion/src").glob("*.ts"), *(ROOT / "templates").glob("*/template.ts")]
    assert len(srcs) >= 9
    for f in srcs:
        code = f.read_text()
        assert not re.search(r"Math\.random|Date\.now|performance\.now|new Date\(|requestAnimationFrame|setTimeout", code), f
        assert ".play(" not in code, f


def test_prng_is_seeded():
    if mh.build():
        pytest.skip("TypeScript compiler not found")
    js = ("import {mulberry32} from './dist/engine/motion/src/prng.js';"
          "const a=mulberry32(7),b=mulberry32(7),c=mulberry32(8);const xs=[...Array(5)].map(()=>a.next());"
          "console.log(JSON.stringify({xs, ys:[...Array(5)].map(()=>b.next()), zs:[...Array(5)].map(()=>c.next())}))")
    out = json.loads(subprocess.run(["node", "--input-type=module", "-e", js], cwd=ROOT, capture_output=True,
                                    text=True, check=True).stdout)
    assert out["xs"] == out["ys"] and out["xs"] != out["zs"] and all(0 <= x < 1 for x in out["xs"])

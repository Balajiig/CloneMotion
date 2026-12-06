"""M4/M5: generate (file:// pages), frame plan, parts, render cache / partial re-render, formats, xfade, validate-video."""
import copy
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import ROOT
import motion_host as mh
from engine import compose, render, storyboard
from engine.common import read_json

CM = str(ROOT / "bin/clonemotion")
FIX = ROOT / "tests/fixtures/brand"
BRAND = json.loads((FIX / "brand.json").read_text())
TPL = ["kinetic-typography", "product-showcase", "image-reveal", "call-to-action"]
COPY = {"kinetic-typography": {"headline": "Pressed this morning.", "sub": "Cold-pressed in the valley."},
        "product-showcase": {"headline": "Branch to bottle", "b1": "Picked within 24 hours", "b2": "Nothing added"},
        "image-reveal": {"headline": "Just fruit.", "sub": "Bottles come back to be refilled."},
        "call-to-action": {"headline": "Taste the harvest.", "cta": "Order a crate"}}
ASSETS = {"logo": "logo-light.svg", "product": "products/bottle.svg", "image": "images/hills.svg"}


def make_storyboard(aspect="16:9", dur=1000, trans=("cut", "cut", "fade", "cut"), tdur=400):
    c = BRAND["colors"]
    scenes = []
    for i, (tpl, tr) in enumerate(zip(TPL, trans)):
        meta = json.loads((ROOT / "templates" / tpl / "template.json").read_text())
        scenes.append({"id": f"B{i + 1}", "ref_scene": None, "template": tpl, "duration_ms": dur,
                       "copy": COPY[tpl],
                       "params": {"colors": {"bg": c["background"], "text": c["text"], "primary": c["primary"],
                                             "accent": c["accent"]},
                                  "fonts": {"headline": "heading", "body": "body"},
                                  "assets": {k: ASSETS[k] for k in meta["assets"]},
                                  "transition_in": {"type": tr, "dur_ms": tdur if tr != "cut" else 0, "ease": "power2.inOut"},
                                  "beats": {}, "seed": 11 + i, "ambient": 0.03}})
    return {"v": "storyboard/1", "project": "rp", "aspect": aspect, "fps": 30, "scenes": scenes}


@pytest.fixture(scope="module")
def deps():
    if mh.gsap_path() is None:
        pytest.skip("GSAP not vendored: npm i && npm run vendor:gsap (or set CM_GSAP)")
    reason = mh.build()
    if reason:
        pytest.skip(reason)
    pytest.importorskip("playwright.sync_api")


@pytest.fixture()
def proj(tmp_path, deps):
    env = {**os.environ, "CM_PROJECTS": str(tmp_path)}
    subprocess.run([CM, "init", "rp"], env=env, check=True, capture_output=True)
    subprocess.run([CM, "brand", "init", "rp", "--from", str(FIX)], env=env, check=True, capture_output=True)
    pdir = tmp_path / "rp"
    sbp = pdir / "storyboard/storyboard.json"

    def write(sb):
        sbp.write_text(json.dumps(sb))

    def cm(*args, ok=True):
        p = subprocess.run([CM, *args, "--json"], env=env, capture_output=True, text=True, timeout=600)
        if ok:
            assert p.returncode == 0, p.stderr[-1500:]
        return json.loads(p.stdout) if p.stdout.strip() else {"code": p.returncode, "stderr": p.stderr}

    write(make_storyboard())
    return {"env": env, "pdir": pdir, "write": write, "cm": cm}


# plan / retime (no browser) ----------------------------------------------------------------------------------
def test_plan_frames_for_cut_page_and_xfade():
    sb = make_storyboard(trans=("cut", "cut", "fade", "dissolve"))
    pl = compose.plan(sb, 30)
    c = {x["id"]: x for x in pl["clips"]}
    assert [c[k]["mode"] for k in ("B1", "B2", "B3", "B4")] == ["cut", "cut", "page", "xfade"]
    assert c["B3"]["overlap_f"] == 12 and c["B2"]["frames"] == 30 - 12          # B2 cut short; B3 draws the fade
    assert c["B3"]["under"] == {"id": "B2", "offset_ms": 600.0} and c["B3"]["frames"] == 30   # B3 full (B4 xfade)
    assert [c[k]["start_f"] for k in ("B1", "B2", "B3", "B4")] == [0, 30, 48, 66]
    assert pl["frames"] == 4 * 30 - 12 - 12 == 96


def test_retime_hits_target_and_keeps_beats():
    sb = make_storyboard(trans=("cut", "cut", "fade", "cut"))
    sb["scenes"][0]["params"]["beats"] = {"headline": {"type": "move", "t_ms": 150, "dur_ms": 600, "ease": "power3.out",
                                                       "dir": "up", "src": "measured", "conf": 0.9}}
    out = storyboard.retime(copy.deepcopy(sb), 7000)
    assert compose.plan(out, 30)["frames"] == 210
    assert out["scenes"][0]["params"]["beats"]["headline"]["t_ms"] == 150
    assert out["scenes"][0]["params"]["beats"]["headline"]["dur_ms"] == 600
    short = storyboard.retime(copy.deepcopy(sb), 1500)
    for s in short["scenes"]:
        for b in s["params"]["beats"].values():
            assert b["t_ms"] + b["dur_ms"] <= s["duration_ms"]


def test_worker_count_bounds():
    assert render.workers(1) == 1
    assert 2 <= render.workers(8) <= 4


# generate ----------------------------------------------------------------------------------------------------
def test_generate_writes_self_contained_file_pages(proj):
    out = proj["cm"]("generate", "rp")
    assert out["format"] == "16x9" and len(out["scenes"]) == 4
    for s in out["scenes"]:
        html = Path(s["page"]).read_text()
        assert "window.__CM_CONFIG__" in html and "__CM_TEMPLATES__" in html
        assert not any(line.startswith(("import ", "export ")) for line in html.splitlines())
        assert 'src="http' not in html and "url(http" not in html and "fetch(" not in html.split("__CM_TEMPLATES__")[0]
    b3 = json.loads((proj["pdir"] / "scenes/16x9/B3/scene.json").read_text())
    assert b3["mode_in"] == "page" and b3["under"]["id"] == "B2"
    again = proj["cm"]("generate", "rp")
    assert again["written"] == [] and not again["compiled"]                    # idempotent


def test_parts_are_fixed_chunks_with_xfade_overlaps():
    sb = make_storyboard(dur=7000, trans=("cut", "dissolve", "fade", "cut"))
    pl = compose.plan(sb, 30)
    keys = {c["id"]: c["id"].lower() * 12 for c in pl["clips"]}
    fparts, xfades, order = render.parts(pl, keys, chunk=90)
    b1 = [(p["a"], p["b"], p["role"]) for p in fparts if p["clip"] == "B1"]
    assert b1 == [(0, 90, "body"), (90, 180, "body"), (180, 198, "body"), (198, 210, "tail")]
    b2 = [(p["a"], p["b"], p["role"]) for p in fparts if p["clip"] == "B2"]
    assert b2[0] == (0, 12, "head") and b2[1] == (12, 90, "body")
    assert len(xfades) == 1 and xfades[0]["frames"] == 12 and order.index(xfades[0]["file"]) == 3
    frames = sum(p["b"] - p["a"] for p in fparts if p["role"] == "body") + sum(x["frames"] for x in xfades)
    assert frames == pl["frames"]                                              # output = body parts + xfades


def test_cdp_capture_matches_playwright_screenshot(proj):
    import cv2
    import numpy as np
    proj["cm"]("generate", "rp", "--format", "9x16")
    page = proj["pdir"] / "scenes/9x16/B3/index.html"
    from playwright.sync_api import sync_playwright
    dec = lambda b: cv2.imdecode(np.frombuffer(b, np.uint8), cv2.IMREAD_COLOR)
    with sync_playwright() as p:
        b = render.launch(p)
        pg = render.open_page(b, page, (1080, 1920), None)
        snap = render.Shooter(pg, "png")
        for n in (0, 9, 23):
            assert np.array_equal(dec(snap(n * 1000 / 30)), dec(render.shot(pg, n * 1000 / 30, "png")))
        b.close()


def test_frame_n_is_identical_across_fresh_pages(proj):
    proj["cm"]("generate", "rp", "--format", "9x16")
    page = proj["pdir"] / "scenes/9x16/B3/index.html"                         # includes the in-page fade
    from playwright.sync_api import sync_playwright
    hashes = []
    with sync_playwright() as p:
        b = render.launch(p)
        for _ in range(2):
            pg = render.open_page(b, page, (1080, 1920), None)
            hashes.append([hashlib.sha1(render.shot(pg, n * 1000 / 30, "png")).hexdigest() for n in (0, 5, 17, 29)])
            pg.close()
        b.close()
    assert hashes[0] == hashes[1]
    assert len(set(hashes[0])) == 4                                            # and the frames do change


# render ------------------------------------------------------------------------------------------------------
def test_cache_skip_and_partial_rerender(proj):
    first = proj["cm"]("render", "rp", "--preview")
    assert sorted(first["rendered"]) == ["B1", "B2", "B3", "B4"] and first["out"]
    again = proj["cm"]("render", "rp", "--preview")
    assert again["rendered"] == [] and sorted(again["cached"]) == ["B1", "B2", "B3", "B4"] and not again["joined"] and again["parts"] == 0
    sb = json.loads((proj["pdir"] / "storyboard/storyboard.json").read_text())
    sb["scenes"][0]["copy"]["headline"] = "Squeezed at dawn."                  # B2 enters on a cut: only B1 changes
    proj["write"](sb)
    edited = proj["cm"]("render", "rp", "--preview")
    assert edited["rendered"] == ["B1"] and edited["joined"]
    sb["scenes"][1]["copy"]["headline"] = "Picked today"                        # B3 fades in over B2: both change
    proj["write"](sb)
    assert sorted(proj["cm"]("render", "rp", "--preview")["rendered"]) == ["B2", "B3"]
    clips = sorted(p.name.split(".")[0] for p in (proj["pdir"] / "render/16x9-preview/clips").glob("*.mp4"))
    assert clips == ["B1", "B2", "B3", "B4"]                                    # superseded parts removed
    forced = proj["cm"]("render", "rp", "--preview", "--force", "--scenes", "B4")
    assert forced["rendered"] == ["B4"] and forced["missing"] == [] and forced["out"]


def test_scenes_flag_renders_only_selected(proj):
    proj["cm"]("render", "rp", "--preview")
    sb = json.loads((proj["pdir"] / "storyboard/storyboard.json").read_text())
    sb["scenes"][0]["copy"]["headline"] = "Changed one"
    sb["scenes"][3]["copy"]["cta"] = "Order today"
    proj["write"](sb)
    part = proj["cm"]("render", "rp", "--preview", "--scenes", "B4")
    assert part["rendered"] == ["B4"] and part["missing"] == ["B1"] and part["out"] is None
    full = proj["cm"]("render", "rp", "--preview")
    assert full["rendered"] == ["B1"] and full["out"]
    bad = proj["cm"]("render", "rp", "--preview", "--scenes", "S9", ok=False)
    assert bad["error"]["code"] == "usage"


@pytest.mark.parametrize("fmt,size", [("16x9", (854, 480)), ("9x16", (480, 854)), ("1x1", (480, 480))])
def test_all_formats_produce_valid_mp4(proj, fmt, size):
    out = proj["cm"]("render", "rp", "--preview", "--format", fmt)
    assert out["size"] == list(size)
    v = proj["cm"]("validate-video", out["path"])
    assert v["ok"], v["errors"]
    g = v["got"]
    assert (g["w"], g["h"], g["codec"], g["pix_fmt"], g["audio"], g["faststart"]) == (*size, "h264", "yuv420p", False, True)
    assert g["frames"] == out["frames"] == 15 * 4 - 6


def test_final_render_native_30fps(proj):
    out = proj["cm"]("render", "rp", "--format", "1x1")
    v = proj["cm"]("validate-video", out["path"])
    assert v["ok"], v["errors"]
    assert (v["got"]["w"], v["got"]["h"], v["got"]["frames"]) == (1080, 1080, 4 * 30 - 12)
    assert abs(v["got"]["fps"] - 30) < 0.01


def test_xfade_fallback(proj):
    proj["write"](make_storyboard(trans=("cut", "dissolve", "fade", "cut")))
    out = proj["cm"]("render", "rp", "--preview")
    assert ["B2", "xfade", "dissolve"] in out["transitions"]
    cdir = proj["pdir"] / "render/16x9-preview/clips"
    assert len(list(cdir.glob("B2.xfade.*.mp4"))) == 1                       # only the overlap is re-encoded
    v = proj["cm"]("validate-video", out["path"])
    assert v["ok"], v["errors"]
    assert v["got"]["frames"] == out["frames"] == 60 - 6 - 6
    sb = json.loads((proj["pdir"] / "storyboard/storyboard.json").read_text())
    sb["scenes"][3]["copy"]["cta"] = "Order today"                            # far from the xfade: B2 parts kept
    proj["write"](sb)
    again = proj["cm"]("render", "rp", "--preview")
    assert again["rendered"] == ["B4"] and len(list(cdir.glob("B2.xfade.*.mp4"))) == 1


# validate-video negatives ------------------------------------------------------------------------------------
def _lavfi(tmp: Path, name: str, src: str, extra=()) -> Path:
    out = tmp / name
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", src, *extra, "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", str(out)], check=True)
    return out


def test_validate_video_flags_black_and_frozen(tmp_path):
    black = _lavfi(tmp_path, "black.mp4", "color=c=black:s=320x240:r=30:d=3", ("-movflags", "+faststart"))
    p = subprocess.run([CM, "validate-video", str(black), "--json"], capture_output=True, text=True)
    out = json.loads(p.stdout)
    assert p.returncode == 1 and any("black frames" in e for e in out["errors"])
    assert any("timeline not advancing" in e for e in out["errors"])


def test_validate_video_checks_targets_and_faststart(tmp_path):
    clip = _lavfi(tmp_path, "t.mp4", "testsrc2=s=320x240:r=30:d=2")             # no +faststart
    p = subprocess.run([CM, "validate-video", str(clip), "--json", "--w", "320", "--h", "240", "--fps", "25",
                        "--duration-ms", "3000", "--frames", "60"], capture_output=True, text=True)
    errs = " | ".join(json.loads(p.stdout)["errors"])
    assert p.returncode == 1 and "fps 30.0 != 25" in errs and "not within 1 frame" in errs and "faststart" in errs
    assert "frame count" not in errs and "w " not in errs
    ok = _lavfi(tmp_path, "ok.mp4", "testsrc2=s=320x240:r=30:d=2", ("-movflags", "+faststart"))
    p = subprocess.run([CM, "validate-video", str(ok), "--json", "--fps", "30", "--frames", "60", "--duration-ms", "2000"],
                       capture_output=True, text=True)
    assert p.returncode == 0, p.stdout
    missing = subprocess.run([CM, "validate-video", str(tmp_path / "nope.mp4"), "--json"], capture_output=True, text=True)
    assert missing.returncode == 1 and json.loads(missing.stdout)["error"]["code"] == "not_found"

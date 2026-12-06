"""M2: scenes, transitions, elements, easing, text, spec vs the fixture's ground truth + synthetic units."""
import json
import os
import subprocess

import numpy as np
import pytest

from conftest import ROOT

cv2 = pytest.importorskip("cv2")
from engine.analyzer import easing, elements, scenes  # noqa: E402
from engine.analyzer.text import iou  # noqa: E402
from engine.validate import semantic_errors  # noqa: E402

CM = str(ROOT / "bin/clonemotion")
FAMILY = {"power2.inOut": "ease-in-out", "power2.out": "ease-out", "linear": "linear"}


@pytest.fixture(scope="module")
def proj(tmp_path_factory, reference):
    env = {**os.environ, "CM_PROJECTS": str(tmp_path_factory.mktemp("p"))}
    p = subprocess.run([CM, "analyze", str(reference[0]), "--project", "rv", "--json"], env=env,
                       capture_output=True, text=True, timeout=600)
    assert p.returncode == 0, p.stderr
    pdir = os.path.join(env["CM_PROJECTS"], "rv")
    load = lambda f: json.load(open(os.path.join(pdir, "analysis", f)))
    truth = json.loads(reference[1].read_text())
    return {"env": env, "pdir": pdir, "load": load, "truth": truth}


# scenes / transitions vs truth -------------------------------------------------------------------------------
def test_scene_boundaries_within_one_frame(proj):
    sc = proj["load"]("scenes.json")["scenes"]
    frame = 1000 / 30
    got = [s["in"] for s in sc[1:]]
    want = proj["truth"]["boundaries"]
    assert len(got) == len(want) == 3
    for g, w in zip(got, want):
        assert abs(g["t_ms"] - w["t_ms"]) <= frame + 1, (g, w)
    assert got[0]["frame"] == 90 and got[2]["frame"] == 270


def test_fade_detected_as_fade(proj):
    tr = proj["load"]("scenes.json")["scenes"][2]["in"]
    assert tr["type"] == "fade" and abs(tr["dur_ms"] - 500) <= 67 and tr["conf"] >= 0.8
    assert tr["ease"]["family"] == "linear"
    cuts = [proj["load"]("scenes.json")["scenes"][i]["in"]["type"] for i in (1, 3)]
    assert cuts == ["cut", "cut"]


# elements + easing vs truth ----------------------------------------------------------------------------------
def _match(spec_scene, truth_el):
    best = max(spec_scene["elements"], key=lambda e: iou(e["bbox_norm"]["v"], truth_el["bbox_end"]))
    assert iou(best["bbox_norm"]["v"], truth_el["bbox_end"]) > 0.5, truth_el["id"]
    return best


def test_every_truth_element_found_with_correct_ease_family(proj):
    spec = proj["load"]("motion-spec.json")
    for ts, ss in zip(proj["truth"]["scenes"], spec["scenes"]):
        assert len(ss["elements"]) == len(ts["elements"]), ss["id"]
        for te in ts["elements"]:
            e = _match(ss, te)
            m = te.get("motion")
            if not m:
                assert e["entry"]["type"]["v"] == "none"
                continue
            ent = e["entry"]
            assert easing.MODELS[ent["ease"]["v"]][0] == FAMILY[m["ease"]], (te["id"], ent["ease"])
            assert abs(ent["t0"]["v"] - m["t0"]) <= 100, (te["id"], ent["t0"])
            if ent["t0"]["src"] == "measured":            # off-frame starts make duration inferred only
                assert abs(ent["dur"]["v"] - m["dur"]) <= 0.1 * m["dur"] + 34, (te["id"], ent["dur"])
            want_type = "fade" if m["type"] == "fade" else None
            if want_type:
                assert ent["type"]["v"] == "fade"
            else:
                dx, dy = m["to"][0] - m["from"][0], m["to"][1] - m["from"][1]
                want_dir = ("right" if dx > 0 else "left") if abs(dx) >= abs(dy) else ("down" if dy > 0 else "up")
                assert ent["dir"]["v"] == want_dir and ent["type"]["v"] in ("move", "slide")
                assert "path" in e and len(e["path"]) >= 3


def test_offscreen_entries_are_slides_with_inferred_timing(proj):
    spec = proj["load"]("motion-spec.json")
    for sid, tid in (("S2", "S2.square"), ("S3", "S3.bar")):
        ts = next(s for s in proj["truth"]["scenes"] if s["id"] == sid)
        e = _match(next(s for s in spec["scenes"] if s["id"] == sid), next(x for x in ts["elements"] if x["id"] == tid))
        assert e["entry"]["type"]["v"] == "slide" and e["entry"]["t0"]["src"] == "inferred"


def test_backgrounds_and_text(proj):
    spec = proj["load"]("motion-spec.json")
    for ts, ss in zip(proj["truth"]["scenes"], spec["scenes"]):
        got = ss["bg"]["colors"]["v"][0]
        assert sum(abs(int(got[i:i + 2], 16) - int(ts["bg"][i:i + 2], 16)) for i in (1, 3, 5)) < 20
        title = next(x for x in ts["elements"] if x["kind"] == "text")
        e = _match(ss, title)
        assert "text" in e and e["role"]["v"] == "headline" and e["role"]["src"] == "inferred"
        assert abs(e["text"]["size_norm"]["v"] - title["cap_h_norm"]) < 0.02      # glyph height ~ cap height
        assert e["text"]["content"]["src"] == "assumed"          # content comes from Claude, not OCR


def test_scenes_md_table(proj):
    md = open(os.path.join(proj["pdir"], "analysis/scenes.md")).read()
    rows = [line for line in md.splitlines() if line.startswith("| S")]
    assert len(rows) == 4 and "fade 500ms linear" in rows[2] and "power2.inOut" in rows[0]


# spec validation ---------------------------------------------------------------------------------------------
def test_spec_validates_and_is_compact(proj):
    pytest.importorskip("jsonschema")
    path = os.path.join(proj["pdir"], "analysis/motion-spec.json")
    assert "\n" not in open(path).read() and os.path.getsize(path) < 20_000
    p = subprocess.run([CM, "validate", "rv", "--json"], env=proj["env"], capture_output=True, text=True)
    out = json.loads(p.stdout)
    assert p.returncode == 0 and out["ok"] and out["errors"] == []


def test_corrupt_spec_fails_validation(proj, tmp_path):
    pytest.importorskip("jsonschema")
    path = os.path.join(proj["pdir"], "analysis/motion-spec.json")
    good = open(path).read()
    spec = json.loads(good)
    del spec["scenes"][1]["elements"][0]["entry"]["ease"]["src"]        # leaf without evidence
    spec["scenes"][2]["t0_ms"]["v"] = 7000                               # gap / overlap
    spec["scenes"][0]["transition_in"]["type"]["v"] = "teleport"         # not in enum
    try:
        open(path, "w").write(json.dumps(spec))
        p = subprocess.run([CM, "validate", "rv", "--json"], env=proj["env"], capture_output=True, text=True)
        out = json.loads(p.stdout)
        assert p.returncode == 1 and not out["ok"]
        msgs = " ".join(e["path"] + " " + e["msg"] for e in out["errors"])
        assert "'src' is a required property" in msgs and "teleport" in msgs and "gap/overlap" in msgs
    finally:
        open(path, "w").write(good)


def test_semantic_checks_without_schema():
    spec = {"video": {"dur_ms": {"v": 1000}}, "scenes": [
        {"id": "S1", "t0_ms": {"v": 0}, "t1_ms": {"v": 600}, "elements": [{"id": "S2.e1", "path": []}]},
        {"id": "S3", "t0_ms": {"v": 600}, "t1_ms": {"v": 500}, "elements": []}]}
    msgs = [e["msg"] for e in semantic_errors(spec)]
    assert any("not under S1" in m for m in msgs) and any("should be S2" in m for m in msgs)
    assert any("<= t0_ms" in m for m in msgs) and any("video is 1000" in m for m in msgs)


# caching + annotations ---------------------------------------------------------------------------------------
def test_annotations_only_rebuild_spec(proj):
    env, pdir = proj["env"], proj["pdir"]
    ann = os.path.join(pdir, "analysis/annotations.json")
    spec = proj["load"]("motion-spec.json")
    title = next(e for e in spec["scenes"][0]["elements"] if "text" in e)
    json.dump({title["id"]: {"role": "headline", "text": "ALPHA", "font_class": "sans", "layer": 3, "conf": 0.7},
               "S9.e1": {"role": "logo"}}, open(ann, "w"))
    try:
        p = subprocess.run([CM, "analyze", os.path.join(pdir, "input/reference.mp4"), "--project", "rv", "--json"],
                           env=env, capture_output=True, text=True, timeout=300)
        out = json.loads(p.stdout)
        assert out["computed"] == ["spec"], out
        assert "unknown element S9.e1" in p.stderr
        e = next(x for x in proj["load"]("motion-spec.json")["scenes"][0]["elements"] if x["id"] == title["id"])
        assert e["text"]["content"] == {"v": "ALPHA", "src": "inferred", "conf": 0.7,
                                        "note": "evidence only, never output copy"}
        assert e["layer"]["v"] == 3 and e["text"]["font_class"]["src"] == "inferred"
    finally:
        os.remove(ann)


# synthetic units: transitions ---------------------------------------------------------------------------------
def _texture(seed, h=90, w=160):
    rng = np.random.default_rng(seed)
    img = cv2.resize(rng.integers(0, 256, (h // 6, w // 6, 3), dtype=np.uint8), (w, h), interpolation=cv2.INTER_CUBIC)
    return cv2.GaussianBlur(img, (5, 5), 0)


def test_classify_fade():
    a, b = _texture(1), _texture(2)
    mids = [np.rint(a * (1 - k / 8) + b * (k / 8)).astype(np.uint8) for k in range(1, 8)]
    assert scenes.classify(a, mids, b)["type"] == "fade"


def test_classify_wipe_direction():
    a, b = _texture(1), _texture(2)
    mids = []
    for k in range(1, 8):
        m = a.copy()
        m[:, : 160 * k // 8] = b[:, : 160 * k // 8]
        mids.append(m)
    r = scenes.classify(a, mids, b)
    assert (r["type"], r["dir"]) == ("wipe", "right")


def test_classify_slide_direction():
    big = np.concatenate([_texture(1), _texture(2)], axis=1)          # A | B side by side
    frames = [big[:, s:s + 160].copy() for s in range(0, 161, 20)]      # camera pans right -> content moves left
    r = scenes.classify(frames[0], frames[1:-1], frames[-1])
    assert (r["type"], r["dir"]) == ("slide", "left")


def test_classify_zoom_in():
    a, b = _texture(3), _texture(4)
    mids = []
    for k in range(1, 7):
        s = 1 + 0.08 * k
        M = cv2.getRotationMatrix2D((79.5, 44.5), 0, s)
        mids.append(cv2.warpAffine(a, M, (160, 90), borderMode=cv2.BORDER_REFLECT))
    r = scenes.classify(a, mids, b)
    assert (r["type"], r["dir"]) == ("zoom", "in")


def test_classify_cut():
    assert scenes.classify(_texture(1), [], _texture(2))["type"] == "cut"


def test_threshold_and_candidates():
    s = np.array([0.01, 0.012, 0.011, 0.4, 0.01, 0.09, 0.1, 0.08, 0.012])
    thr = scenes.threshold(s)
    assert thr == pytest.approx(0.05) and scenes.candidates(s, thr) == [(3, 3), (5, 7)]
    assert scenes.extent(np.array([0, 0, 0.001, 0.03, 0.03, 0.015, 0.0005, 0])) == (3, 3, 5)


# synthetic units: easing + tracking ----------------------------------------------------------------------------
@pytest.mark.parametrize("name", ["linear", "power2.out", "power2.inOut", "back.out", "expo.out", "sine.in"])
def test_fit_recovers_family(name):
    t = np.arange(0, 2000, 1000 / 12)
    y = 0.2 + 0.5 * easing.ease(name, (t - 400) / 1000)
    fit = easing.fit(t, y, [0.7], True, np.arange(200, 601, 33.3), np.arange(500, 1501, 33.3))
    assert fit["family"] == easing.MODELS[name][0]
    assert abs(fit["t0"] - 400) <= 34 and abs(fit["dur"] - 1000) <= 70 and fit["err"] < 0.02
    assert fit["bezier"].startswith("cubic-bezier(")


def test_fit_with_fixed_endpoints():
    t = np.arange(0, 1500, 1000 / 12)
    y = 1.0 + (0.5 - 1.0) * easing.ease("power2.out", (t - 300) / 800)
    fit = easing.fit(t, y, [0.5], True, np.arange(0, 600, 33.3), np.arange(300, 1300, 33.3), D=[0.5])
    assert fit["ease"] in ("power2.out", "power1.out", "power3.out") and abs(fit["t0"] - 300) <= 34


def test_quality_mapping():
    assert easing.quality(0.01)[0] == "measured" and easing.quality(0.2) == ("inferred", 0.25)


def test_tracking_survives_crossing():
    """Two differently coloured squares cross; identities must survive the overlap (occlusion gap)."""
    h, w = 270, 480
    times = [int(k * 1000 / 12) for k in range(24)]
    comps = []
    for k, _ in enumerate(times):
        img = np.zeros((h, w, 3), np.uint8)
        xa = int(40 + 16 * k)
        xb = int(w - 80 - 16 * k)
        cv2.rectangle(img, (xa, 110), (xa + 40, 150), (0, 0, 255), -1)
        cv2.rectangle(img, (xb, 110), (xb + 40, 150), (255, 0, 0), -1)
        comps.append(elements.components(img, np.array([0, 0, 0], np.int16)))
    tracks = elements.track(comps, times)
    assert len(tracks) == 2
    for tr in tracks:
        xs = [o["cx"] for o in tr]
        assert xs == sorted(xs) or xs == sorted(xs, reverse=True)     # monotonic: no identity swap
        assert tr[0]["t"] == 0 and tr[-1]["t"] == times[-1]


def test_border_bg_modal():
    f = np.full((2, 90, 160, 3), (30, 60, 90), np.uint8)
    f[:, 30:60, 50:110] = 255
    bg = elements.border_bg(f)
    assert bg["type"] == "solid" and bg["colors"] == ["#5a3c1e"] and bg["share"] == 1.0

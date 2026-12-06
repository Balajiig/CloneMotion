"""M3: storyboard draft from the fixture's motion spec + the sample brand; storyboard validation."""
import copy
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import ROOT
from engine import brand as br
from engine import validate

CM = str(ROOT / "bin/clonemotion")
FIX = ROOT / "tests/fixtures/brand"


@pytest.fixture(scope="module")
def sb(analyzed):
    """Copy of the analysed fixture project with the sample brand, storyboard drafted once."""
    env = analyzed["env"]
    pdir = Path(env["CM_PROJECTS"]) / "sb"
    if pdir.exists():
        shutil.rmtree(pdir)
    shutil.copytree(analyzed["pdir"], pdir, ignore=shutil.ignore_patterns("cache", "input"))
    m = json.loads((pdir / "manifest.json").read_text())
    (pdir / "manifest.json").write_text(json.dumps({**m, "name": "sb"}))
    subprocess.run([CM, "brand", "init", "sb", "--from", str(FIX)], env=env, check=True, capture_output=True)
    p = subprocess.run([CM, "storyboard", "sb", "--json"], env=env, capture_output=True, text=True)
    assert p.returncode in (0, 1), p.stderr
    return {"env": env, "pdir": pdir, "out": json.loads(p.stdout),
            "doc": json.loads((pdir / "storyboard/storyboard.json").read_text()),
            "spec": json.loads((pdir / "analysis/motion-spec.json").read_text()),
            "brand": json.loads((pdir / "brand/brand.json").read_text())}


def test_draft_maps_each_reference_scene(sb):
    out, doc = sb["out"], sb["doc"]
    assert out["ok"] and out["errors"] == [], out["errors"]
    assert [s["template"] for s in doc["scenes"]] == ["kinetic-typography", "product-showcase", "image-reveal",
                                                      "call-to-action"]
    assert [s["ref_scene"] for s in doc["scenes"]] == ["S1", "S2", "S3", "S4"]
    for s, ref in zip(doc["scenes"], sb["spec"]["scenes"]):
        assert s["duration_ms"] == ref["t1_ms"]["v"] - ref["t0_ms"]["v"]
        assert s["params"]["transition_in"]["type"] == ref["transition_in"]["type"]["v"]


def test_beats_copy_reference_timing_easing_direction(sb):
    b = {s["id"]: s["params"]["beats"] for s in sb["doc"]["scenes"]}
    prod = b["B2"]["product"]                       # S2 square: slide down at +300 ms, power1.out
    assert (prod["type"], prod["dir"], prod["ease"], prod["t_ms"], prod["ref"]) == ("slide", "down", "power1.out", 300, "S2.e2")
    acc = b["B1"]["accent"]                          # S1 dot: move right +500, 2000 ms, power2.inOut, with its path
    assert (acc["t_ms"], acc["dur_ms"], acc["ease"], acc["dir"], acc["src"]) == (500, 2000, "power2.inOut", "right", "measured")
    assert acc["path"][0][0] < acc["path"][1][0]
    img = b["B3"]["image"]                           # wipe keeps its type, takes the bar's timing and direction
    assert (img["type"], img["dir"], img["ref"]) == ("wipe", "left", "S3.e2")
    head = b["B4"]["headline"]                       # S4 title fade
    assert (head["type"], head["ease"], head["dir"], head["ref"]) == ("fade", "linear", "none", "S4.e2")
    assert b["B4"]["logo"]["src"] == "assumed"       # a logo never borrows a decor element's motion
    for s in sb["doc"]["scenes"]:
        for k, beat in s["params"]["beats"].items():
            assert beat["t_ms"] + beat["dur_ms"] <= s["duration_ms"], (s["id"], k)


def test_brand_only_colours_fonts_assets_copy(sb):
    brand = sb["brand"]
    lines = {brand["messaging"]["headline"], brand["messaging"]["tagline"], *brand["messaging"]["bullets"], brand["cta"]["text"]}
    for s in sb["doc"]["scenes"]:
        p = s["params"]
        assert set(p["colors"].values()) <= set(brand["colors"].values())
        assert br.contrast(p["colors"]["text"], p["colors"]["bg"]) >= 4.5
        assert set(p["fonts"].values()) <= set(brand["fonts"])
        for rel in p["assets"].values():
            assert (sb["pdir"] / "brand" / rel).is_file()
        assert set(s["copy"].values()) <= lines
    assert sb["doc"]["scenes"][3]["copy"]["cta"] == brand["cta"]["text"]
    assert sb["doc"]["scenes"][3]["params"]["assets"]["logo"] == "logo-light.svg"  # dark bg -> path_on_dark


def test_storyboard_is_idempotent_and_keeps_edits(sb):
    env, path = sb["env"], sb["pdir"] / "storyboard/storyboard.json"
    edited = copy.deepcopy(sb["doc"])
    edited["scenes"][0]["copy"]["headline"] = "Squeezed at dawn."
    path.write_text(json.dumps(edited))
    out = json.loads(subprocess.run([CM, "storyboard", "sb", "--json"], env=env, capture_output=True, text=True).stdout)
    assert out["changed"] is False and out["storyboard_written"] is False
    assert json.loads(path.read_text())["scenes"][0]["copy"]["headline"] == "Squeezed at dawn."
    out = json.loads(subprocess.run([CM, "storyboard", "sb", "--force", "--json"], env=env, capture_output=True, text=True).stdout)
    assert out["storyboard_written"] and json.loads(path.read_text()) == sb["doc"]


def test_validate_covers_all_three_files(sb):
    pytest.importorskip("jsonschema")
    p = subprocess.run([CM, "validate", "sb", "--json"], env=sb["env"], capture_output=True, text=True)
    out = json.loads(p.stdout)
    assert p.returncode == 0 and out["ok"], out["errors"]
    assert [f["file"] for f in out["files"]] == ["analysis/motion-spec.json", "brand/brand.json", "storyboard/storyboard.json"]


def test_corrupt_storyboard_fails(sb):
    pytest.importorskip("jsonschema")
    bad = copy.deepcopy(sb["doc"])
    spec = copy.deepcopy(sb["spec"])
    spec["scenes"][0]["elements"][0]["text"]["content"] = {"v": "ALPHA ONE", "src": "inferred", "conf": 0.7}
    bad["scenes"][0]["copy"]["headline"] = "Alpha one"                    # reference text -> originality error
    bad["scenes"][1]["template"] = "spinning-cube"
    bad["scenes"][2]["copy"]["headline"] = "x" * 61                      # over the slot max
    bad["scenes"][2]["copy"]["tagline"] = "no such slot"
    bad["scenes"][3]["params"]["colors"]["text"] = bad["scenes"][3]["params"]["colors"]["bg"]
    bad["scenes"][3]["params"]["beats"]["button"]["ease"] = "wobble.out"  # template-params schema
    bad["scenes"][3]["params"]["colors"]["accent"] = "#123456"            # not a brand colour
    errs = validate.storyboard_errors(bad, sb["brand"], sb["pdir"] / "brand", spec)
    msgs = " | ".join(e["path"] + " " + e["msg"] for e in errs)
    for needle in ("originality", "unknown template spinning-cube", "61 chars > 60", "no slot 'tagline'",
                   "contrast 1.0", "wobble.out", "not a brand colour"):
        assert needle in msgs, (needle, msgs)

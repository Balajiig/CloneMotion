"""M3: brand profile checks, contrast, colour / font / asset mapping, brand CLI."""
import json
import os
import shutil
import subprocess

import pytest

from conftest import ROOT
from engine import brand as br

CM = str(ROOT / "bin/clonemotion")
FIX = ROOT / "tests/fixtures/brand"


def ev(v):
    return {"v": v, "src": "measured", "conf": 0.9}


def spec_with(bgs, palette):
    return {"scenes": [{"id": f"S{i + 1}", "bg": {"colors": ev([b])}} for i, b in enumerate(bgs)],
            "palette": [{"hex": ev(h)} for h in palette]}


# contrast ----------------------------------------------------------------------------------------------------
def test_contrast_known_values():
    assert br.contrast("#000000", "#ffffff") == 21.0
    assert br.contrast("#ffffff", "#000000") == 21.0          # symmetric
    assert br.contrast("#336699", "#336699") == 1.0
    assert br.contrast("#777777", "#ffffff") == pytest.approx(4.48, abs=0.01)   # classic just-fails-AA grey
    assert br.contrast("#767676", "#ffffff") >= 4.5


def test_fixture_brand_is_clean():
    errors, warnings = br.check_profile(json.loads((FIX / "brand.json").read_text()), FIX)
    assert errors == [] and warnings == []


def test_profile_errors(tmp_path):
    shutil.copytree(FIX, tmp_path / "b")
    doc = json.loads((FIX / "brand.json").read_text())
    doc["colors"]["text"] = "#1a2e25"                                    # too close to the background
    doc["fonts"]["body"]["fallbacks"] = []
    doc["fonts"]["mono"]["fallbacks"] = ["Courier"]                      # no generic family -> warning
    doc["images"][0]["path"] = "images/missing.svg"
    (tmp_path / "b/evil.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"><image href="https://x.y/a.png"/></svg>')
    doc["product_images"][0]["path"] = "evil.svg"
    doc["logo"]["path"] = "../outside.svg"
    errors, warnings = br.check_profile(doc, tmp_path / "b")
    msgs = " | ".join(e["path"] + " " + e["msg"] for e in errors)
    assert "contrast" in msgs and "fonts/body no fallbacks" in msgs and "asset missing" in msgs
    assert "external refs" in msgs and "escapes the brand directory" in msgs
    assert any("generic family" in w["msg"] for w in warnings)


# mapping -----------------------------------------------------------------------------------------------------
def test_color_mapping_by_rank():
    brand = json.loads((FIX / "brand.json").read_text())
    c = brand["colors"]
    # dark navy, saturated orange, pale grey: darkest/least chromatic -> background, most chromatic -> accent
    spec = spec_with(["#13203c", "#e56d51", "#e9e9e9"], ["#13203c", "#e56d51", "#e9e9e9", "#ffffff", "#3355ff"])
    m = br.map_colors(spec, brand)
    s = m["scenes"]
    assert s["S1"]["bg"] == c["background"]
    assert s["S2"]["bg"] == c["accent"]
    assert s["S3"]["bg"] == c["secondary"]
    allowed = set(c.values())
    for sc in s.values():
        assert sc["contrast"] >= br.MIN_CONTRAST and br.contrast(sc["text"], sc["bg"]) >= br.MIN_CONTRAST
        assert {sc["bg"], sc["text"], sc["primary"], sc["accent"]} <= allowed     # never a reference colour
        assert len({sc["bg"], sc["primary"], sc["accent"]}) == 3
    assert m["ref_roles"]["text"] == "#ffffff" and m["warnings"] == []


def test_color_mapping_more_scenes_than_colours_is_deterministic():
    brand = json.loads((FIX / "brand.json").read_text())
    spec = spec_with(["#101010", "#202020", "#e0e0e0", "#ff0000", "#00ff00", "#0000ff"], [])
    a, b = br.map_colors(spec, brand), br.map_colors(spec, brand)
    assert a == b and len(a["scenes"]) == 6
    assert a["scenes"]["S1"]["bg"] == brand["colors"]["background"]


def test_font_and_asset_mapping():
    brand = json.loads((FIX / "brand.json").read_text())
    assert br.font_role("display", "body", brand) == "heading"
    assert br.font_role("sans", "headline", brand) == "heading"
    assert br.font_role("serif", "body", brand) == "body"
    assert br.font_role("mono", "body", brand) == "mono"
    assert br.font_role("mono", "body", {**brand, "fonts": {"heading": {}, "body": {}}}) == "body"
    assert br.asset_for("logo", brand, 0, dark_bg=True) == "logo-light.svg"
    assert br.asset_for("logo", brand, 0, dark_bg=False) == "logo.svg"
    assert br.asset_for("image", brand, 3, False) == brand["images"][1]["path"]       # rotates
    assert br.asset_for("product", {**brand, "product_images": []}, 0, False) is None


# CLI ---------------------------------------------------------------------------------------------------------
@pytest.fixture()
def env(tmp_path):
    e = {**os.environ, "CM_PROJECTS": str(tmp_path)}
    subprocess.run([CM, "init", "bp"], env=e, check=True, capture_output=True)
    return e


def cm(env, *args):
    p = subprocess.run([CM, *args, "--json"], env=env, capture_output=True, text=True)
    return p.returncode, json.loads(p.stdout) if p.stdout.strip() else None


def test_brand_init_template_then_validate_fails_on_missing_assets(env):
    pytest.importorskip("jsonschema")
    code, out = cm(env, "brand", "init", "bp")
    assert code == 0 and out["template"] and not out["cached"]
    code, out = cm(env, "brand", "init", "bp")
    assert code == 0 and out["cached"]                                   # idempotent: never clobbers edits
    code, out = cm(env, "brand", "validate", "bp")
    assert code == 1 and any("asset missing: brand/logo.svg" in e["msg"] for e in out["errors"])


def test_brand_init_from_fixture_validates(env):
    pytest.importorskip("jsonschema")
    code, out = cm(env, "brand", "init", "bp", "--from", str(FIX))
    assert code == 0 and out["copied"] == 6
    code, out = cm(env, "brand", "validate", "bp")
    assert code == 0 and out["ok"] and out["contrast"] >= 4.5, out


def test_brand_validate_without_profile_is_not_found(env):
    code, out = cm(env, "brand", "validate", "bp")
    assert code == 1 and out["error"]["code"] == "not_found"

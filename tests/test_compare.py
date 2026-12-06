"""M5: compare - reference vs rendered output measured by the same analyzer, graded match/similar/differs."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import ROOT
from engine import compare
from test_render import CM, FIX, deps  # noqa: F401  (deps is a fixture)


def test_grading_helpers():
    assert compare.grade_transition("fade", "fade") == "match"
    assert compare.grade_transition("fade", "dissolve") == "similar"
    assert compare.grade_transition("none", "cut") == "match"
    assert compare.grade_transition("slide", "fade") == "differs"
    assert compare.grade_ease("power2.out", "power2.out") == "match"
    assert compare.grade_ease("power2.out", "power3.out") == "similar"
    assert compare.grade_ease("power2.out", "power2.in") == "differs"
    assert compare.de("#10231b", "#10231b") == 0 and compare.de("#000000", "#ffffff") == 100.0


@pytest.fixture(scope="module")
def cp(analyzed, tmp_path_factory, deps):  # noqa: F811
    """Copy of the analysed fixture project with the sample brand, a 9:16 draft storyboard and a preview render."""
    root = tmp_path_factory.mktemp("cmp")
    shutil.copytree(analyzed["pdir"], root / "cp")
    m = json.loads((root / "cp/manifest.json").read_text())
    m["name"] = "cp"
    (root / "cp/manifest.json").write_text(json.dumps(m))
    env = {**os.environ, "CM_PROJECTS": str(root)}
    run = lambda *a, ok=True: subprocess.run([CM, *a, "--json"], env=env, capture_output=True, text=True, timeout=900)
    for args in (("brand", "init", "cp", "--from", str(FIX)), ("storyboard", "cp", "--aspect", "9:16"),
                 ("render", "cp", "--preview")):
        p = run(*args)
        assert p.returncode == 0, p.stderr[-1500:]
    p = run("compare", "cp", "--preview")
    assert p.returncode == 0, p.stderr[-1500:]
    return {"env": env, "pdir": root / "cp", "run": run, "out": json.loads(p.stdout)}


def test_compare_report_grades_structure_and_brand(cp):
    data = json.loads((cp["pdir"] / "qa/9x16-preview/compare.json").read_text())
    v = data["verdict"]
    assert any(x.startswith("scene count: reference 4, output 4") for x in v["matched"])
    tr = data["transitions"]                                                   # a measured type may be uncertain
    assert all(r["vs_ref"] in ("match", "n/a") for r in tr) and sum(r["vs_ref"] == "match" for r in tr) >= 2
    assert [r["plan"] for r in tr] == ["cut", "fade", "cut"]
    assert any(x.startswith("background vs planned brand colour: 4/4 match") for x in v["matched"])
    assert all(r["render"] == "match" for r in data["timing"])                 # cuts land where the plan put them
    assert all(r["vs_ref"] == "match" for r in data["timing"])                 # no retime: reference durations kept
    assert data["palette"]["on_brand_share"] > 0.8 and data["palette"]["ref_min_de"] > 15
    md = (cp["pdir"] / "qa/9x16-preview/compare.md").read_text()
    for h in ("## What matched", "## Only similar", "## Differs", "## Different on purpose", "## Transitions"):
        assert h in md
    assert len(md.splitlines()) <= 80


def test_compare_sheets_are_small_and_cached(cp):
    import cv2
    sheets = cp["out"]["sheets"]
    assert 1 <= len(sheets) <= 3
    for s in sheets:
        h, w = cv2.imread(str(cp["pdir"] / s)).shape[:2]
        assert w <= 1600 and h <= 1600
    again = json.loads(cp["run"]("compare", "cp", "--preview").stdout)
    assert again["measured"] == "cached"


def test_compare_refuses_stale_render(cp):
    sbp = cp["pdir"] / "storyboard/storyboard.json"
    orig = sbp.read_text()
    sb = json.loads(orig)
    sb["scenes"][0]["duration_ms"] += 500
    sbp.write_text(json.dumps(sb))
    try:
        p = cp["run"]("compare", "cp", "--preview")
        assert p.returncode == 1 and json.loads(p.stdout)["error"]["code"] == "stale_render"
    finally:
        sbp.write_text(orig)

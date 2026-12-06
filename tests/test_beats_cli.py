"""M7: `clonemotion beats` + `clonemotion sheet` on synthetic clips with known beats (tests/fixtures/make_reference.py)."""
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from conftest import ROOT
from engine.analyzer import beats as bt
from engine.analyzer import filmstrip as fs

CM = str(ROOT / "bin/clonemotion")


@pytest.fixture(scope="module")
def bk(tmp_path_factory):
    """The one-scene beats clip analysed into project 'bk'."""
    out = tmp_path_factory.mktemp("beats")
    p = subprocess.run([sys.executable, str(ROOT / "tests/fixtures/make_reference.py"), "--beats", "--out", str(out),
                        "--json"], capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, p.stderr
    env = {**os.environ, "CM_PROJECTS": str(out / "p")}
    a = subprocess.run([CM, "analyze", str(out / "beats.mp4"), "--project", "bk", "--json"], env=env,
                       capture_output=True, text=True, timeout=600)
    assert a.returncode == 0, a.stderr[-1500:]
    run = lambda *args: subprocess.run([CM, *args, "--json"], env=env, capture_output=True, text=True, timeout=300)
    return {"env": env, "pdir": out / "p/bk", "truth": json.loads((out / "beats.truth.json").read_text()),
            "run": run, "analyze": json.loads(a.stdout)}


def _digest(pdir: Path) -> str:
    an = pdir / "analysis"
    files = [an / "beats.json", an / "beats.md", *sorted((an / "sheets/beats").glob("*.jpg"))]
    return hashlib.sha1(b"".join(f.read_bytes() for f in files)).hexdigest()


def test_beats_recovered_within_one_frame(bk):
    assert "beats" in bk["analyze"]["computed"] and len(bk["analyze"]["scenes"]) == 1
    data = json.loads((bk["pdir"] / "analysis/beats.json").read_text())
    got = [b for sc in data["scenes"] for b in sc["beats"]]
    want = [t["start_f"] for t in bk["truth"]["beats"]]
    assert len(got) == len(want), [b["id"] for b in got]
    for b, f in zip(got, want):
        start = b["f0"] if b["first"] is None else b["first"]
        assert abs(start - f) <= 1, (b["id"], start, f)
    kinds = [b["kind"] for b in got]
    assert kinds[0] == "hold" and kinds[-1] == "cut" and kinds[1:5] == ["motion"] * 4   # flash = state change mid-motion
    assert all(b["src"] == "measured" for b in got)
    md = (bk["pdir"] / "analysis/beats.md").read_text()
    assert "| S1.B6 |" in md and "what changed" in md


def test_beats_cached_and_deterministic(bk):
    first = _digest(bk["pdir"])
    again = json.loads(bk["run"]("beats", "bk").stdout)
    assert again["cached"] and len(again["beats"]) == 6
    forced = bk["run"]("beats", "bk", "--force")
    assert forced.returncode == 0 and not json.loads(forced.stdout)["cached"]
    assert _digest(bk["pdir"]) == first                       # same input -> identical bytes


def test_one_filmstrip_per_beat_within_limits(bk):
    import cv2
    strips = sorted((bk["pdir"] / "analysis/sheets/beats").glob("*.jpg"))
    assert [p.stem for p in strips] == [f"S1.B{k}" for k in range(1, 7)]
    for p in strips:
        h, w = cv2.imread(str(p)).shape[:2]
        assert w <= fs.MAX_W and h <= fs.MAX_H


def test_sheet_range_crop_cache_and_errors(bk):
    import cv2
    ok = bk["run"]("sheet", "bk", "--start", "3500", "--end", "3866", "--fps", "30", "--crop", "320,150,320,210")
    assert ok.returncode == 0, ok.stderr
    s = json.loads(ok.stdout)
    assert s["frames"] == list(range(105, 117)) and s["crop"] == [320, 150, 320, 210] and not s["cached"]
    assert s["size"][0] <= 1600 and (bk["pdir"] / s["out"]).exists()
    assert json.loads(bk["run"]("sheet", "bk", "--start", "3500", "--end", "3866", "--fps", "30", "--crop",
                                "320,150,320,210").stdout)["cached"]
    beat = json.loads(bk["run"]("sheet", "bk", "--beat", "S1.B5").stdout)
    assert beat["frames"][0] == 105 and len(beat["frames"]) <= 12
    h, w = cv2.imread(str(bk["pdir"] / beat["out"])).shape[:2]
    assert w <= 1600 and h <= 1600
    for args, code in ((("--start", "0", "--end", "6000", "--fps", "30"), 2), (("--start", "0", "--end", "100",
                       "--tiles", "13"), 2), (("--start", "0", "--end", "100", "--crop", "600,0,100,100"), 2),
                       (("--beat", "S1.B9"), 1), (("--end", "100",), 2)):
        p = bk["run"]("sheet", "bk", *args)
        assert p.returncode == code, (args, p.stdout)
        assert json.loads(p.stdout)["ok"] is False


def test_scene_cut_fixture_beats_start_on_cuts(analyzed):
    data = analyzed["load"]("beats.json")
    first = {sc["id"]: sc["beats"][0] for sc in data["scenes"]}
    assert first["S2"]["f0"] == 90 and first["S2"]["kind"] == "cut"           # hard cut at 3000 ms
    assert first["S4"]["f0"] == 270 and first["S4"]["kind"] == "cut"         # hard cut at 9000 ms
    assert first["S3"]["kind"] == "transition" and 170 <= first["S3"]["f0"] <= 175   # 5750-6250 ms fade
    s4 = data["scenes"][3]["beats"]
    assert any(b["first"] is not None and abs(b["first"] - 280) <= 1 for b in s4)   # title fade from 9300 ms


def test_threshold_ignores_motion_heavy_majority_and_minor_runs():
    s = np.array([0.0] * 40 + [1.2] * 60)                       # mostly moving: the floor comes from the still part
    assert bt.threshold(s) == bt.FLOOR
    act = np.zeros(80)
    act[10] = 1.0                                               # one-frame blip: minor, never a beat
    act[30:40] = 2.0                                            # real motion
    starts, major, minor, _ = bt.segment(act, np.zeros(80), 0.25, set(), 0, 79, 0)
    assert starts == [0, 30] and minor == [10] and 10 not in major


def test_surge_needs_a_jump_and_a_new_picture():
    s = np.array([1.4] * 20 + [3.0] * 8 + [1.4] * 10)
    d_flat, d_change = np.zeros(38), np.zeros(38)
    d_change[22] = 7.0
    assert not bt.surge(s, d_flat, 20, 4.0)                    # activity jumps but the picture is the same layout
    assert bt.surge(s, d_change, 20, 4.0)
    assert not bt.surge(s, d_change, 21, 4.0)                  # only the onset frame counts


def test_pick_range_and_grid():
    assert fs.pick_range(10, 13, 12) == [10, 11, 12, 13]
    assert fs.pick_range(0, 99, 12)[0] == 0 and fs.pick_range(0, 99, 12)[-1] == 99 and len(fs.pick_range(0, 99, 12)) == 12
    assert fs.pick_range(0, 10, 12, step=5) == [0, 5, 10]
    cols, tw, th = fs.grid([12], 360, 640, False)               # 9:16 tiles must fit 1600 x 1600
    assert cols * tw <= 1600 and th <= 1600


def test_beats_cache_key_covers_detector_constants():
    from engine.analyzer.pipeline import PARAMS
    p = PARAMS["beats"]
    assert p["v"] == bt.BEATS_VERSION and (p["dec_w"], p["thumb_w"]) == (bt.DEC_W, bt.THUMB_W)
    assert (p["floor"], p["k"], p["merge"], p["quiet"]) == (bt.FLOOR, bt.K, bt.MERGE, bt.QUIET)
    assert p["spike"] == [bt.SPIKE_X, bt.SPIKE_MIN] and p["e_min"] == [bt.E_MIN, bt.E_X]
    assert p["state"] == [bt.STATE_W, bt.STATE_MIN] and p["surge"] == [bt.BASE, bt.RISE_X]
    assert p["strip"] == [bt.STRIP_TILES, bt.STRIP_W]

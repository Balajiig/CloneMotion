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
    strips = sorted((bk["pdir"] / "analysis/sheets/beats").glob("S*.jpg"))
    assert [p.stem for p in strips] == [f"S1.B{k}" for k in range(1, 7)]
    for p in sorted((bk["pdir"] / "analysis/sheets/beats").glob("*.jpg")):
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
    assert beat["frames"][0] == 106 and len(beat["frames"]) <= 12               # the beat's strip range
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
    assert p["grid"] == [bt.GRID_R, bt.GRID_C]
    assert (p["floor"], p["k"], p["merge"], p["quiet"]) == (bt.FLOOR, bt.K, bt.MERGE, bt.QUIET)
    assert p["spike"] == [bt.SPIKE_X, bt.SPIKE_MIN, bt.SPIKE_ADJ] and p["e_min"] == [bt.E_MIN, bt.E_X]
    assert p["state"] == [bt.STATE_W, bt.STATE_MIN] and p["ambient"] == [bt.AMB_X, bt.AMB_HOLD] and p["surge"] == [bt.BASE, bt.RISE_X]
    assert p["stagger"] == [bt.STAG_W, bt.STAG_N, bt.STAG_HOLD] and p["hyst"] == [bt.HYST, bt.HYST_MIN]
    assert p["cap"] == [bt.CAP_EV, bt.CAP_X, bt.CAP_N, bt.CAP_H, bt.CAP_COVER, bt.CAP_PAD, bt.CAP_ALIGN_MS]
    assert p["cell_floor"] == [bt.CELL_FLOOR, bt.K_CELL, bt.CELL_Q, bt.CELL_QX]
    assert p["cont"] == [bt.CONT_W, bt.CONT_FILL, bt.CONT_FLAT, bt.CONT_GAP, bt.CONT_AREA]
    assert p["strip"] == [bt.STRIP_TILES, bt.STRIP_W, bt.STRIP_REST]
    assert p["join_net"] == [bt.CONT_JOIN_MS, bt.NET_MIN, bt.NET_W]
    assert p["pix"] == [list(bt.LEVELS), bt.PIX_FLOOR, bt.PIX_K, bt.NET]
    assert p["event"] == [bt.EV_AREA, bt.EV_MIN_PX, bt.EV_LEN, bt.EV_QUIET]
    assert p["region"] == [bt.REG_QUIET_MS, bt.REG_E, bt.REG_HYST_MIN, bt.STAG_GAP_MS, bt.TR_GUARD_MS, bt.REG_ALIGN,
                           bt.NOVEL]
    from engine.analyzer import scenes as scn
    q = PARAMS["scenes"]
    assert q["blur_x"] == [scn.BLUR_X, scn.TAIL, scn.COARSE_MIN] and q["incoming"] == [scn.IN_MOVING, scn.IN_COH, scn.IN_SHIFT,
                                                                          scn.IN_AREA, scn.IN_TILT]


@pytest.fixture(scope="module")
def cap(tmp_path_factory):
    """The caption-pill clip (9:16) analysed into project 'cap'."""
    out = tmp_path_factory.mktemp("captions")
    p = subprocess.run([sys.executable, str(ROOT / "tests/fixtures/make_reference.py"), "--captions", "--out", str(out),
                        "--json"], capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, p.stderr
    env = {**os.environ, "CM_PROJECTS": str(out / "p")}
    a = subprocess.run([CM, "analyze", str(out / "captions.mp4"), "--project", "cap", "--json"], env=env,
                       capture_output=True, text=True, timeout=600)
    assert a.returncode == 0, a.stderr[-1500:]
    run = lambda *args: subprocess.run([CM, *args, "--json"], env=env, capture_output=True, text=True, timeout=300)
    pdir = out / "p/cap"
    return {"pdir": pdir, "truth": json.loads((out / "captions.truth.json").read_text()), "run": run,
            "data": json.loads((pdir / "analysis/beats.json").read_text())}


def _start(b):
    return b["f0"] if b["first"] is None else b["first"]


def test_caption_clip_beats_within_one_frame(cap):
    got = cap["data"]["scenes"][0]["beats"]
    want = [t["start_f"] for t in cap["truth"]["beats"]]
    assert len(got) == len(want), [(b["id"], _start(b), b["kind"]) for b in got]
    for b, f in zip(got, want):
        assert abs(_start(b) - f) <= 1, (b["id"], _start(b), f)
    kinds = [b["kind"] for b in got]
    assert kinds[:7] == ["hold", "motion", "continuous", "continuous", "motion", "motion", "motion"], kinds
    assert kinds[7] in ("motion", "change")                   # the diagram's exit: a region starts while a dot floats
    stag = got[4]                                         # 4 tiles, the last one bigger: one beat, not split
    assert stag["f1"] >= stag["last"] >= 170                  # tile 4 lands from f169
    assert not any(abs(_start(b) - cap["truth"]["blip_f"]) <= 1 for b in got)     # one-frame flash: not a beat


def test_caption_band_masked_and_swaps_recorded(cap):
    d, t = cap["data"], cap["truth"]
    assert d["band"] and d["band"]["y"][0] <= t["band"][0] + 0.03 and d["band"]["y"][1] >= t["band"][1] - 0.03
    assert d["caption_cols"] == ["f", "t_ms", "act"]
    swaps = [e[0] for e in d["caption_events"]]
    assert len(swaps) == len(t["swaps"]) and all(abs(a - b) <= 1 for a, b in zip(swaps, t["swaps"]))
    assert all(e[2] > 0 for e in d["caption_events"])
    for b, tb in zip(d["scenes"][0]["beats"][1:], t["beats"][1:]):     # aligned iff a swap is within 200 ms (6 f)
        near = any(abs(_start(b) - w) <= 6 for w in t["swaps"])
        assert bool(b.get("caption_aligned")) == near, (b["id"], _start(b))
    md = (cap["pdir"] / "analysis/beats.md").read_text()
    assert "Caption band:" in md and "scene cut = transition mid" in md
    assert f"Video: `{(cap['pdir'] / 'input/captions.mp4').resolve()}`" in md
    assert f"Project dir: `{cap['pdir'].resolve()}`" in md


def test_caption_clip_deterministic_cached_and_compact(cap):
    first = _digest(cap["pdir"])
    again = json.loads(cap["run"]("beats", "cap").stdout)
    assert again["cached"] and len(again["beats"]) == 8
    forced = cap["run"]("beats", "cap", "--force")
    assert forced.returncode == 0 and not json.loads(forced.stdout)["cached"]
    assert _digest(cap["pdir"]) == first
    an = cap["pdir"] / "analysis"
    assert (an / "beats.json").stat().st_size < 15_000
    curve = json.loads((an / "activity.json").read_text())
    assert len(curve["s"]) == len(curve["cap"]) == cap["data"]["n"] and curve["scale"] == 100


def test_transition_convention_on_scene_fixture(analyzed):
    data = analyzed["load"]("beats.json")
    sc = {s["id"]: s for s in data["scenes"]}
    assert sc["S1"]["transition"] is None
    assert sc["S2"]["transition"]["f"] == [90, 90, 90] and sc["S2"]["transition"]["ms"] == [3000, 3000, 3000]
    t0, mid, t1 = sc["S3"]["transition"]["f"]                 # 5750-6250 ms crossfade, cut at 6000 ms
    assert 170 <= t0 <= 175 and abs(mid - 180) <= 1 and 185 <= t1 <= 189
    b1, b2 = sc["S3"]["beats"][:2]
    assert b1["kind"] == "transition" and b1["f0"] == t0 and b1["f1"] == t1 and b2["f0"] == t1 + 1
    assert abs(_start(b2) - 196) <= 1                                         # bar slides in from 6500 ms


def test_staggered_landings_do_not_split():
    s = np.array([0.0] * 10 + [2, 1.2, 1, 2.2, 2.0, 1.1, 1, 2.4, 2.1, 1.2, 1.0, 1.0, 4.5, 3, 2, 1, 0.5, 0] + [0.0] * 6)
    assert bt.staggered(s, 22, 10, 0.25)                      # third and bigger landing after two rises
    flat = np.array([0.0] * 10 + [1.0] * 12 + [4.5, 3, 2] + [0.0] * 6)
    assert not bt.staggered(flat, 22, 10, 0.25)               # a jump after steady motion can still split
    codec = np.array([0.0] * 10 + [0.2, 0.97, 0.4, 0.55, 0.31, 0.22, 0.67, 0.33, 0.31, 0.97, 0.4, 0.55] + [1.4, 1.9])
    assert not bt.staggered(codec, 22, 10, 0.25)              # frame-size alternation in steady motion: no landings


def test_ambient_rise_splits_but_codec_alternation_does_not():
    amb = np.array([0.0] * 5 + [0.6, 0.8, 0.7, 0.8, 0.6, 0.7, 0.8, 0.8] + [2.4, 2.5, 2.4, 0.7, 0.6, 0.5] + [0.0] * 4)
    assert bt.ambient_rise(amb, 13, 0.25, 4.0)
    codec = np.array([0.0] * 5 + [0.3, 0.2, 0.7, 0.3, 0.3, 1.0, 0.4, 0.55] + [1.0, 0.4, 0.6, 0.3, 0.5, 0.4] + [0.0] * 4)
    assert not bt.ambient_rise(codec, 13, 0.25, 4.0)          # one high frame, then back down
    busy = np.array([0.0] * 5 + [3.0] * 8 + [6.0, 6.5, 6.0, 3, 3, 3] + [0.0] * 4)
    assert not bt.ambient_rise(busy, 13, 0.25, 4.0)           # not ambient: big motion already running


def test_onset_walks_back_eased_fade_and_skips_blip():
    fade = np.array([0.0] * 20 + [0.08, 0.05, 0.13, 0.07, 0.14, 0.11, 0.27, 0.17, 0.33, 0.4, 0.5] + [0.0] * 5)
    assert bt.onset(fade, 0.25, 4.0, 26, 30, 1, (0.0, 0.0)) == 20
    blip = np.array([0.0] * 20 + [0.6, 0.0, 0.0, 2.0, 2.5, 1.5] + [0.0] * 5)
    assert bt.onset(blip, 0.25, 4.0, 20, 25, 1, (0.0, 0.0)) == 23


def test_chains_keep_typing_drop_tails():
    n = 40
    cells = np.zeros((n, bt.GRID_R, bt.GRID_C))
    for k, i in enumerate(range(5, 30, 2)):                   # a cursor typing left to right, one char every 2 frames
        cells[i, 10, min(k // 3, bt.GRID_C - 1)] = 8.0
    keep = np.ones(bt.GRID_R, bool)
    thr = np.full((bt.GRID_R, bt.GRID_C), 1.0)
    assert bt.chains(cells, thr, keep, set(), 0, n - 1) == [(5, 29)]
    tail = np.zeros((n, bt.GRID_R, bt.GRID_C))
    for k, i in enumerate(range(5, 17)):                       # an ease-out tail: decays, not a beat
        tail[i, 20, 3] = 12.0 * 0.6 ** k + 1.01
    assert bt.chains(tail, thr, keep, set(), 0, n - 1) == []
    masked = keep.copy()
    masked[10] = False                                         # the same activity inside a masked caption band
    assert bt.chains(cells, thr, masked, set(), 0, n - 1) == []


# ---- M7.2: region onsets, events, net change, transitions at t1, full strip coverage, dissolves, noise ----------
def _project(tmp_path_factory, name: str, args: list[str], video: str, truth: str | None):
    out = tmp_path_factory.mktemp(name)
    if args:
        p = subprocess.run([sys.executable, str(ROOT / "tests/fixtures/make_reference.py"), *args, "--out", str(out),
                            "--json"], capture_output=True, text=True, timeout=600)
        assert p.returncode == 0, p.stderr
    env = {**os.environ, "CM_PROJECTS": str(out / "p")}
    src = out / video if args else ROOT / video
    a = subprocess.run([CM, "analyze", str(src), "--project", name, "--json"], env=env, capture_output=True,
                       text=True, timeout=900)
    assert a.returncode == 0, a.stderr[-1500:]
    pdir = out / "p" / name
    return {"pdir": pdir, "truth": json.loads((out / truth).read_text()) if truth else None,
            "data": json.loads((pdir / "analysis/beats.json").read_text()),
            "scenes": json.loads((pdir / "analysis/scenes.json").read_text())["scenes"],
            "run": lambda *x: subprocess.run([CM, *x, "--json"], env=env, capture_output=True, text=True, timeout=600)}


@pytest.fixture(scope="module")
def ev(tmp_path_factory):
    return _project(tmp_path_factory, "ev", ["--events"], "events.mp4", "events.truth.json")


@pytest.fixture(scope="module")
def evn(tmp_path_factory):
    return _project(tmp_path_factory, "evn", ["--events", "--noisy"], "events-noisy.mp4", "events-noisy.truth.json")


def _by_scene(data):
    return [[_start(b) for b in sc["beats"]] for sc in data["scenes"]]


def _truth_by_scene(truth):
    out = [[] for _ in range(truth["scenes"])]
    for b in truth["beats"]:
        out[b["scene"] - 1].append(b["start_f"])
    return out


def _check_events_clip(p, tol: dict):
    """Beat starts per scene vs truth (+-1 frame unless tol names the beat; blur-dissolve ends +-3: their first and
    last steps are sub-level), non-beats, transitions, kinds."""
    t, d = p["truth"], p["data"]
    tol = {"transition": 3, **tol}
    got, want = _by_scene(d), _truth_by_scene(t)
    assert [len(g) for g in got] == [len(w) for w in want], got
    names = [[b["what"] for b in t["beats"] if b["scene"] == k + 1] for k in range(t["scenes"])]
    for g, w, nm in zip(got, want, names):
        for a, b, n in zip(g, w, nm):
            assert abs(a - b) <= tol.get(n, 1), (n, a, b)
    starts = [x for g in got for x in g]
    for nb in t["not_beats"]:                                    # wiggle back to start, reverting flash, 2 px dot
        assert not any(abs(x - nb["f"]) <= 2 for x in starts), nb
    kinds = [[b["kind"] for b in sc["beats"]] for sc in d["scenes"]]
    assert kinds == [["hold", "motion", "motion", "motion", "continuous"],
                     ["transition", "continuous", "event", "motion"], ["transition", "motion"]], kinds
    for sc, tt in zip(p["scenes"][1:], t["transitions"]):        # blur-dissolves, incoming kept separately
        assert sc["in"]["type"] == "dissolve" and sc["in"]["incoming"]["type"] == tt["incoming"], sc["in"]
    assert p["scenes"][1]["in"]["incoming"]["dir"] == "up" and abs(p["scenes"][1]["in"]["incoming"]["tilt_deg"]) >= 3
    for sc in d["scenes"][1:]:                                   # transition beat = [t0, t1]; next starts at t1 + 1
        tr, b1, b2 = sc["transition"], sc["beats"][0], sc["beats"][1]
        assert tr["incoming"] and b1["f0"] == tr["f"][0] and b1["f1"] == tr["f"][2] and b2["f0"] == tr["f"][2] + 1
    for sc, tt in zip(d["scenes"][1:], t["transitions"]):
        assert abs(sc["transition"]["f"][0] - tt["f"][0]) <= 3 and abs(sc["transition"]["f"][2] - tt["f"][1]) <= 3


def test_events_clip_beats_events_and_transitions(ev):
    _check_events_clip(ev, {})
    d = ev["data"]
    assert d["thr"] == d["floor"] and d["coverage"] == 1.0 and (ev["pdir"] / "analysis/beats.json").stat().st_size < 15_000
    typing = d["scenes"][0]["beats"][4]                         # 3 words with 300 ms pauses: one beat, new state
    assert typing["last"] >= ev["truth"]["beats"][4]["start_f"] + 35 and "new state" in typing["what"]
    md = (ev["pdir"] / "analysis/beats.md").read_text()
    assert "coverage 100.0 %" in md and "Threshold 0.25 = max(floor 0.25" in md and "dissolve (fly_in)" in md
    assert "dissolve (overlay)" in md and "back to start" not in md


def test_noisy_variant_same_beats_threshold_from_noise(evn):
    _check_events_clip(evn, {"kicker": 2})                      # grain sigma 3 hides the fade's first 8-bit steps
    d = evn["data"]
    assert d["fps"] == 25 and d["cell_noise"] > 1.0 and d["coverage"] == 1.0     # the clip's own noise, removed


def test_strips_cover_every_frame(ev):
    d, sd = ev["data"], ev["pdir"] / "analysis/sheets/beats"
    covered = np.zeros(d["n"], bool)
    beats = [b for sc in d["scenes"] for b in sc["beats"]]
    for r in [b["strip"] for b in beats] + d["gaps"]:
        covered[r[0]:r[1] + 1] = True
    assert covered.all()
    assert sorted(p.stem for p in sd.glob("gap_*.jpg")) == sorted(f"gap_f{a:04d}-f{b:04d}" for a, b in d["gaps"])
    assert len(list(sd.glob("S*.jpg"))) == len(beats)
    for b in beats:
        fr = bt.strip_frames(b, d["n"])
        assert len(fr) <= bt.STRIP_TILES and fr[0] == b["strip"][0] and fr[-1] == b["strip"][1]


def test_example_clip_beats_match_its_tables(tmp_path_factory):
    p = _project(tmp_path_factory, "exm", [], "examples/reference.mp4", None)
    got = _by_scene(p["data"])
    # examples/make_example.py tables: pill 300 ms; cut 2500, square 2800; fade 4800-5200, bar 5400; cut 7500,
    # HELLO 7800, dot 8000 (power2.inOut: first frame moved >= 0.5 px is f244)
    want = [[0, 10], [75, 85], [144, 163], [225, 235, 244]]
    assert [len(g) for g in got] == [len(w) for w in want], got
    assert all(abs(a - b) <= 1 for g, w in zip(got, want) for a, b in zip(g, w)), got
    assert p["data"]["thr"] == p["data"]["floor"] and p["data"]["coverage"] == 1.0


def test_region_onset_new_region_not_trailing_edge():
    n = 30
    cells = np.zeros((n, bt.GRID_R, bt.GRID_C))
    for i in range(2, n):                                       # a bar sliding right on rows 4-5: moving edge
        cells[i, 4:6, min(bt.GRID_C - 1, i // 4)] = 6.0
    cells[15:20, 30:32, 0] = 6.0                                # a new element far below: region onset
    act = cells > 1.0
    assert list(bt.region_onsets(cells, act, np.ones((bt.GRID_R, bt.GRID_C)), 1, n - 1, 30)) == [15]
    trail = cells.copy()
    trail[15:20, 30:32, 0] = 0
    trail[15:20, 4:6, 0] = 6.0                                  # the same rows far behind: the trailing edge
    assert bt.region_onsets(trail, trail > 1.0, np.ones((bt.GRID_R, bt.GRID_C)), 1, n - 1, 30) == {}


def test_events_need_size_sharpness_and_persistence():
    n, R, C = 30, bt.GRID_R, bt.GRID_C
    cd = np.zeros((n, R, C), np.int16)
    cn = np.zeros((n, R, C), np.int16)
    keep = np.ones(R, bool)
    cd[10, 20, 3] = 80                                          # a swap at f10 that holds
    cn[10:16, 20, 3] = 80
    assert bt.events(cd, cn, keep, 1, n - 1, 36) == [(10, 80)]
    flash_cn = np.zeros_like(cn)
    flash_cn[10, 20, 3] = 80                                    # on at f10, off at f11: f15 equals f9
    cd[11, 20, 3] = 80
    assert bt.events(cd, flash_cn, keep, 1, n - 1, 36) == []
    ramp, ramp_cn = np.zeros_like(cd), np.zeros_like(cn)
    ramp[9, 20, 3], ramp[10, 20, 3] = 4, 80                     # a small first step, then the bulk: starts at f9
    ramp_cn[9:16, 20, 3] = 84
    assert bt.events(ramp, ramp_cn, keep, 1, n - 1, 36) == [(9, 84)]
    small = np.zeros_like(cd)
    small[10, 20, 3] = 6                                        # 6 px: below the size floor
    assert bt.events(small, np.where(cn > 0, 6, 0).astype(np.int16), keep, 1, n - 1, 36) == []


def test_chains_join_pauses_and_drop_no_net_change():
    n = 70
    cells = np.zeros((n, bt.GRID_R, bt.GRID_C))
    gray = np.full((n, 96, bt.NET_W), 200, np.uint8)
    for k, i in enumerate(list(range(5, 17, 2)) + list(range(28, 40, 2))):   # two words, a 10-frame pause
        cells[i, 10, min(k // 3, bt.GRID_C - 1)] = 8.0
        gray[i:, 20:22, 16 * (k // 3):16 * (k // 3) + 8] = 60    # each char stays
    keep, thr = np.ones(bt.GRID_R, bool), np.full((bt.GRID_R, bt.GRID_C), 1.0)
    assert bt.chains(cells, thr, keep, set(), 0, n - 1, gray, 30) == [(5, 38)]
    back = np.full_like(gray, 200)                               # same activity, picture ends as it started
    assert bt.chains(cells, thr, keep, set(), 0, n - 1, back, 30) == []


def test_classify_blur_dissolve_and_incoming():
    import cv2
    from engine.analyzer import scenes as scn
    rng = np.random.default_rng(5)
    a = cv2.GaussianBlur(cv2.resize(rng.integers(0, 256, (15, 26, 3), dtype=np.uint8), (160, 90),
                                    interpolation=cv2.INTER_NEAREST), (3, 3), 0)
    b = cv2.GaussianBlur(cv2.resize(rng.integers(0, 256, (15, 26, 3), dtype=np.uint8), (160, 90),
                                    interpolation=cv2.INTER_NEAREST), (3, 3), 0)
    mids = []
    for k in range(1, 8):
        p, sig = k / 8, 4.0 * np.sin(np.pi * k / 8)
        mids.append(np.rint(cv2.GaussianBlur(a, (0, 0), sig) * (1 - p) + cv2.GaussianBlur(b, (0, 0), sig) * p)
                    .astype(np.uint8))
    r = scn.classify(a, mids, b)
    assert r["type"] == "dissolve" and r["blur"] < scn.BLUR_X and r["incoming"]["type"] == "replace"
    plain = [np.rint(a * (1 - k / 8) + b * (k / 8)).astype(np.uint8) for k in range(1, 8)]
    assert scn.classify(a, plain, b)["type"] == "fade"           # a crossfade is not a blur-dissolve
    still = {"moving": 0.0, "coh": 0.0, "radial": 0.0, "vx": 0.0, "vy": 0.0, "rot_deg": 0.0}
    flat = {"dx": 0.0, "dy": 0.0, "resp": 0.5, "consistent": 0.0, "shift": 0.0}
    assert scn.incoming(still, flat, 0.3)["type"] == "overlay" and scn.incoming(still, flat, 0.9)["type"] == "replace"
    tilt = {**still, "moving": 0.3, "coh": 0.2, "vy": -1.0, "rot_deg": -7.0}
    assert scn.incoming(tilt, flat, 0.9) == {"type": "fly_in", "dir": "up", "tilt_deg": -7.0}

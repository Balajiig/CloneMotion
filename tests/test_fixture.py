import json
import subprocess
import sys

import numpy as np
import pytest

from conftest import ROOT

cv2 = pytest.importorskip("cv2")
GEN = str(ROOT / "tests/fixtures/make_reference.py")


def read_frames(path):
    cap, frames = cv2.VideoCapture(str(path)), []
    while True:
        ok, f = cap.read()
        if not ok:
            return frames
        frames.append(f)


def test_probe_matches_spec(reference):
    video, _, _ = reference
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-count_frames", "-show_entries",
                          "stream=width,height,r_frame_rate,nb_read_frames", "-of", "json", str(video)],
                         capture_output=True, text=True, check=True).stdout
    s = json.loads(out)["streams"][0]
    assert (s["width"], s["height"], s["r_frame_rate"], s["nb_read_frames"]) == (1280, 720, "30/1", "360")


def test_cuts_and_fade_at_known_frames(reference):
    video, truth_path, _ = reference
    truth = json.loads(truth_path.read_text())
    fr = read_frames(video)
    d = np.array([np.abs(fr[i + 1].astype(np.int16) - fr[i]).mean() for i in range(len(fr) - 1)])
    cuts = [b["frame"] for b in truth["boundaries"] if b["type"] == "cut"]
    assert cuts == [90, 270]
    top2 = sorted((np.argsort(d)[-2:] + 1).tolist())
    assert top2 == cuts
    f0, f1 = next(b["frames"] for b in truth["boundaries"] if b["type"] == "fade")
    assert (f0, f1) == (173, 187)
    fade = d[f0 - 1:f1]  # transitions into/through the fade
    assert fade.min() > 1 and fade.max() < d[89] / 4  # gradual, not a cut
    assert d[f0 - 3] < 0.5 and d[f1 + 1] < 0.5  # still frames on both sides (nothing moves then)


def test_truth_records_motion_and_text(reference):
    _, truth_path, _ = reference
    t = json.loads(truth_path.read_text())
    assert [s["id"] for s in t["scenes"]] == ["S1", "S2", "S3", "S4"]
    assert [s["transition_in"] for s in t["scenes"]] == ["none", "cut", "fade", "cut"]
    eases = {e["motion"]["ease"] for s in t["scenes"] for e in s["elements"] if "motion" in e}
    assert eases == {"power2.inOut", "power2.out", "linear"}
    caps = [e["cap_h_norm"] for s in t["scenes"] for e in s["elements"] if e["kind"] == "text"]
    assert len(caps) == 4 and min(caps) > 0.1  # large text


def test_dot_follows_power2_inout(reference):
    video, _, _ = reference
    fr = read_frames(video)
    # S1 dot: x from 0.15 to 0.85 over 500-2500 ms; at 1500 ms (frame 45) ease = 0.5 -> x = 0.5
    row = fr[45][int(0.70 * 720)].astype(int)
    orange = np.where((np.abs(row - [17, 163, 252]).sum(axis=1)) < 60)[0]
    assert abs(orange.mean() / 1280 - 0.5) < 0.01
    # at 1000 ms (frame 30) p = 0.25 -> 4p^3 = 0.0625 -> x = 0.15 + 0.7*0.0625 = 0.19375
    row = fr[30][int(0.70 * 720)].astype(int)
    orange = np.where((np.abs(row - [17, 163, 252]).sum(axis=1)) < 60)[0]
    assert abs(orange.mean() / 1280 - 0.19375) < 0.01


def test_cached_and_deterministic(reference, tmp_path):
    video, _, first = reference
    again = json.loads(subprocess.run([sys.executable, GEN, "--out", str(video.parent), "--json"],
                                      capture_output=True, text=True, check=True).stdout)
    assert again["cached"] is True and again["sha1"] == first["sha1"]
    fresh = json.loads(subprocess.run([sys.executable, GEN, "--out", str(tmp_path), "--json", "--force"],
                                      capture_output=True, text=True, check=True).stdout)
    assert fresh["cached"] is False and fresh["sha1"] == first["sha1"]

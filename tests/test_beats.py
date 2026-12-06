"""scripts/beats.py: burst + caption-onset detection on known ground truth, sheet geometry, exit codes."""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts/beats.py"
spec = importlib.util.spec_from_file_location("beats", SCRIPT)
beats = importlib.util.module_from_spec(spec)
spec.loader.exec_module(beats)


def test_runs_merges_small_gaps():
    m = [0, 1, 1, 0, 1, 0, 0, 0, 1]
    assert beats.runs(m, gap=1) == [[1, 4], [8, 8]]
    assert beats.runs(m, gap=0) == [[1, 2], [4, 4], [8, 8]]


def test_caption_onsets_words_and_phrases():
    dc = [0.02] * 40
    dc[5:9] = [0.6, 0.9, 0.5, 0.2]           # word fading in at f5
    dc[10:14] = [0.25, 0.7, 0.4, 0.1]        # next word: first rising frame after the local min at f9
    dc[20] = 20.0                            # phrase swap
    dc[21:24] = [0.5, 0.3, 0.1]
    dc[30:32] = [0.2, 0.25]                  # sub-threshold wobble: ignored
    got = [(f, k) for f, k, _ in beats.caption_onsets(dc)]
    assert got == [(5, "word"), (10, "word"), (20, "phrase")]


def test_measure_finds_fixture_cuts(reference, tmp_path):
    video, truth_path, _ = reference
    p = subprocess.run([sys.executable, str(SCRIPT), "measure", str(video), "--out", str(tmp_path), "--json"],
                       capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, p.stderr
    m = json.loads((tmp_path / "measure.json").read_text())
    assert m["n"] == 360 and len(m["dm"]) == 360
    big = [b for b in m["bursts"] if b[2] >= 7]
    for cut_f in (90, 270):                  # hard cuts at 3000 / 9000 ms
        assert any(a <= cut_f <= b + 1 for a, b, *_ in big), (cut_f, big)
    assert any(a <= 187 and b >= 172 for a, b, *_ in big)   # 5750-6250 ms fade


def test_sheet_geometry_and_usage(reference, tmp_path):
    video = reference[0]
    p = subprocess.run([sys.executable, str(SCRIPT), "sheet", str(video), "--out", str(tmp_path), "--name", "x",
                        "--rows", "a:0,30,60;b:90", "--tile-w", "300"], capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr
    s = json.loads(p.stdout)
    assert s["tiles"] == 4 and s["size"][0] <= 1600 and (tmp_path / "x.jpg").exists()
    bad = subprocess.run([sys.executable, str(SCRIPT), "sheet", str(video)], capture_output=True, text=True)
    assert bad.returncode == 2
    past = subprocess.run([sys.executable, str(SCRIPT), "sheet", str(video), "--out", str(tmp_path), "--name", "y",
                           "--rows", "a:9999"], capture_output=True, text=True, timeout=120)
    assert past.returncode == 1

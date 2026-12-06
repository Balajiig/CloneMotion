"""Unit tests: metadata, sampling schedule, segmentation, sheet layout, colours."""
import numpy as np
import pytest

from engine.analyzer import colors, metadata, sampling, sheets
from engine.common import CliError, fmt_ms

cv2 = pytest.importorskip("cv2")


# metadata -------------------------------------------------------------------------------------------------
def test_probe_fixture(reference):
    m = metadata.probe(reference[0])
    assert (m["w"], m["h"], m["fps"], m["dur_ms"], m["frames"]) == (1280, 720, 30.0, 12000, 360)
    assert m["has_audio"] is False and m["vfr"] is False and m["codec"] == "h264"


@pytest.mark.parametrize("rate,want", [("30/1", 30.0), ("30000/1001", 29.97003), ("0/0", 0.0), (None, 0.0)])
def test_parse_rate(rate, want):
    assert metadata.parse_rate(rate) == pytest.approx(want, abs=1e-4)


def test_probe_rejects_non_video(tmp_path):
    bad = tmp_path / "notes.mp4"
    bad.write_text("not a video")
    with pytest.raises(CliError) as e:
        metadata.probe(bad)
    assert e.value.code == "bad_video" and e.value.exit_code == 1


# sampling -------------------------------------------------------------------------------------------------
def test_schedule_caps_rate_at_8():
    idx, rate = sampling.schedule(30.0, 360)
    assert rate == 8 and len(idx) == 96 and idx[:6] == [0, 4, 8, 11, 15, 19] and idx[-1] < 360
    assert idx[24] == 90 and idx[72] == 270          # 3000 ms and 9000 ms land exactly on samples


@pytest.mark.parametrize("fps,n,rate,count", [(24.0, 48, 8, 16), (6.0, 12, 6, 12), (60.0, 60, 8, 8)])
def test_schedule_other_rates(fps, n, rate, count):
    idx, r = sampling.schedule(fps, n)
    assert r == rate and len(idx) == count and idx == sorted(set(idx))


def test_frame_ms_and_scaled_size():
    assert [sampling.frame_ms(i, 30.0) for i in (0, 4, 90)] == [0, 133, 3000]
    assert sampling.scaled_size(1280, 720, 320) == (320, 180)
    assert sampling.scaled_size(1080, 1920, 320) == (320, 568)
    assert sampling.scaled_size(200, 100, 320) == (200, 100)    # never upscale


def test_decode_samples_matches_schedule(reference):
    idx, _ = sampling.schedule(30.0, 360)
    s = sampling.decode_samples(reference[0], idx, 1280, 720, 320)
    assert s.shape == (96, 180, 320, 3)
    # sample 24 = frame 90 = first S2 frame: orange background #e76f51 (BGR 81,111,231)
    assert np.abs(s[24, 5, 5].astype(int) - [81, 111, 231]).max() < 8
    assert np.abs(s[23, 5, 5].astype(int) - [61, 33, 20]).max() < 8   # still S1 (#14213d)


def test_grab_frame_is_exact(reference):
    cap = cv2.VideoCapture(str(reference[0]))
    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
    for _ in range(90):
        cap.grab()
    ok, f90 = cap.read()
    g = sampling.grab_frame(reference[0], 90, 30.0, 1280, 720, 960)
    assert g.shape == (540, 960, 3)
    assert np.abs(cv2.resize(f90, (960, 540), interpolation=cv2.INTER_AREA).astype(int) - g).mean() < 1


def test_segments_cut_and_gradual():
    t = [k * 125 for k in range(20)]
    d = np.zeros(19)
    d[5] = 80                     # cut between t=625 and 750
    d[11:14] = 20                 # gradual 1375 -> 1750
    segs = sampling.segments(t, d, 2500, 10.0)
    assert [(s["t0_ms"], s["t1_ms"], s["in"]) for s in segs] == \
        [(0, 750, "start"), (750, 1562, "cut"), (1562, 2500, "gradual")]
    assert segs[2]["in_span"] == [1375, 1750]
    for s in segs:                # representative sample sits inside its segment, outside transitions
        assert s["t0_ms"] <= t[s["rep"]] < s["t1_ms"] and not 1375 < t[s["rep"]] < 1750


def test_segments_none():
    segs = sampling.segments([0, 125, 250], np.array([1.0, 2.0]), 375, 10.0)
    assert len(segs) == 1 and segs[0]["t1_ms"] == 375


# sheets ---------------------------------------------------------------------------------------------------
def test_sheet_layout_4x3():
    lay = sheets.layout(30, 320, 180)
    assert [len(p) for p in lay["pages"]] == [12, 12, 6]
    assert lay["sheet_w"] == 4 * 320 + 5 * 8 <= 1600
    assert lay["sheet_h"][0] == 8 + 3 * (180 + 22 + 8) and lay["sheet_h"][2] == 8 + 2 * (180 + 22 + 8)
    xs = sorted({x for _, x, _ in lay["pages"][0]})
    assert len(xs) == 4 and all(b - a == 328 for a, b in zip(xs, xs[1:]))


def test_sheet_layout_shrinks_wide_tiles():
    lay = sheets.layout(12, 960, 540)
    assert lay["sheet_w"] <= 1600 and lay["tile_w"] == (1600 - 40) // 4
    assert lay["tile_h"] == round(540 * lay["tile_w"] / 960)


def test_pick_even_spacing():
    p = sheets.pick(96, 36)
    assert len(p) == 36 and p[0] == 0 and p[-1] == 95 and p == sorted(set(p))
    assert sheets.pick(10, 36) == list(range(10))


def test_sheet_render_burns_labels(tmp_path):
    samples = np.zeros((14, 180, 320, 3), np.uint8)
    paths = sheets.render(samples, list(range(14)), [sheets.label(k * 125, "S1") for k in range(14)], tmp_path)
    assert [p.name for p in paths] == ["sheet-01.jpg", "sheet-02.jpg"]
    img = cv2.imread(str(paths[0]))
    assert img.shape[1] <= 1600
    band = img[8 + 180:8 + 180 + 22, 8:8 + 320]          # label strip under tile 0
    assert band.max() > 200                                # white text present
    assert fmt_ms(61234) == "01:01.234"


# colours --------------------------------------------------------------------------------------------------
def test_sample_colors_two_halves():
    img = np.zeros((36, 64, 3), np.uint8)
    img[:, :32] = (0, 0, 255)      # red (BGR)
    img[:, 32:] = (255, 0, 0)      # blue
    cols = colors.sample_colors(img, k=5)
    assert len(cols) == 2
    assert {colors.lab_to_hex(c) for c, _ in cols} == {"#ff0000", "#0000ff"}
    assert [round(s, 2) for _, s in cols] == [0.5, 0.5]


def test_kmeans_deterministic():
    rng = np.random.default_rng(1)
    x = rng.normal(size=(500, 3)) * 10
    a, b = colors.kmeans(x, 5), colors.kmeans(x, 5)
    assert np.array_equal(a[0], b[0]) and np.array_equal(a[1], b[1])

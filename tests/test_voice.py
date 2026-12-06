"""M5: voice (synthesizer protocol, cache, timings, --script), alignment, audio mix + ducking, muxed MP4 checks.
Uses tests/fake_tts.py (tone per word) through CM_TTS_CMD; the Kokoro test runs only when the model is set up."""
import copy
import json
import os
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np
import pytest

from conftest import ROOT
from engine import compose
from engine.voice import align as al
from engine.voice import tts
from test_render import CM, FIX, deps, make_storyboard  # noqa: F401  (deps is a fixture)

FAKE = f"{sys.executable} {ROOT / 'tests/fake_tts.py'}"
NARR = {"B1": "Pressed this morning.", "B2": "From branch to bottle in a single day, with nothing added at all, ever.",
        "B3": "Just fruit.", "B4": "Order a crate."}


@pytest.fixture()
def vp(tmp_path):
    """Project with brand + storyboard (narration on every scene) and the tone synthesizer."""
    env = {**os.environ, "CM_PROJECTS": str(tmp_path), "CM_TTS_CMD": FAKE}
    env.pop("FAKE_TTS_PHONEMES", None)
    subprocess.run([CM, "init", "vp"], env=env, check=True, capture_output=True)
    subprocess.run([CM, "brand", "init", "vp", "--from", str(FIX)], env=env, check=True, capture_output=True)
    pdir = tmp_path / "vp"
    sbp = pdir / "storyboard/storyboard.json"
    sb = make_storyboard(dur=2000)
    sb["project"] = "vp"
    for s in sb["scenes"]:
        s["narration"] = {"text": NARR[s["id"]]}
    sbp.write_text(json.dumps(sb))

    def cm(*args, ok=True, extra=None):
        p = subprocess.run([CM, *args, "--json"], env={**env, **(extra or {})}, capture_output=True, text=True, timeout=600)
        if ok:
            assert p.returncode == 0, p.stderr[-1500:]
        out = json.loads(p.stdout) if p.stdout.strip() else {}
        out["_code"] = p.returncode
        return out

    return {"env": env, "pdir": pdir, "sbp": sbp, "cm": cm, "sb": lambda: json.loads(sbp.read_text())}


def _wav_ms(p: Path) -> float:
    with wave.open(str(p)) as w:
        return w.getnframes() * 1000 / w.getframerate()


# voice -------------------------------------------------------------------------------------------------------
def test_voice_writes_segments_timings_and_caches(vp):
    out = vp["cm"]("voice", "vp")
    assert out["synthesized"] == ["B1", "B2", "B3", "B4"] and out["engine"] == "fake-tone 1"
    doc = json.loads((vp["pdir"] / "audio/voice.json").read_text())
    for s in doc["segments"]:
        wav = vp["pdir"] / s["wav"]
        assert abs(s["duration_ms"]["v"] - _wav_ms(wav)) < 1 and s["duration_ms"]["src"] == "measured"
        assert len(s["words"]) == len(s["text"].split())
        assert all(w["src"] == "inferred" and w["t0"] <= w["t1"] for w in s["words"])     # proportional estimate
        assert s["words"][-1]["t1"] <= s["duration_ms"]["v"] + 1
    again = vp["cm"]("voice", "vp")
    assert again["synthesized"] == [] and again["cached"] == ["B1", "B2", "B3", "B4"] and not again["storyboard_written"]


def test_phoneme_timings_give_measured_words(vp):
    vp["cm"]("voice", "vp", extra={"FAKE_TTS_PHONEMES": "1"})
    s = json.loads((vp["pdir"] / "audio/voice.json").read_text())["segments"][0]
    assert all(w["src"] == "measured" for w in s["words"])
    assert s["words"][1]["t0"] == pytest.approx(len("Pressed") * 60 + 80, abs=2)          # word 2 after word 1 + gap


def test_script_file_json_and_lines(vp, tmp_path):
    js = tmp_path / "s.json"
    js.write_text(json.dumps({"B1": "Fresh today.", "B3": ""}))
    vp["cm"]("voice", "vp", "--script", str(js))
    sb = vp["sb"]()
    assert sb["scenes"][0]["narration"]["text"] == "Fresh today." and "narration" not in sb["scenes"][2]
    txt = tmp_path / "s.txt"
    txt.write_text("B2: Picked at dawn.\nB2 - Bottled by noon.\nnot a line\n")
    vp["cm"]("voice", "vp", "--script", str(txt), "--voice", "am_test")
    sb = vp["sb"]()
    assert sb["scenes"][1]["narration"] == {"text": "Picked at dawn. Bottled by noon.", "voice": "am_test"}
    bad = tmp_path / "bad.txt"
    bad.write_text("B9: nope\n")
    assert vp["cm"]("voice", "vp", "--script", str(bad), ok=False)["_code"] == 2
    assert vp["cm"]("voice", "vp", "--voice", "zz_none", ok=False)["_code"] == 2


def test_missing_model_exits_3_with_setup_steps_and_render_stays_silent(vp, tmp_path, deps):  # noqa: F811
    env = {k: v for k, v in vp["env"].items() if k != "CM_TTS_CMD"}
    env["KOKORO_MODEL_DIR"] = str(tmp_path / "empty")
    p = subprocess.run([CM, "voice", "vp", "--json"], env=env, capture_output=True, text=True)
    err = json.loads(p.stdout)["error"]
    assert p.returncode == 3 and err["code"] == "missing_dep"
    assert "curl -L -o" in err["fix"] and "kokoro-v1.0.onnx" in err["fix"] and "KOKORO_MODEL_DIR" in err["fix"]
    p = subprocess.run([CM, "voice", "vp", "--json"], env={**vp["env"], "FAKE_TTS_FAIL": "1"}, capture_output=True, text=True)
    assert p.returncode == 3 and "pip install kokoro-onnx" in json.loads(p.stdout)["error"]["fix"]
    out = subprocess.run([CM, "render", "vp", "--preview", "--json"], env=env, capture_output=True, text=True)
    assert out.returncode == 0 and json.loads(out.stdout)["audio"] is None


# alignment ---------------------------------------------------------------------------------------------------
def test_align_extends_only_scenes_that_need_it_and_is_stable():
    sb = make_storyboard(dur=2000, trans=("cut", "cut", "fade", "cut"), tdur=400)
    out, ch, warn = al.align(copy.deepcopy(sb), {"B1": 1000, "B2": 2500}, {})
    d = {s["id"]: s["duration_ms"] for s in out["scenes"]}
    assert d["B1"] == 2000 and d["B3"] == 2000 and d["B4"] == 2000
    assert d["B2"] == 2500 + al.PAD_MS + 400 == 3200                  # + B3's in-page fade overlap
    assert ch == [["B2", 2000, 3200]] and not warn and out["scenes"][1]["visual_ms"] == 2000
    aligned = {s["id"]: s["duration_ms"] for s in out["scenes"]}
    again, ch2, _ = al.align(copy.deepcopy(out), {"B1": 1000, "B2": 2500}, aligned)
    assert ch2 == [] and again == out                                  # re-running changes nothing
    shorter, ch3, _ = al.align(copy.deepcopy(out), {"B1": 1000, "B2": 1000}, aligned)
    assert ch3 == [["B2", 3200, 2000]]                                 # back to the visual length
    edited = copy.deepcopy(out)
    edited["scenes"][1]["duration_ms"] = 4000                          # hand edit after alignment = new visual
    e2, _, _ = al.align(edited, {"B2": 1000}, aligned)
    assert e2["scenes"][1]["duration_ms"] == 4000 and e2["scenes"][1]["visual_ms"] == 4000


def test_align_keeps_target_by_taking_time_from_spare_scenes():
    sb = make_storyboard(dur=3000, trans=("cut", "cut", "cut", "cut"))
    sb["target_ms"] = 12000
    out, ch, warn = al.align(copy.deepcopy(sb), {"B2": 4000}, {})
    d = [s["duration_ms"] for s in out["scenes"]]
    assert d[1] == 4300 and compose.plan(out, 30)["duration_ms"] == 12000 and not warn
    assert all(x >= 1500 for x in d)                                   # never below half the visual length
    tight, _, warn = al.align(copy.deepcopy(sb), {k: 4000 for k in ("B1", "B2", "B3", "B4")}, {})
    assert compose.plan(tight, 30)["duration_ms"] == 4 * 4300 and "more than target_ms" in warn[0]


def test_voice_retimes_and_rerenders_only_affected_clips(vp, deps):  # noqa: F811
    first = vp["cm"]("render", "vp", "--preview", "--silent")
    assert sorted(first["rendered"]) == ["B1", "B2", "B3", "B4"]
    v = vp["cm"]("voice", "vp")
    assert [r[0] for r in v["retimed"]] == ["B2"]                       # only B2's narration is longer than 2 s
    again = vp["cm"]("render", "vp", "--preview", "--silent")
    assert again["rendered"] == ["B2", "B3"]                            # B3 fades in over B2 (under layer moved)


# mix ---------------------------------------------------------------------------------------------------------
def _pcm(path: Path) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a:0", "-ac", "1", "-ar", "16000",
                          "-f", "f32le", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.float32)


def test_render_mixes_narration_music_ducking_and_validates(vp, tmp_path, deps):  # noqa: F811
    vp["cm"]("voice", "vp")
    out = vp["cm"]("render", "vp", "--preview")
    assert out["audio"]["segments"][0] == ["B1", 0.0] and out["audio"]["music"] is None
    v = vp["cm"]("validate-video", out["path"])
    assert v["ok"], v["errors"]
    assert v["got"]["audio"] and v["got"]["audio_codec"] == "aac" and abs(v["got"]["lufs"] + 16) <= 1.0
    assert abs(v["got"]["audio_ms"] - v["got"]["duration_ms"]) <= 1000 / 15
    narr = _pcm(Path(out["path"]))
    bed = tmp_path / "bed.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=f=523:d=3", "-ac", "2", str(bed)], check=True)
    m = vp["cm"]("render", "vp", "--preview", "--music", str(bed))
    assert m["audio"]["music"] == "music.wav" and m["rendered"] == [] and m["published"]
    v = vp["cm"]("validate-video", m["path"])
    assert v["ok"], v["errors"]
    mix = _pcm(Path(m["path"]))
    n = min(len(mix), len(narr))
    env, win = np.abs(narr[:n]), 1600                                   # 100 ms windows at 16 kHz (10 Hz bins)
    speech = [i for i in range(0, n - win, win) if env[i:i + win].mean() > 0.05]
    quiet = [i for i in range(8000, n - 24000 - win, win) if env[i:i + win].mean() < 0.002]
    bed_level = lambda idx: float(np.mean([np.abs(np.fft.rfft(mix[i:i + win]))[50:56].max() for i in idx]))
    assert speech and quiet and bed_level(speech) < 0.5 * bed_level(quiet)   # 523 Hz bed ducked under the 200 Hz voice
    silent = vp["cm"]("render", "vp", "--preview", "--silent")
    assert silent["audio"] is None and not vp["cm"]("validate-video", silent["path"])["got"]["audio"]


def test_stale_narration_blocks_audio_render(vp, deps):  # noqa: F811
    vp["cm"]("voice", "vp")
    sb = vp["sb"]()
    sb["scenes"][0]["narration"]["text"] = "Changed after voice."
    vp["sbp"].write_text(json.dumps(sb))
    r = vp["cm"]("render", "vp", "--preview", ok=False)
    assert r["_code"] == 1 and r["error"]["code"] == "voice_stale" and "clonemotion voice vp" in r["error"]["fix"]


def test_validate_video_audio_checks(tmp_path):
    out = tmp_path / "a.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=30:d=2", "-f", "lavfi",
                    "-i", "sine=f=440:d=1", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                    "-movflags", "+faststart", str(out)], check=True)
    out.with_suffix(".json").write_text(json.dumps({"w": 320, "h": 240, "fps": 30, "frames": 60, "duration_ms": 2000,
                                                    "audio": True, "audio_codec": "aac",
                                                    "loudness_lufs": {"target": -16.0}}))
    p = subprocess.run([CM, "validate-video", str(out), "--json"], capture_output=True, text=True)
    errs = " | ".join(json.loads(p.stdout)["errors"])
    assert p.returncode == 1 and "more than 2 frames apart" in errs and "integrated loudness" in errs


def test_kokoro_when_available(tmp_path):
    probe = tts.probe() if not os.environ.get("CM_TTS_CMD") else {"ok": False}
    if not probe["ok"]:
        pytest.skip(f"Kokoro not set up ({probe.get('why', 'CM_TTS_CMD set')}): {tts.setup_steps()}")
    env = {**os.environ, "CM_PROJECTS": str(tmp_path)}
    subprocess.run([CM, "init", "kp"], env=env, check=True, capture_output=True)
    pdir = tmp_path / "kp"
    sb = make_storyboard(dur=2000)
    sb["project"] = "kp"
    sb["scenes"][0]["narration"] = {"text": "Pressed this morning."}
    (pdir / "storyboard").mkdir(exist_ok=True)
    (pdir / "storyboard/storyboard.json").write_text(json.dumps(sb))
    p = subprocess.run([CM, "voice", "kp", "--json"], env=env, capture_output=True, text=True, timeout=600)
    assert p.returncode == 0, p.stderr[-800:]
    out = json.loads(p.stdout)
    assert out["engine"].startswith("kokoro-onnx") and 500 < out["segments"][0][1] < 4000

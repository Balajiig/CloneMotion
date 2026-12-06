"""Kokoro TTS worker. Runs under CM_VOICE_PYTHON (any interpreter with kokoro-onnx), so it imports nothing from
engine/. Protocol (also used by CM_TTS_CMD replacements):

stdin  {"model_dir": str, "lang": "en-us", "probe": bool,
        "segments": [{"id": "B1", "text": str, "voice": str, "speed": float, "out": "/abs/B1.wav"}]}
stdout {"ok": true, "engine": "kokoro-onnx <ver>", "voices": [...], "has_timings": bool,
        "segments": [{"id": "B1", "samples": int, "sr": int, "phonemes": [[ph, start_s, end_s], ...]}]}
Exit 3 when kokoro-onnx or the model files are missing (stdout {"ok": false, "error": ...}).
WAV = 16-bit mono PCM at the model rate. Phoneme timings are only present if the model exports durations.
"""
import json
import sys
import wave
from pathlib import Path

FILES = ("kokoro-v1.0.onnx", "voices-v1.0.bin")


def fail(msg: str, code: int = 3) -> None:
    print(json.dumps({"ok": False, "error": msg}))
    sys.exit(code)


def write_wav(path: str, audio, sr: int) -> int:
    import numpy as np
    pcm = (np.clip(np.asarray(audio, dtype=np.float32), -1.0, 1.0) * 32767.0).round().astype("<i2")
    tmp = Path(path + ".tmp")
    with wave.open(str(tmp), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    tmp.replace(path)
    return int(pcm.shape[0])


def main() -> None:
    req = json.loads(sys.stdin.read())
    try:
        from importlib.metadata import version
        from kokoro_onnx import Kokoro
    except ImportError as e:
        fail(f"kokoro-onnx not importable in {sys.executable}: {e}")
    d = Path(req["model_dir"]).expanduser()
    missing = [f for f in FILES if not (d / f).is_file()]
    if missing:
        fail(f"model files missing in {d}: {', '.join(missing)}")
    k = Kokoro(str(d / FILES[0]), str(d / FILES[1]))
    voices = sorted(k.get_voices())
    has_t = bool(getattr(k, "has_timings", False))
    out = {"ok": True, "engine": f"kokoro-onnx {version('kokoro-onnx')}", "voices": voices, "has_timings": has_t,
           "segments": []}
    for s in [] if req.get("probe") else req["segments"]:
        if s["voice"] not in voices:
            fail(f"unknown voice {s['voice']!r}; available: {', '.join(voices[:12])} ...", 2)
        if hasattr(k, "create_timed"):
            audio, sr, spoken = k.create_timed(s["text"], s["voice"], float(s.get("speed", 1.0)), req.get("lang", "en-us"))
            ph = [[t.phoneme, round(float(t.start), 4), round(float(t.end), 4)] for t in spoken]
        else:
            audio, sr = k.create(s["text"], s["voice"], float(s.get("speed", 1.0)), req.get("lang", "en-us"))
            ph = []
        out["segments"].append({"id": s["id"], "samples": write_wav(s["out"], audio, sr), "sr": sr, "phonemes": ph})
    print(json.dumps(out))


if __name__ == "__main__":
    main()

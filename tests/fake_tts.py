"""Test synthesizer speaking the kokoro_worker JSON protocol (CM_TTS_CMD="python3 tests/fake_tts.py").
Each word = a 200 Hz tone of 60 ms per character, 80 ms gap between words, 24 kHz mono. Deterministic.
FAKE_TTS_PHONEMES=1 also reports per-letter "phoneme" timings with " " between words (the measured path)."""
import json
import math
import os
import sys
import wave

SR = 24000


def main() -> None:
    req = json.loads(sys.stdin.read())
    if os.environ.get("FAKE_TTS_FAIL"):
        print(json.dumps({"ok": False, "error": "kokoro-onnx not importable in fake"}))
        sys.exit(3)
    out = {"ok": True, "engine": "fake-tone 1", "voices": ["af_heart", "am_test"], "has_timings": False, "segments": []}
    for s in [] if req.get("probe") else req["segments"]:
        if s["voice"] not in out["voices"]:
            print(json.dumps({"ok": False, "error": f"unknown voice {s['voice']!r}"}))
            sys.exit(2)
        samples, ph, t = [], [], 0.0
        for k, w in enumerate(s["text"].split()):
            n = int(0.06 * len(w) / float(s.get("speed", 1.0)) * SR)
            samples += [int(8000 * math.sin(2 * math.pi * 200 * i / SR)) for i in range(n)]
            step = n / SR / len(w)
            ph += [[c, round(t + i * step, 4), round(t + (i + 1) * step, 4)] for i, c in enumerate(w)]
            t += n / SR
            gap = int(0.08 * SR)
            samples += [0] * gap
            ph.append([" ", round(t, 4), round(t + gap / SR, 4)])
            t += gap / SR
        with wave.open(s["out"], "wb") as f:
            f.setnchannels(1)
            f.setsampwidth(2)
            f.setframerate(SR)
            f.writeframes(b"".join(int(x).to_bytes(2, "little", signed=True) for x in samples))
        out["segments"].append({"id": s["id"], "samples": len(samples), "sr": SR,
                                "phonemes": ph if os.environ.get("FAKE_TTS_PHONEMES") else []})
    print(json.dumps(out))


if __name__ == "__main__":
    main()

"""clonemotion voice: storyboard narration -> per-scene WAV (Kokoro, offline) + timings -> aligned storyboard.

Optional: nothing else needs it, and renders stay silent without it. The synthesizer runs as a subprocess with a
JSON protocol (engine/voice/kokoro_worker.py) so Kokoro can live in its own interpreter (CM_VOICE_PYTHON).
CM_TTS_CMD replaces the whole command (same protocol), e.g. for another engine or the test tone generator.

Cache: audio/voice/<B>.<key12>.wav, key = sha1(text, voice, speed, lang, engine/model key, VOICE_VERSION).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import wave
from pathlib import Path

from engine import project as proj
from engine.common import EXIT_MISSING_DEP, EXIT_USAGE, ROOT, CliError, log, read_json, video_key, write_atomic, write_json
from engine.voice import align as al

VOICE_VERSION = "1"
DEFAULT_VOICE = "af_heart"
LANG = "en-us"
WORKER = ROOT / "engine" / "voice" / "kokoro_worker.py"
MODEL_FILES = ("kokoro-v1.0.onnx", "voices-v1.0.bin")
RELEASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"


def model_dir() -> Path:
    d = os.environ.get("KOKORO_MODEL_DIR") or os.environ.get("CM_KOKORO_DIR") or "~/.cache/clonemotion/kokoro"
    return Path(d).expanduser()


def voice_python() -> str:
    return os.environ.get("CM_VOICE_PYTHON") or sys.executable


def missing_models() -> list[str]:
    return [f for f in MODEL_FILES if not (model_dir() / f).is_file()]


def setup_steps(package: bool = True, models: bool = True) -> str:
    """Exact commands for what is missing (network needed once; voice stays optional)."""
    d, steps = model_dir(), []
    if package:
        steps.append(f"{voice_python()} -m pip install kokoro-onnx soundfile")
    if models:
        steps += [f"mkdir -p {d}"] + [f"curl -L -o {d}/{f} {RELEASE}/{f}" for f in MODEL_FILES]
    steps.append(f"export KOKORO_MODEL_DIR={d}")
    return " && ".join(steps) + " (or set CM_VOICE_PYTHON to an interpreter that already has kokoro-onnx)"


def require_model() -> None:
    if not os.environ.get("CM_TTS_CMD") and missing_models():
        raise CliError(f"Kokoro model files missing in {model_dir()}: {', '.join(missing_models())}", "missing_dep",
                       EXIT_MISSING_DEP, fix=setup_steps(package=False))


def command() -> list[str]:
    env = os.environ.get("CM_TTS_CMD")
    return shlex.split(env) if env else [voice_python(), "-I", str(WORKER)]


def engine_key() -> str:
    """Identifies the synthesizer: the model files' content keys (Kokoro) or the replacement command."""
    if os.environ.get("CM_TTS_CMD"):
        return "cmd:" + hashlib.sha1(os.environ["CM_TTS_CMD"].encode()).hexdigest()[:12]
    d = model_dir()
    return "kokoro:" + ",".join(video_key(d / f)[:12] for f in MODEL_FILES)


def probe() -> dict:
    """Doctor row data: is a synthesizer usable? Never raises."""
    if not os.environ.get("CM_TTS_CMD") and missing_models():
        return {"ok": False, "why": f"model files missing in {model_dir()}", "fix": setup_steps(package=False)}
    try:
        p = subprocess.run(command(), input=json.dumps({"probe": True, "model_dir": str(model_dir())}),
                           capture_output=True, text=True, timeout=180)
        res = json.loads(p.stdout.strip().splitlines()[-1]) if p.stdout.strip() else {"ok": False, "error": p.stderr[-200:]}
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as e:
        res = {"ok": False, "error": str(e)}
    if not res.get("ok"):
        return {"ok": False, "why": res.get("error", "synthesizer failed"), "fix": setup_steps(models=False)}
    return {"ok": True, "engine": res.get("engine", "custom"), "voices": len(res.get("voices", [])),
            "timings": res.get("has_timings", False)}


def synthesize(segments: list[dict]) -> dict:
    req = {"model_dir": str(model_dir()), "lang": LANG, "segments": segments}
    require_model()
    log(f"[voice] synthesizing {len(segments)} segment(s) with {Path(command()[-1]).name}")
    try:
        p = subprocess.run(command(), input=json.dumps(req), capture_output=True, text=True, timeout=1800)
    except OSError as e:
        raise CliError(f"cannot run the synthesizer {command()[0]}: {e}", "missing_dep", EXIT_MISSING_DEP,
                       fix=setup_steps(models=False)) from e
    try:
        res = json.loads(p.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError):
        res = {"ok": False, "error": (p.stderr.strip() or "no output")[-300:]}
    if p.returncode == EXIT_MISSING_DEP or (not res.get("ok") and "not importable" in str(res.get("error"))):
        raise CliError(f"voice unavailable: {res.get('error')}", "missing_dep", EXIT_MISSING_DEP,
                       fix=setup_steps(models=bool(missing_models())))
    if p.returncode == EXIT_USAGE:
        raise CliError(res.get("error", "bad voice request"), "usage", EXIT_USAGE)
    if p.returncode != 0 or not res.get("ok"):
        raise CliError(f"synthesis failed: {res.get('error')}", "tts_failed")
    return res


# timings -----------------------------------------------------------------------------------------------------
def _speech_bounds(wav: Path, thr: float = 0.02) -> tuple[float, float, float]:
    """(first, last) sample above thr of peak, in ms, and the total length in ms (measured)."""
    import numpy as np
    with wave.open(str(wav)) as w:
        sr, n = w.getframerate(), w.getnframes()
        x = np.frombuffer(w.readframes(n), dtype="<i2").astype(np.float32)
    if not n:
        return 0.0, 0.0, 0.0
    a = np.abs(x)
    on = np.flatnonzero(a > thr * max(1.0, float(a.max())))
    if not on.size:
        return 0.0, n * 1000 / sr, n * 1000 / sr
    return on[0] * 1000 / sr, (on[-1] + 1) * 1000 / sr, n * 1000 / sr


def word_timings(text: str, wav: Path, phonemes: list) -> list[dict]:
    """Word start/end in ms. From phoneme timings when the model reports them and the word count lines up
    (measured); otherwise spread over the voiced span in proportion to letters, with extra weight after
    punctuation (inferred)."""
    words = text.split()
    if phonemes:
        groups, cur = [], []
        for ph, t0, t1 in phonemes:
            if ph.strip() == "":
                if cur:
                    groups.append(cur)
                cur = []
            elif re.search(r"\w", ph):
                cur.append((t0, t1))
        if cur:
            groups.append(cur)
        if len(groups) == len(words):
            return [{"w": w, "t0": round(g[0][0] * 1000), "t1": round(g[-1][1] * 1000), "src": "measured", "conf": 0.8}
                    for w, g in zip(words, groups)]
    a, b, _ = _speech_bounds(wav)
    weights = [len(re.sub(r"\W", "", w)) + 1 + (3 if re.search(r"[.!?]$", w) else 2 if re.search(r"[,;:]$", w) else 0)
               for w in words]
    total, t, out = sum(weights) or 1, a, []
    for w, wt in zip(words, weights):
        d = (b - a) * wt / total
        out.append({"w": w, "t0": round(t), "t1": round(t + d), "src": "inferred", "conf": 0.4})
        t += d
    return out


# script ------------------------------------------------------------------------------------------------------
def parse_script(path: str, ids: set[str]) -> dict[str, str]:
    p = Path(path).expanduser()
    if not p.is_file():
        raise CliError(f"--script: no such file {path}", "usage", EXIT_USAGE)
    raw = p.read_text()
    try:
        data = json.loads(raw)
        texts = {k: str(v).strip() for k, v in data.items()} if isinstance(data, dict) else None
    except json.JSONDecodeError:
        texts = {}
        for line in raw.splitlines():
            m = re.match(r"^\s*(B\d+)\s*[:|-]\s*(.+?)\s*$", line)
            if m:
                texts[m.group(1)] = (texts.get(m.group(1), "") + " " + m.group(2)).strip()
    if not texts:
        raise CliError("--script: expected JSON {\"B1\": \"...\"} or lines like 'B1: text'", "usage", EXIT_USAGE)
    bad = sorted(set(texts) - ids)
    if bad:
        raise CliError(f"--script: unknown scene id(s) {', '.join(bad)} (storyboard has {', '.join(sorted(ids))})",
                       "usage", EXIT_USAGE)
    long = [k for k, v in texts.items() if len(v) > 400]
    if long:
        raise CliError(f"--script: narration over 400 chars for {', '.join(long)}", "usage", EXIT_USAGE)
    return texts


def _wav_ms(path: Path) -> tuple[int, int, float]:
    with wave.open(str(path)) as w:
        return w.getnframes(), w.getframerate(), w.getnframes() * 1000 / w.getframerate()


def run(name: str, voice: str | None = None, script: str | None = None, force: bool = False) -> dict:
    pdir, _ = proj.load(name)
    sbp = pdir / "storyboard" / "storyboard.json"
    if not sbp.exists():
        raise CliError(f"no storyboard in {name}", "not_found", fix=f"clonemotion storyboard {name}")
    sb = read_json(sbp)
    before = json.dumps(sb, indent=1, ensure_ascii=False) + "\n"
    ids = {s["id"] for s in sb["scenes"]}
    if script:
        for k, text in parse_script(script, ids).items():
            sc = next(s for s in sb["scenes"] if s["id"] == k)
            if text:
                sc["narration"] = {**(sc.get("narration") or {}), "text": text}
            else:
                sc.pop("narration", None)
    if voice:
        for s in sb["scenes"]:
            if s.get("narration"):
                s["narration"]["voice"] = voice
    segs = [s for s in sb["scenes"] if (s.get("narration") or {}).get("text")]
    if not segs:
        raise CliError("no narration in the storyboard", "no_narration",
                       fix="add scenes[].narration.text to storyboard.json or pass --script <file>")
    vdir = pdir / "audio" / "voice"
    vdir.mkdir(parents=True, exist_ok=True)
    vjson = pdir / "audio" / "voice.json"
    old = read_json(vjson) if vjson.exists() else {}
    require_model()
    ekey = engine_key()
    plan, todo = [], []
    for s in segs:
        n = s["narration"]
        v, speed = n.get("voice") or DEFAULT_VOICE, float(n.get("speed", 1.0))
        key = hashlib.sha1(json.dumps([n["text"], v, speed, LANG, ekey, VOICE_VERSION]).encode()).hexdigest()
        wav = vdir / f"{s['id']}.{key[:12]}.wav"
        plan.append({"id": s["id"], "text": n["text"], "voice": v, "speed": speed, "key": key, "wav": wav})
        if force or not wav.exists():
            todo.append({"id": s["id"], "text": n["text"], "voice": v, "speed": speed, "out": str(wav)})
    res = synthesize(todo) if todo else {"segments": [], "engine": old.get("engine")}
    fresh = {r["id"]: r for r in res["segments"]}
    prev = {s["id"]: s for s in old.get("segments", [])}
    out_segs, narr_ms = [], {}
    for p in plan:
        samples, sr, ms = _wav_ms(p["wav"])
        if p["id"] in fresh:
            words = word_timings(p["text"], p["wav"], fresh[p["id"]].get("phonemes") or [])
        elif prev.get(p["id"], {}).get("key") == p["key"]:
            words = prev[p["id"]]["words"]
        else:
            words = word_timings(p["text"], p["wav"], [])
        a, b, _ = _speech_bounds(p["wav"])
        narr_ms[p["id"]] = ms
        out_segs.append({"scene": p["id"], "id": p["id"], "key": p["key"], "text": p["text"], "voice": p["voice"],
                         "speed": p["speed"], "wav": str(p["wav"].relative_to(pdir)), "sr": sr, "samples": samples,
                         "duration_ms": {"v": round(ms, 1), "src": "measured", "conf": 1.0},
                         "speech_ms": {"v": [round(a), round(b)], "src": "measured", "conf": 0.9},
                         "words": words})
    current = {p["wav"].name for p in plan}
    for f in vdir.glob("B*.wav"):
        if f.name not in current:
            f.unlink()
    sb, changes, warnings = al.align(sb, narr_ms, old.get("aligned", {}))
    after = json.dumps(sb, indent=1, ensure_ascii=False) + "\n"
    if after != before:
        write_atomic(sbp, after)
    doc = {"v": f"voice/{VOICE_VERSION}", "engine": res.get("engine") or old.get("engine"), "engine_key": ekey,
           "lang": LANG, "pad_ms": al.PAD_MS, "segments": out_segs,
           "aligned": {s["id"]: s["duration_ms"] for s in sb["scenes"]}}
    write_json(vjson, doc)
    from engine import compose
    pl = compose.plan(sb, 30)
    return {"ok": True, "cmd": "voice", "project": name, "engine": doc["engine"], "voice.json": "audio/voice.json",
            "synthesized": [t["id"] for t in todo], "cached": [p["id"] for p in plan if p["id"] not in fresh],
            "segments": [[s["id"], s["duration_ms"]["v"], s["words"][0]["src"] if s["words"] else None] for s in out_segs],
            "retimed": changes, "storyboard_written": after != before, "duration_ms": pl["duration_ms"],
            "target_ms": sb.get("target_ms"), "warnings": warnings}

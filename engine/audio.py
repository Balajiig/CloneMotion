"""Audio for render: narration segments placed sample-exactly at their scene starts, two-pass EBU R128 loudnorm,
optional music bed (looped/trimmed, low level, sidechain-ducked under the voice, faded), AAC, muxed with -c:v copy.

No narration and no music -> no audio stream at all (silent video). The mix is cached per render dir by
sha1(segment keys + offsets + length + music content key + settings + AUDIO_VERSION).
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import wave
from pathlib import Path

from engine.common import CliError, log, read_json, video_key, write_atomic

AUDIO_VERSION = "2"
SR = 48000
TARGET = {"I": -16.0, "TP": -1.5, "LRA": 11.0}       # narration loudness (and the mix's reference)
BED_I = -30.0                                        # music under voice; music alone uses TARGET
DUCK = "threshold=0.02:ratio=8:attack=20:release=400"
AAC = ["-c:a", "aac", "-b:a", "192k", "-ar", str(SR), "-ac", "2"]
MUSIC_EXT = (".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac", ".opus")


def set_music(pdir: Path, src: str) -> None:
    """`render --music FILE` copies FILE to audio/music<ext> (kept for later renders); `--music none` removes it."""
    adir = pdir / "audio"
    adir.mkdir(parents=True, exist_ok=True)
    olds = [f for f in adir.glob("music.*")]
    if src.lower() == "none":
        for f in olds:
            f.unlink()
        return
    p = Path(src).expanduser()
    if not p.is_file():
        raise CliError(f"--music: no such file {src}", "usage", 2)
    if p.suffix.lower() not in MUSIC_EXT:
        raise CliError(f"--music: expected one of {', '.join(MUSIC_EXT)}", "usage", 2)
    dest = adir / f"music{p.suffix.lower()}"
    if dest.exists() and video_key(dest) == video_key(p):
        return
    for f in olds:
        f.unlink()
    shutil.copyfile(p, dest)


def music_file(pdir: Path) -> Path | None:
    return next(iter(sorted((pdir / "audio").glob("music.*"))), None) if (pdir / "audio").is_dir() else None


def segments(pdir: Path, sb: dict, pl: dict) -> tuple[list[dict], list[str]]:
    """Narration segments that belong in this render, with sample offsets. Raises if voice.json is stale."""
    vjson = pdir / "audio" / "voice.json"
    want = {s["id"]: s["narration"] for s in sb["scenes"] if (s.get("narration") or {}).get("text")}
    if not vjson.exists():
        return [], []
    have = {s["scene"]: s for s in read_json(vjson).get("segments", [])}
    if not set(want) & set(have):
        return [], []
    stale = [k for k, n in want.items() if k not in have or have[k]["text"] != n["text"]
             or (n.get("voice") and n["voice"] != have[k]["voice"]) or float(n.get("speed", 1.0)) != have[k]["speed"]]
    if stale:
        raise CliError(f"narration changed since the last `voice` run: {', '.join(stale)}", "voice_stale",
                       fix=f"clonemotion voice {sb['project']} (or render --silent)")
    fps, starts = pl["fps"], {c["id"]: c["start_f"] for c in pl["clips"]}
    nxt = {c["id"]: (pl["clips"][k + 1]["start_f"] if k + 1 < len(pl["clips"]) else pl["frames"])
           for k, c in enumerate(pl["clips"])}
    out, warnings = [], []
    for k in sorted(want, key=lambda i: int(i[1:])):
        s = have[k]
        wav = pdir / s["wav"]
        if not wav.exists():
            raise CliError(f"{s['wav']} missing", "voice_stale", fix=f"clonemotion voice {sb['project']}")
        t0 = starts[k] * 1000 / fps
        end = t0 + s["duration_ms"]["v"]
        room = nxt[k] * 1000 / fps - end
        if room < 0:
            warnings.append(f"{k} narration runs {-room:.0f} ms into the next scene (re-run `voice` to realign)")
        out.append({"scene": k, "key": s["key"], "wav": wav, "t0_ms": round(t0, 3)})
    return out, warnings


def _track(segs: list[dict], total_ms: float, path: Path) -> None:
    """Mono 16-bit track at the segments' rate, each segment copied in at round(t0 * sr)."""
    import numpy as np
    rates = set()
    data = []
    for s in segs:
        with wave.open(str(s["wav"])) as w:
            rates.add(w.getframerate())
            data.append(np.frombuffer(w.readframes(w.getnframes()), dtype="<i2"))
    if len(rates) != 1:
        raise CliError(f"narration WAVs have mixed sample rates {sorted(rates)}", "audio_failed")
    sr = rates.pop()
    n = int(round(total_ms * sr / 1000))
    track = np.zeros(n, dtype=np.int32)
    for s, x in zip(segs, data):
        a = int(round(s["t0_ms"] * sr / 1000))
        b = min(n, a + len(x))
        if b > a:
            track[a:b] += x[:b - a]
    pcm = np.clip(track, -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def _run(cmd: list[str], what: str) -> str:
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise CliError(f"{what} failed: {p.stderr.strip()[-300:]}", "audio_failed")
    return p.stderr


def _ln(i: float, tp: float, lra: float) -> str:
    return f"loudnorm=I={i}:TP={tp}:LRA={lra}"


def loudnorm_2pass(src: Path, dst: Path) -> dict:
    """EBU R128 two-pass loudnorm (linear when possible) to TARGET, resampled to SR stereo."""
    t = TARGET
    err = _run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(src), "-af",
                _ln(t["I"], t["TP"], t["LRA"]) + ":print_format=json", "-f", "null", "-"], "loudnorm pass 1")
    m = json.loads(err[err.rindex("{"):err.rindex("}") + 1])
    af = (_ln(t["I"], t["TP"], t["LRA"]) + f":measured_I={m['input_i']}:measured_TP={m['input_tp']}"
          f":measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true,"
          f"aresample={SR}")
    _run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-af", af, "-ac", "2", "-c:a", "pcm_s16le", str(dst)],
         "loudnorm pass 2")
    return {"input_i": float(m["input_i"]), "input_tp": float(m["input_tp"])}


def loudness(path: Path) -> float | None:
    """Integrated loudness (LUFS) of the first audio stream, via ebur128."""
    p = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-map", "0:a:0", "-af", "ebur128",
                        "-f", "null", "-"], capture_output=True, text=True)
    m = re.findall(r"I:\s+(-?[\d.]+) LUFS", p.stderr)
    return float(m[-1]) if m else None


def mix(pdir: Path, sb: dict, pl: dict, rdir: Path, force: bool = False) -> dict | None:
    segs, warnings = segments(pdir, sb, pl)
    music = music_file(pdir)
    if not segs and not music:
        return None
    total_ms = pl["duration_ms"]
    key = hashlib.sha1(json.dumps([AUDIO_VERSION, [[s["key"], s["t0_ms"]] for s in segs], total_ms,
                                   video_key(music) if music else None, TARGET, BED_I, DUCK, AAC]).encode()).hexdigest()
    out = rdir / f"audio.{key[:12]}.m4a"
    meta_path = out.with_suffix(".json")
    info = {"key": key, "file": str(out), "segments": [[s["scene"], s["t0_ms"]] for s in segs],
            "music": music.name if music else None, "warnings": warnings}
    if not force and out.exists() and meta_path.exists():
        return {**info, **read_json(meta_path), "cached": True}
    tmp = rdir / "audio-tmp"
    tmp.mkdir(exist_ok=True)
    d = f"{total_ms / 1000:.6f}"
    try:
        if segs:
            _track(segs, total_ms, tmp / "narr.wav")
            loudnorm_2pass(tmp / "narr.wav", tmp / "narr_n.wav")
        enc = out.with_suffix(".tmp.m4a")
        if segs and music:
            fade_out = max(0.0, total_ms / 1000 - 1.5)
            fmt = f"aformat=sample_fmts=fltp:sample_rates={SR}:channel_layouts=stereo"   # sidechain needs equal formats
            graph = (f"[1:a]aformat=sample_rates={SR}:channel_layouts=stereo,atrim=0:{d},asetpts=N/SR/TB,"
                     f"{_ln(BED_I, -6, 11)},aresample={SR},{fmt},afade=t=in:d=0.5,afade=t=out:st={fade_out:.3f}:d=1.5[bed];"
                     f"[0:a]{fmt},asplit=2[v][key];[bed][key]sidechaincompress={DUCK}[duck];"
                     f"[duck][v]amix=inputs=2:duration=first:dropout_transition=0,volume=2,alimiter=limit=0.84,apad[out]")
            cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(tmp / "narr_n.wav"), "-stream_loop", "-1",
                   "-i", str(music), "-filter_complex", graph, "-map", "[out]", "-t", d, *AAC, str(enc)]
        elif segs:
            cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(tmp / "narr_n.wav"), "-af", "apad", "-t", d, *AAC, str(enc)]
        else:
            fade_out = max(0.0, total_ms / 1000 - 1.5)
            af = (f"aformat=sample_rates={SR}:channel_layouts=stereo,atrim=0:{d},asetpts=N/SR/TB,"
                  f"{_ln(TARGET['I'], TARGET['TP'], TARGET['LRA'])},aresample={SR},afade=t=in:d=0.5,"
                  f"afade=t=out:st={fade_out:.3f}:d=1.5,apad")
            cmd = ["ffmpeg", "-y", "-loglevel", "error", "-stream_loop", "-1", "-i", str(music), "-af", af,
                   "-t", d, *AAC, str(enc)]
        log(f"[audio] mixing {len(segs)} narration segment(s){' + music bed' if music else ''}")
        _run(cmd, "audio mix")
        enc.replace(out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    for old in rdir.glob("audio.*.m4a"):
        if old != out:
            old.unlink()
            old.with_suffix(".json").unlink(missing_ok=True)
    meas = {"lufs": {"target": TARGET["I"], "measured": loudness(out)}}
    write_atomic(meta_path, json.dumps(meas))
    return {**info, **meas, "cached": False}


def mux(video: Path, audio: Path, out: Path) -> None:
    tmp = out.with_suffix(".tmp.mp4")
    p = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(video), "-i", str(audio), "-map", "0:v:0",
                        "-map", "1:a:0", "-c", "copy", "-movflags", "+faststart", str(tmp)], capture_output=True, text=True)
    if p.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise CliError(f"mux failed: {p.stderr.strip()[-300:]}", "ffmpeg_failed")
    tmp.replace(out)

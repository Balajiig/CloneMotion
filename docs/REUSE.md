# Reuse log

Rule: inspect only local copies, never browse for them. Copy only MIT / Apache-2.0 code, with attribution
(file header + an entry in the table below). Checked 2026-12-06 (M0).

## Reanimate
- Found: a local Claude Code skill install (`~/.claude/skills/reanimate`). Licence: **MIT**, (c) 2026 Niaz Morshed.
- Stack: Bun + TypeScript scripts (`capture.ts`, `frames.ts`, `sheet.ts`, `compare.ts`, `easing.ts`, `lib.ts`).
- Relevant ideas:
  - `easing.ts`: fits a sampled motion curve to known easings (duration, delay, overshoot). Matches our
    analyzer's ease fitting.
  - `compare.ts`: per-frame pixel diff plus an "activity curve" (inter-frame change). Useful for `qa-compare`.
  - `sheet.ts`: labelled contact sheets with timestamps. Same idea as our token-discipline sheets.
- Decision: **nothing copied in M0.** Our analyzer is Python/OpenCV and our runtime is Node, not Bun, so the
  code can't be dropped in. We may port the ease-fitting maths and the activity-curve metric in M2 and M6, with
  attribution in the file header and a row below.

## BeatReel
- Found: a local git checkout (origin `github.com/anand-reddi/beatreel`). Licence: **MIT**, (c) 2026 Anand Krishna.
  Bundled fonts are OFL-1.1, sfx are MIT, and `engine/worldmap.js` data is MIT (dotted-map).
- Stack: Python core (`core/voice.py` Kokoro via kokoro-onnx, `core/sound.py` mix with LUFS normalisation,
  `core/music.py` code-made beds), HTML/GSAP scenes rendered with HyperFrames (Apache-2.0, run with npx).
- Relevant ideas:
  - `core/voice.py`: per-sentence Kokoro synthesis plus line/word timing. This is the closest match to `engine/voice/`.
  - `core/sound.py`: voice/music mix normalised to -14 LUFS (needs pyloudnorm and soundfile).
- Not adopted:
  - HyperFrames renderer. CloneMotion needs its own Playwright `window.__cm.seek(tMs)` capture loop for the
    determinism contract (identical frame hashes) and per-scene caching.
  - GSAP from its node_modules. GSAP is not MIT: it ships under the GSAP "Standard no-charge" licence
    (https://gsap.com/standard-license), so we vendor it from our own `npm i gsap` (see engine/vendor/).
- Decision: **nothing copied in M0.** We may adapt `voice.py` and the loudness step in the voice milestone,
  with attribution.
- Note: a BeatReel install caches the Kokoro model files (`kokoro-v1.0.onnx`, `voices-v1.0.bin`). Point
  `KOKORO_MODEL_DIR` at that folder to avoid a second download.

## M5 (voice + audio)
- BeatReel `core/voice.py` / `core/sound.py` were not copied. `engine/voice/kokoro_worker.py` calls kokoro-onnx's
  public API (`Kokoro.create_timed`) directly and the loudness step is ffmpeg's two-pass `loudnorm`, so neither
  pyloudnorm nor soundfile is needed in the main interpreter.
- kokoro-onnx (**MIT**, (c) 2025 thewh1teagle) is a runtime dependency installed by the user, not vendored. The
  Kokoro-82M weights (`kokoro-v1.0.onnx`, `voices-v1.0.bin`, Apache-2.0) are downloaded by the user into
  `KOKORO_MODEL_DIR`. An existing install can be reused without copying: `CM_VOICE_PYTHON=<venv python>` and
  `KOKORO_MODEL_DIR=<folder with the model files>`.

## Copied files
| File | From | Licence | Attribution |
|---|---|---|---|
| (none yet) | | | |

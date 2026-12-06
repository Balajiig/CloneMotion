# Workflow: voice (optional narration)

Goal: one WAV per narrated scene (`audio/voice/<B>.<key>.wav`), `audio/voice.json` (durations, word timings), and
scene durations aligned so every line fits. Voice is off by default; a video without it is complete and silent.

Needs: `storyboard/storyboard.json` with `scenes[].narration.text` (drafts write one from the copy) or a script
file, plus Kokoro: `kokoro-onnx` importable in `CM_VOICE_PYTHON` (default: this python) and
`kokoro-v1.0.onnx` + `voices-v1.0.bin` in `KOKORO_MODEL_DIR` (default `~/.cache/clonemotion/kokoro`).
`bin/clonemotion doctor` shows the `kokoro (voice)` row with the exact setup line.

## Steps
1. Write the narration (Edit storyboard.json, or a script file):
   - Spoken copy, not the on-screen text verbatim: one short sentence or two per scene, from brand messaging
     only (validate rejects reference text). About 2.5 words per second of the scene's duration.
   - Script file (optional): JSON `{"B1": "...", "B3": ""}` or lines `B1: ...`. An empty text removes that
     scene's narration. `--script` writes the text into storyboard.json.
2. `bin/clonemotion voice <p> [--voice af_heart] [--script FILE] --json`
   - `synthesized` vs `cached`: only changed lines are re-synthesized (key = text + voice + speed + model).
   - `segments`: `[id, duration_ms, word-timing src]`. Durations are measured from the WAV. Word timings are
     `measured` only when the model reports phoneme durations; otherwise `inferred` (spread over the voiced
     span by letters). Say which in the report.
   - `retimed`: `[id, old_ms, new_ms]`. A scene grows to narration + 300 ms (+ the next scene's in-page overlap)
     when the line is longer than its visuals. With a `--duration-ms` target the time is taken back from scenes
     with spare hold; `warnings` says when it cannot be (then shorten the line or raise the target).
   - Rerunning is stable; hand edits to `duration_ms` become the new visual length.
3. Render as usual (`workflows/render.md`). Only retimed scenes (and a scene that fades in over one) re-render;
   the narration is mixed at -16 LUFS and muxed as AAC. Optional bed: `render --music FILE` (kept in audio/,
   ducked under the voice; `--music none` removes it). `--silent` renders without audio.
4. Report: engine + voice, per-scene durations, what was retimed, total vs target, word-timing evidence.

## Voices
Kokoro ids look like `af_heart`, `af_bella`, `am_michael`, `bf_emma`, `bm_george` (a/b = US/UK, f/m). An unknown
id exits 2 and lists the available ones. One voice per video unless the user asks otherwise.

## Errors
| symptom | action |
|---|---|
| exit 3 `missing_dep` | relay the `fix` line (pip install / model download / KOKORO_MODEL_DIR); continue silent |
| exit 1 `no_narration` | write `narration.text` or pass `--script` |
| exit 2 `--script ...` | ids must exist (B1..Bn); text ≤ 400 chars |
| render exit 1 `voice_stale` | narration edited after `voice`: rerun `voice` (or `render --silent`) |
| render warning `runs ... into the next scene` | rerun `voice` to realign |
| validate `contains reference text` | rewrite the narration |

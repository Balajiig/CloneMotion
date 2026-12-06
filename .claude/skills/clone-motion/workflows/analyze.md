# Workflow: analyze

Goal: turn a reference video into cached measurements and a short, evidence-labelled description
of its structure, without viewing frames in bulk.

## Steps
1. `bin/clonemotion doctor --json`. If `ok` is false and ffmpeg/OpenCV/NumPy are in `missing`, stop and
   give the user the `fix` lines. (jsonschema / playwright / gsap are not needed for analysis.)
2. Choose a project name (a-z 0-9 _ -). If the user gave none, the CLI derives one from the file name.
3. `bin/clonemotion analyze <video> --project <name> --json`
   - First run computes `metadata, frames, scenes, sheets, colors, motion, text, spec`; reruns report
     unchanged stages under `cached`.
   - Use `--force` only if the user asks to recompute or outputs look corrupted.
4. `bin/clonemotion inspect <name> --json` for the summary: video size/fps/duration, scenes
   `[id, t0_ms, t1_ms, in, n_elements]` (`in` = start | cut | fade | wipe | slide | zoom | other),
   global palette, sheet paths. For timing, transitions and element entries read `analysis/scenes.md`.
5. View contact sheets: at most 3 images in this step (`analysis/sheets/sheet-01.jpg` …). Each tile shows
   `mm:ss.mmm Sn`. Use them to describe layout, element types and motion direction.
6. For one scene's detail: `inspect <name> --scene S2 --json` (transition, rest frame path, elements
   with entry/exit summaries). View its rest frame only if needed (1 image).
7. To build or check the motion spec (roles, text, validation), continue with `reverse-engineer.md`.

## Report to the user (≤15 lines)
- Video: WxH, fps, duration, audio yes/no (measured).
- Scenes: id, time range, transition in (type, duration, ease) (measured; cuts ±1 frame).
- Palette: top 4-6 hex with share (measured); roles like "background" are inferred, say so.
- Per scene, one line of motion grammar from scenes.md (entries with ease and conf).
- Limitations (off-frame timings inferred, merged/missed elements).
- Paths: sheets, scenes.md, motion-spec.json.

## Rules
- Label every statement measured / inferred / assumed. Never claim access to original layers/keyframes.
- Do not transcribe or reuse the reference's text, logos or artwork as output content; text read from
  sheets is evidence of size/position only.
- Never Read `analysis/palette.json` or `meta.json` whole if >20 KB; use `inspect`.
- If scenes look wrong (e.g. a flash split a scene), say so; do not hand-edit generated JSON.

## Outputs produced
| File | Contents |
|---|---|
| `analysis/meta.json` | ffprobe fields, sampling schedule (`samples_ms`) |
| `analysis/scenes.json` | scenes + transitions (type, dur, dir, ease, conf, frame spans) |
| `analysis/elements.json` | per-scene bg, element tracks, entry/exit fits, paths |
| `analysis/text.json` | text-like regions per scene (no OCR) |
| `analysis/motion-spec.json` | the spec (schema motion-spec/1), compact |
| `analysis/scenes.md` | readable scene table |
| `analysis/palette.json` | global palette (hex, share, Lab) + per-sample top-5 colours |
| `analysis/sheets/sheet-NN.jpg` | ≤3 overview sheets, 12 tiles each, labelled with scene ids |
| `analysis/frames/Sn_<ms>ms.jpg` | one rest frame per scene (≤960 px) |
| `cache/<vkey>/` | probe.json, samples npz (320 px) |

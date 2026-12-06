# Workflow: analyze

Goal: turn a reference video into cached measurements and a short, evidence-labelled description
of its structure, without viewing frames in bulk.

## Steps
1. `bin/clonemotion doctor --json`. If `ok` is false and ffmpeg/OpenCV/NumPy are in `missing`, stop and
   give the user the `fix` lines. (jsonschema / playwright / gsap are not needed for analysis.)
2. Choose a project name (a-z 0-9 _ -). If the user gave none, the CLI derives one from the file name.
3. `bin/clonemotion analyze <video> --project <name> --json`
   - First run computes `metadata, frames, sheets, colors`; reruns report them under `cached`.
   - Use `--force` only if the user asks to recompute or outputs look corrupted.
4. `bin/clonemotion inspect <name> --json` for the summary: video size/fps/duration, coarse segments
   `[id, t0_ms, t1_ms, in]` (`in` = start | cut | gradual), global palette, sheet paths.
5. View contact sheets: at most 3 images in this step (`analysis/sheets/sheet-01.jpg` …). Each tile shows
   `mm:ss.mmm Sn`. Use them to describe layout, element types and motion direction.
6. For one segment's detail: `inspect <name> --scene S2 --json` (time range, transition span,
   representative frame path, dominant colours). View its representative frame only if needed (1 image).

## Report to the user (≤15 lines)
- Video: WxH, fps, duration, audio yes/no (measured).
- Segments: id, time range, how it starts (cut / gradual) (measured, sample-level ±1 sample).
- Palette: top 4-6 hex with share (measured); roles like "background" are inferred, say so.
- Per segment, one line on layout and motion seen on the sheets (inferred from sheets; low-medium conf).
- What is not measured yet (exact transition timing, easing curves, element tracks).
- Paths: sheets and meta.json.

## Rules
- Label every statement measured / inferred / assumed. Never claim access to original layers/keyframes.
- Do not transcribe or reuse the reference's text, logos or artwork as output content; text read from
  sheets is evidence of size/position only.
- Never Read `analysis/palette.json` or `meta.json` whole if >20 KB; use `inspect`.
- If segments look wrong (e.g. a fast motion split a scene), say so; do not hand-edit meta.json.

## Outputs produced
| File | Contents |
|---|---|
| `analysis/meta.json` | ffprobe fields, sampling schedule (`samples_ms`), coarse `segments` |
| `analysis/palette.json` | global palette (hex, share, Lab) + per-sample top-5 colours |
| `analysis/sheets/sheet-NN.jpg` | ≤3 overview sheets, 12 tiles each, evenly spaced samples |
| `analysis/frames/Sn_<ms>ms.jpg` | one representative frame per segment (≤960 px) |
| `cache/<vkey>/` | probe.json, samples npz (320 px) |

# Workflow: analyze

Goal: turn a reference video into cached measurements and a short, evidence-labelled description
of its structure, without viewing frames in bulk.

## Steps
1. `bin/clonemotion doctor --json`. If `ok` is false and ffmpeg/OpenCV/NumPy are in `missing`, stop and
   give the user the `fix` lines. (jsonschema / playwright / gsap are not needed for analysis.)
2. Choose a project name (a-z 0-9 _ -). If the user gave none, the CLI derives one from the file name.
3. `bin/clonemotion analyze <video> --project <name> --json`
   - First run computes `metadata, frames, scenes, sheets, beats, colors, motion, text, spec`; reruns report
     unchanged stages under `cached`.
   - Use `--force` only if the user asks to recompute or outputs look corrupted.
4. `bin/clonemotion inspect <name> --json` for the summary: video size/fps/duration, scenes
   `[id, t0_ms, t1_ms, in, n_elements]` (`in` = start | cut | fade | wipe | slide | zoom | other),
   global palette, sheet paths. For timing, transitions and element entries read `analysis/scenes.md`.
5. View contact sheets: at most 3 images in this step (`analysis/sheets/sheet-01.jpg` …). Each tile shows
   `mm:ss.mmm Sn`. Use them to describe layout, element types and motion direction.
6. Beats (children of scenes, ±1 frame): read `analysis/beats.md` (id Sn.Bk, t0, t1, kind, peak, what changed;
   measured), never beats.json. Header: beat start = first frame of change; scene cut = transition mid; a
   transition beat is exactly t0-t1 and the next beat starts at t1 + 1; how the threshold was set (clip noise
   or floor). Kinds: `continuous` = slow sub-threshold change (typing, line draw), `event` = small sharp change
   that holds ("Post" -> "Posted"). A new region starting while something else moves is its own beat; a
   stagger (onsets <= 250 ms apart) stays one. The caption band is masked: swaps are `caption_events`, not
   beats; `cap` = a beat starting within 200 ms of a swap. Grouping beats into story beats is Claude's job
   (annotations.json). View `sheets/beats/<Sn.Bk>.jpg` (+ `gap_f<a>-f<b>.jpg` rests) in order, 3 per step;
   together they cover every frame (coverage in beats.md). `beats <name> --json` reruns only this stage.
7. Zoom into a moment: `bin/clonemotion sheet <name> --start MS --end MS [--fps 30] [--crop x,y,w,h] [--tiles ≤12]`
   or `--beat S2.B3` -> one labelled filmstrip (`mm:ss.mmm fN`, ≤1600 px, cached) in `analysis/sheets/range/`.
8. For one scene's detail: `inspect <name> --scene S2 --json` (transition, rest frame path, elements
   with entry/exit summaries). View its rest frame only if needed (1 image).
9. To build or check the motion spec (roles, text, validation), continue with `reverse-engineer.md`.

## Report to the user (≤15 lines)
- Video: WxH, fps, duration, audio yes/no (measured).
- Scenes: id, time range, transition in (type, duration, ease; blur-dissolves are `dissolve`, with `incoming`
  fly_in / overlay / replace) (measured; cuts ±1 frame).
- Beats: the beats.md table, trimmed to what matters (measured start = first changed frame).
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
| `analysis/scenes.json` | scenes + transitions (type, dur, dir, ease, conf, frame spans, incoming, blur) |
| `analysis/elements.json` | per-scene bg, element tracks, entry/exit fits, paths |
| `analysis/text.json` | text-like regions per scene (no OCR) |
| `analysis/motion-spec.json` | the spec (schema motion-spec/1), compact |
| `analysis/scenes.md` | readable scene table |
| `analysis/palette.json` | global palette (hex, share, Lab) + per-sample top-5 colours |
| `analysis/sheets/sheet-NN.jpg` | ≤3 overview sheets, 12 tiles each, labelled with scene ids |
| `analysis/beats.json` / `beats.md` | beats per scene + transition t0/mid/t1 + caption band/events (<15 KB) / table |
| `analysis/activity.json` | per-frame activity curve (masked, x100 ints) |
| `analysis/sheets/beats/<Sn.Bk>.jpg` | one filmstrip per beat (≤12 exact frames, adaptive spacing) + gap strips |
| `analysis/sheets/range/<key>.jpg` | filmstrips made by `sheet` |
| `analysis/frames/Sn_<ms>ms.jpg` | one rest frame per scene (≤960 px) |
| `cache/<vkey>/` | probe.json, samples npz (320 px) |

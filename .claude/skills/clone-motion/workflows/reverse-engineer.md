# Workflow: reverse-engineer

Goal: turn the measured analysis into a motion spec that Claude has checked. Claude adds meaning
(roles, text content, font class, layer) as `inferred`, and never overwrites measurements.

## Inputs (from `analyze`)
`analysis/scenes.md` (readable table), `analysis/sheets/*.jpg`, `analysis/frames/Sn_<ms>ms.jpg` (one
rest frame per scene), `inspect <p> --scene Sn --json` (compact per-scene detail).
Never Read `motion-spec.json` / `elements.json` / `palette.json` whole (they can be >20 KB).

## Steps
1. `bin/clonemotion analyze <video> --project <p> --json`. This runs the full chain, and unchanged stages
   come from cache. Then `bin/clonemotion validate <p>` (exit 3 means install jsonschema; relay the `fix`).
2. Read `analysis/scenes.md`. For each row, check: time range, bg, transition (type, duration, ease),
   and elements with their entry (type, direction, start+duration, ease, `meas`/`infe` + conf).
3. View at most 3 contact sheets (each tile is labelled `mm:ss.mmm Sn`). If a scene is unclear, view its
   rest frame (1 image). Compare what you see with the table:
   - an element missing, split in two, or merged with another → note it as a limitation; do not invent it
   - a transition type that contradicts the sheets → say so; do not edit scenes.json
4. Add meaning in `analysis/annotations.json`. It is small, so write it directly:
   ```json
   {"S1.e1": {"role": "headline", "text": "SUMMER SALE", "font_class": "sans", "layer": 3, "conf": 0.7},
    "S1.e2": {"role": "decor", "layer": 1, "conf": 0.6}}
   ```
   - keys are element ids from `inspect --scene` (`Sn.eK`)
   - role: headline | subhead | body | logo | product | shape | icon | image | cta | decor | other
   - font_class: sans | serif | mono | display | script | unknown
   - layer: higher means in front. `conf`: your confidence (0.3 to 0.8; never 1.0 for a visual judgement)
   - `text`: what the sheet shows. It is evidence of length and line count only, and never output copy.
5. Rerun `analyze` (only the `spec` stage recomputes), then `validate`. Unknown ids are reported as
   warnings on stderr.
6. Report to the user in at most 15 lines: scenes with timing and transitions, the motion grammar per scene
   (e.g. "headline cuts in; dot moves right 0.5+2.0 s power2.inOut"), what is measured vs inferred, and
   the open limitations.

## How to read the evidence
| Field | src | Meaning |
|---|---|---|
| scene t0/t1, transition type/dur | measured | native-fps refinement, ±1 frame for cuts |
| entry/exit ease | measured if fit err <= 0.03, else inferred | GSAP name; `note` holds cubic-bezier + err |
| entry t0/dur of off-frame slides | inferred | start assumed just outside the frame |
| bbox_norm, bg, palette | measured | normalised 0-1, top-left origin |
| role/text/font/layer | inferred (annotations) or assumed | Claude's reading of the sheets |

## Rules
- Never claim access to the original project, layers or keyframes. Fitted eases are approximations.
- Never copy the reference's text, logos or artwork into output. `text` here is analysis evidence only.
- Do not hand-edit `motion-spec.json`, `scenes.json` or `elements.json`. They are regenerated. Meaning
  goes only into `annotations.json`, and measurement problems go into the report.
- If `validate` fails after annotating, fix `annotations.json` (bad role/font enum) and rerun.

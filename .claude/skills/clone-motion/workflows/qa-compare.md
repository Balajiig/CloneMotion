# Workflow: qa-compare (reference vs output)

Goal: `qa/<fmt>/compare.md` + `compare.json` + `compare-N.jpg`: what carried over from the reference, what is only
similar, and what differs (on purpose or not). Run it after a render, before reporting a video as done.

Needs: `analysis/motion-spec.json`, `storyboard/storyboard.json`, and a render of the same storyboard
(`render/<fmt>/<p>_<fmt>.mp4` + sidecar). Exit 1 `stale_render` = render again first.

## Steps
1. `bin/clonemotion compare <p> [--format 9x16] [--preview] --json`. The analyzer measures the output MP4
   (cached by its video key in `qa/<fmt>/`), so reference and output carry the same kind of evidence.
2. Read `compare.md` (≤ 80 lines; never the JSON whole) and view at most one `compare-N.jpg`
   (REF left, OUT right per scene, timestamps burned in).
3. Report in four groups, as the report does, with numbers:
   - **What matched**: scene count, cuts where the plan put them, transition types, easing families, brand
     colours rendered (Delta E ≤ 5), background lightness structure.
   - **Only similar**: e.g. scene timing that keeps each scene's share of the total but not its length
     (expected after `--duration-ms` or narration), an ease with the same in/out mode but another curve.
   - **Differs**: say why if you can (template signature effect, merged motion, retime). Offer a fix only when it
     goes against the user's intent.
   - **Different on purpose**: palette distance from the reference (brand swap) and the on-brand pixel share.
   Never call "similar" a match. `n/a` = not measurable in the output (motion merged with a panel, or the
   analyzer's type confidence < 0.5); say so instead of guessing.

## Split-screen video (`compare <p> --video`)
`qa/<fmt>/compare.mp4` (1080x1080, <= 15 s, sped up uniformly if longer) + `compare.gif` (540 px, 12 fps).
Reference left, output right; output scene k at fraction f shows its reference scene at the same fraction. Under
each panel: that video's scene cuts (type labelled) + playhead; a flash label on each boundary; an ease inset per
panel (left: fitted reference ease, right: measured output ease, or "planned, not separable"). Overlays come from
compare.json, nothing new is measured. Do not view the MP4; if needed, view ONE frame grab. Cached by key.

## Grades
| metric | match | similar |
|---|---|---|
| scene length vs reference | within one analysis sample (+ transition span) | same share of the total ±5 points |
| cut position vs plan | within one sample of the planned boundary | within two samples |
| transition type | same type | same family (fade/dissolve, slide/push/wipe, zoom/mask) |
| easing | same curve (power2.out) | same mode (.out) |
| background colour | Delta E (CIE76) ≤ 5 | ≤ 12 |

## Errors
| symptom | action |
|---|---|
| exit 1 `not_found` (no render) | `render` (or `render --preview`, then `compare --preview`) |
| exit 1 `stale_render` | storyboard changed after the render: render again |
| scene count differs | strong in-scene motion read as a cut (see "Extra boundaries"); report it, no fix needed |

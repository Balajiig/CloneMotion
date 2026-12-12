---
name: clone-motion
description: Analyse a reference 2D motion video (MP4/MOV/WebM/GIF) and re-create its motion style as an original video in another brand's identity, fully offline via the `clonemotion` CLI. Use when the user says things like "analyse this reference video", "analyze this ad/explainer/promo", "clone this motion style", "make a video that moves like this", "reverse-engineer the timing/easing of this video", "generate a branded video from this", "re-skin this video for our brand", or asks for scene cuts, contact sheets, palette or a motion spec of a video.
---

# clone-motion (router)

Reference → motion spec (timing, structure, easing, layout ratios) → original branded MP4.
Scripts compute (no AI inside); Claude steers.
Load **one** `workflows/` file at a time. Setup: run from a CloneMotion checkout; if `bin/clonemotion` is not in the
cwd (installed via `npx skills add` / plugin) use `${CLONEMOTION_HOME:-$CLAUDE_PLUGIN_ROOT}/bin/clonemotion` (plugin:
`clonemotion` is on PATH) with `CM_PROJECTS=$PWD/projects`; no checkout -> relay the README install steps.

## Capabilities (current)
- Cached analysis: sheets, Lab palette, scene cuts (±1 frame) + types, beats per scene (±1 frame) + filmstrips, element
  tracks with GSAP eases, text regions (no OCR) -> `motion-spec.json`.
- Brand profile (contrast ≥ 4.5, font fallbacks). Storyboard draft: each reference scene -> one of 9 templates
  (kinetic-typography, logo-reveal, product-showcase, image-reveal, call-to-action, shape-animation,
  floating-elements, icon-animation, zoom-transition) with the reference's timing/eases and brand identity.
  Claude writes copy + narration. Deterministic GSAP scenes (`__cm.seek`) in 16:9 / 9:16 / 1:1.
- Render: parallel cached parts, stream-copy join, transitions in-page or xfade, preview 480p/15 fps, final
  native/30 fps; `validate-video`. Optional voice (Kokoro, offline) aligned to scenes, -16 LUFS mix, ducked bed.
- `compare`: reference vs output measured by the same analyzer -> matched / only similar / differs report;
  `--video` adds a 1080x1080 split-screen MP4 + GIF (cut markers, ease insets). `demo`: bundled example, < 2 min.

## Intent → workflow
| User intent | Workflow |
|---|---|
| "analyse this video", contact sheets, beats, filmstrip of a range, palette | `workflows/analyze.md` |
| "reverse-engineer the timing/easing", "build the motion spec" | `workflows/reverse-engineer.md` |
| "use our brand", logo/colours/fonts | `workflows/brand.md` |
| "storyboard it", "map scenes to templates", "write the copy" | `workflows/storyboard.md` |
| "build the scenes", "generate the pages" | `workflows/animate.md` |
| "add a voiceover", "narrate it", "change the voice" | `workflows/voice.md` |
| "render it", "make the MP4", "preview", "export 9:16", "add music" | `workflows/render.md` |
| "how close is it to the reference", "QA it", "compare", "side-by-side video" | `workflows/qa-compare.md` |
| "use this URL / web page / site animation as the reference" | `workflows/url-input.md` |
| "analyse X, adapt to <brand>, N s, aspect, (voiceover), render final" | **End-to-end** below |
| broken run / odd output | Error recovery table below |

## End-to-end (natural language -> final MP4, no manual script calls)
Map the request to variables, run `doctor`, then this chain from the repo root. Stop on a non-zero exit and use the
error table; the only interactive step is the copy pass. No voiceover asked -> skip `voice` (video is silent).
Brand: `BRAND_DIR` holds brand.json + assets; if the user gave loose material, build it first (`brand.md`).
<!-- e2e:start -->
```bash
bin/clonemotion analyze "$VIDEO" --project "$NAME" --json
bin/clonemotion brand init "$NAME" --from "$BRAND_DIR" --json
bin/clonemotion brand validate "$NAME" --json
bin/clonemotion storyboard "$NAME" --aspect "$ASPECT" --duration-ms "$DUR_MS" --json
# copy pass: rewrite copy + narration in storyboard/storyboard.json (workflows/storyboard.md), then:
bin/clonemotion validate "$NAME" --json
bin/clonemotion voice "$NAME" --json                  # voiceover asked; exit 3 -> relay fix, continue silent
bin/clonemotion render "$NAME" --preview --json       # view ONE contact sheet of the preview
bin/clonemotion render "$NAME" --json
bin/clonemotion validate-video "${CM_PROJECTS:-projects}/$NAME/render/$FMT/${NAME}_$FMT.mp4" --json
bin/clonemotion compare "$NAME" --json                # report matched / only similar / differs
```
<!-- e2e:end -->
Example: "Analyse ./input/reference.mp4, adapt to Fernhollow, 20s 9:16, add voiceover, render final" ->
`VIDEO=./input/reference.mp4 NAME=reference BRAND_DIR=<fernhollow dir> ASPECT=9:16 FMT=9x16 DUR_MS=20000`.
Report: output path, validate-video line, voice/retime summary, compare verdict, anything assumed.

## Invariants (never break)
1. Evidence vs inference: every spec value carries `src` = measured | inferred | assumed and `conf` 0-1; times in
   source ms. Never claim access to original layers/keyframes when analysing video — those values are estimates.
   Exception: values read directly from a Lottie file or a live page capture are real; tag them src=measured,
   conf=1.0, and record which source they came from (lottie | capture).
2. Originality: the reference gives only timing, structure, easing, layout ratios. Never copy its logos,
   text, artwork or exact composition. Brand assets come only from the brand profile.
3. Determinism: rendering and analysis are scripts; same input = same output. No AI calls inside them.
4. Token discipline: view sheets/filmstrips only (≤3 images per step, ≤1600 px, timestamps burned in); every
   beat filmstrip may be viewed in batches of 3, in beat order. Never single frames in bulk; never Read JSON >20 KB.
5. Run `clonemotion doctor` first in a session; if a dependency is missing, relay its exact fix line.

## CLI cheat sheet
```bash
bin/clonemotion doctor [--json]                       # deps; exit 3 = something required missing
bin/clonemotion init <p> | status <p> | inspect <p> [--scene S2] | validate <p> | brand init|validate <p> [--from DIR]
bin/clonemotion analyze <video> [--project <name>] | beats <p>     # beats.md + one filmstrip per beat
bin/clonemotion sheet <p> --start MS --end MS [--fps N] [--crop x,y,w,h] [--tiles ≤12] | sheet <p> --beat Sn.Bk
bin/clonemotion storyboard <p> [--aspect 16:9|9:16|1:1] [--duration-ms N] [--force]
bin/clonemotion voice <p> [--voice af_heart] [--script FILE]               # optional narration + alignment
bin/clonemotion generate <p> [--format 16x9|9x16|1x1]                     # scenes/<fmt>/<B>/index.html
bin/clonemotion render <p> [--preview] [--format F] [--scenes B1,B3] [--music FILE|none] [--silent]
bin/clonemotion validate-video <mp4>                  # exit 1 on targets/black/stuck/audio/loudness
bin/clonemotion compare <p> [--format F] [--preview] [--video]  # compare.md + sheets (+ compare.mp4/.gif)
bin/clonemotion demo [--project N]    # "show me a demo"/first run: examples/ clip + Pebblewick -> preview MP4
```
All commands: `--json` → one JSON object on stdout, logs on stderr; idempotent; `--force` recomputes. Exit codes:
0 ok · 1 error · 2 usage (bad args; names a-z 0-9 _ - ≤64) · 3 missing dependency.

## Project layout
`projects/<name>/{input,analysis,brand,storyboard,scenes,audio,render,cache,qa}` + `manifest.json`. Analysis:
`scenes.md` (read this), `motion-spec.json`, `scenes.json`, `elements.json`, `text.json`, `palette.json`, `meta.json`,
`sheets/sheet-NN.jpg`, `frames/<Sn>_<ms>ms.jpg`. Claude writes `analysis/annotations.json` (roles/text/font/layer,
src inferred), `brand/brand.json` (from the user's material) and `storyboard/storyboard.json` (copy + draft tweaks).

## QA checklist (before reporting analysis results)
- [ ] `status`: every stage `done`; scene + beat boundaries plausible on sheets/filmstrips (beats.md table).
- [ ] `validate` passes; poor ease fits reported as inferred; palette matches the sheets (fades blend: expected).
- [ ] Every claim labelled measured / inferred / assumed; ≤3 images viewed; timestamps from tile labels/`inspect`.
- [ ] Storyboard: `validate` passes; copy is original (brand messaging only); measured beats kept.
- [ ] Render: preview checked on one contact sheet before the final; `validate-video` ok; warnings reported.
- [ ] Voice: word-timing src stated; retimed scenes listed. Compare: "similar" never reported as "matched".

## Error recovery
| Symptom | Cause | Action |
|---|---|---|
| exit 3, `missing_dep` | ffmpeg/OpenCV/NumPy missing | relay the `fix` line from `--json` output; do not pip/npm install unasked |
| exit 1, `not_found` / `bad_video` | wrong path or name / unreadable video | check path (`init <name>` for new); ask for an MP4 H.264 export |
| stage `stale` | input video or analyzer params changed | rerun `analyze` (only stale stages recompute) |
| wrong scene split / missed element | detector limits (flash, gradient bg, overlap) | report it; never hand-edit generated JSON |
| `validate` exit 1 | bad annotation enum or corrupted spec | fix annotations.json, rerun `analyze` |
| exit 1, `bad_brand` on storyboard | brand.json errors | `brand validate`, fix per `workflows/brand.md` |
| doctor: `motion build (dist/)` missing | TS not compiled | relay `npm i && npm run build:motion` |
| exit 1 `render_failed` | a scene page errored | open `scenes/<fmt>/<B>/index.html`, read `__cm.error` |
| validate-video errors | bad frames/timing/audio | see table in `workflows/render.md` |
| voice exit 3 | Kokoro package/model missing | relay the `fix` line; render stays silent |
| render `voice_stale` / compare `stale_render` | edited after voice / render | rerun `voice` / `render` |

---
name: clone-motion
description: Analyse a reference 2D motion video (MP4/MOV/WebM/GIF) and re-create its motion style as an original video in another brand's identity, fully offline via the `clonemotion` CLI. Use when the user says things like "analyse this reference video", "analyze this ad/explainer/promo", "clone this motion style", "make a video that moves like this", "reverse-engineer the timing/easing of this video", "generate a branded video from this", "re-skin this video for our brand", or asks for scene cuts, contact sheets, palette or a motion spec of a video.
---

# clone-motion (router)

Reference video → motion spec (timing, structure, easing, layout ratios) → original branded MP4.
Claude reasons and orchestrates; `bin/clonemotion` computes and renders (no AI inside it).
Load **one** workflow file at a time from `workflows/` when its intent is active.

## Capabilities (current)
- Project setup and manifest. Cached analysis: ffprobe metadata, sampling (≤8 fps, 320 px), contact
  sheets (4x3, timestamps), Lab k-means palette.
- Reverse-engineering: scene cuts (±1 frame) and transition typing (cut/fade/wipe/slide/zoom/other),
  per-scene bg + element tracks, entry/exit with fitted GSAP eases, text regions (no OCR),
  `motion-spec.json` + `scenes.md`, `validate`.
- Brand profile (init/validate: assets, contrast ≥ 4.5, font fallbacks). Storyboard draft: each reference scene
  mapped to one of 5 templates (kinetic-typography, logo-reveal, product-showcase, image-reveal, call-to-action)
  with the reference's durations, eases, directions and brand colours/fonts/assets. Claude writes the copy.
- Templates are deterministic GSAP scenes (`window.__cm.seek`) for 16:9 / 9:16 / 1:1.
- Generate self-contained file:// scene pages; render clips in Chromium (cached per scene, partial re-render),
  transitions in-page or via ffmpeg xfade, concat to H.264 MP4 (preview 480p/15 fps, final native/30 fps);
  `validate-video` (ffprobe targets, black/frozen frames).
- Not yet: voice/narration, QA compare against the reference. Say so plainly; do not improvise them.

## Intent → workflow
| User intent | Workflow | Status |
|---|---|---|
| "analyse this video", "what happens in this reference", contact sheets, palette | `workflows/analyze.md` | available |
| "reverse-engineer the timing/easing", "build the motion spec", "what eases does it use" | `workflows/reverse-engineer.md` | available |
| "use our brand", "here is our logo/colours/fonts", brand setup | `workflows/brand.md` | available |
| "storyboard it", "map scenes to templates", "write the copy" | `workflows/storyboard.md` | available |
| "build the scenes", "generate the pages" | `workflows/animate.md` | available |
| "render it", "make the MP4", "preview", "export 9:16" | `workflows/render.md` | available |
| "clone this motion style", "generate a branded video from this" | `analyze.md` → `reverse-engineer.md` → `brand.md` → `storyboard.md` → `animate.md` → `render.md` | available (silent) |
| voice, qa-compare, troubleshoot | (later milestones) | not built |

## Invariants (never break)
1. Evidence vs inference: every spec value carries `src` = measured | inferred | assumed and `conf` 0-1.
   Times in source ms. Never claim access to the original layers, keyframes or project files.
2. Originality: the reference gives only timing, structure, easing, layout ratios. Never copy its logos,
   text, artwork or exact composition. Brand assets come only from the brand profile.
3. Determinism: rendering and analysis are scripts; same input = same output. No AI calls inside them.
4. Token discipline: view contact sheets only (≤3 images per step, ≤1600 px, timestamps burned in).
   Never view individual frames in bulk. Never Read a JSON file >20 KB; use `inspect --json`.
5. Run `clonemotion doctor` first in a session; if a dependency is missing, relay its exact fix line.

## CLI cheat sheet
```bash
bin/clonemotion doctor [--json]                       # deps; exit 3 = something required missing
bin/clonemotion init <name>                           # projects/<name>/ + manifest.json
bin/clonemotion analyze <video> [--project <name>] [--force] [--json]
bin/clonemotion status <project> [--json]             # done / stale / missing per stage
bin/clonemotion inspect <project> [--scene S2] [--json]
bin/clonemotion validate <project> [--json]           # spec + brand + storyboard; exit 1 invalid, 3 no jsonschema
bin/clonemotion brand init <project> [--from DIR]     # brand/brand.json (template or copy + assets)
bin/clonemotion brand validate <project> [--json]     # assets, contrast >= 4.5, font fallbacks
bin/clonemotion storyboard <project> [--aspect 16:9|9:16|1:1] [--duration-ms N] [--force] [--json]
bin/clonemotion generate <project> [--format 16x9|9x16|1x1] [--json]        # scenes/<fmt>/<B>/index.html
bin/clonemotion render <project> [--preview] [--format F] [--scenes B1,B3] [--force] [--json]
bin/clonemotion validate-video <mp4> [--json]         # exit 1 on codec/size/fps/frames/duration/black/stuck
```
All commands: `--json` → one compact JSON object on stdout, logs on stderr; idempotent; `--force` recomputes.
Exit codes: 0 ok · 1 error (e.g. file not found, unreadable video) · 2 usage · 3 missing dependency.

## Project layout
`projects/<name>/{input,analysis,brand,storyboard,scenes,audio,render,cache}` + `manifest.json`.
Analysis outputs: `analysis/scenes.md` (read this), `motion-spec.json`, `scenes.json`, `elements.json`,
`text.json`, `palette.json`, `meta.json`, `sheets/sheet-NN.jpg`, `frames/<Sn>_<ms>ms.jpg` (rest frames).
Claude's hand-written files: `analysis/annotations.json` (roles/text/font/layer, src inferred),
`brand/brand.json` (from the user's material) and `storyboard/storyboard.json` (copy + tweaks on the draft).

## QA checklist (before reporting analysis results)
- [ ] `status` shows every analysis stage `done` (none `stale`/`missing`).
- [ ] Scene count and boundaries look plausible on the sheets (cuts land between differing tiles).
- [ ] `validate` passes; poor ease fits are reported as inferred, not as facts.
- [ ] Palette top colours match what the sheets show; fades produce blended in-between colours (expected).
- [ ] Every claim in the report is labelled measured / inferred / assumed.
- [ ] Viewed ≤3 images; quoted timestamps from tile labels or `inspect`, not guessed.
- [ ] Storyboard: `validate` passes; copy is original (brand messaging only); measured beats kept.
- [ ] Render: preview checked on one contact sheet before the final; `validate-video` ok; warnings reported.

## Error recovery
| Symptom | Cause | Action |
|---|---|---|
| exit 3, `missing_dep` | ffmpeg/OpenCV/NumPy missing | relay the `fix` line from `--json` output; do not pip/npm install unasked |
| exit 1, `not_found` | wrong video path or project name | check path; `clonemotion init <name>` for new projects |
| exit 1, `bad_video` | unreadable/no video stream/no fps | ask for another export (MP4 H.264 preferred) |
| exit 2, `usage` | bad args or project name | names: a-z 0-9 _ - (≤64) |
| stage `stale` | input video or analyzer params changed | rerun `analyze` (only stale stages recompute) |
| wrong scene split / missed element | detector limits (flash, gradient bg, overlap) | report it; never hand-edit generated JSON |
| `validate` exit 1 | bad annotation enum or corrupted spec | fix annotations.json, rerun `analyze` |
| `annotation for unknown element` | stale ids after re-analysis | re-read ids via `inspect --scene` |
| exit 1, `bad_brand` on storyboard | brand.json errors | `brand validate`, fix per `workflows/brand.md` |
| doctor: `motion build (dist/)` missing | TS not compiled | relay `npm i && npm run build:motion` |
| exit 1 `render_failed` | a scene page errored | open `scenes/<fmt>/<B>/index.html`, read `__cm.error` |
| validate-video errors | bad frames/timing | see table in `workflows/render.md` |

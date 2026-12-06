# Workflow: animate (generate scene pages)

Goal: `projects/<p>/scenes/<fmt>/<B>/{scene.json,index.html}`. These are deterministic, self-contained pages that
render one storyboard scene (plus the previous scene underneath when the transition is drawn in-page).

Needs: `storyboard/storyboard.json` that passes `validate`, a valid brand, GSAP vendored, and dist/ compiled
(`generate` recompiles dist/ itself when a TypeScript compiler exists).

## Steps
1. `bin/clonemotion generate <p> [--format 16x9|9x16|1x1] --json` (default format = storyboard aspect).
   - It is idempotent: `written: []` means nothing changed. `compiled: true` means the TS runtime was rebuilt.
   - `transitions`: per scene `[id, mode, type]`. Mode `page` = drawn inside the incoming scene (fade, wipe,
     slide, push, zoom, mask). Mode `xfade` = ffmpeg at concat (dissolve, other). Mode `cut` = none.
2. To check a scene by eye, open `scenes/<fmt>/<B>/index.html` in Chromium (file://, no server). In devtools:
   `__cm.seek(1200)` moves to 1.2 s. Do not screenshot frames in bulk. Use a preview render + contact sheet.
3. Report: the scene list with template, duration and transition mode.

## How a page works (for debugging)
- Everything is inline (CSS, GSAP, config, a bundle of the compiled TS). Only brand assets load via
  `../../../brand/...`. Nothing from input/, analysis/ or cache/ is ever referenced.
- `window.__cm = {ready, error?, duration_ms, seek(tMs), snapshot()}`. GSAP timelines are paused and only seeked.
  There is no wall clock, randomness comes from `params.seed`, and fonts and images load before `ready`.
- `params.ambient` (default 0.03 in drafts) = slow scale drift of the whole scene so long holds don't
  freeze. Set 0 for a strict hold.

## Errors
| symptom | cause | action |
|---|---|---|
| exit 3 `missing_dep` GSAP | engine/vendor/gsap.min.js absent | relay `npm i && npm run vendor:gsap` |
| exit 3 `missing_dep` dist | no TypeScript compiler | relay `npm i && npm run build:motion` |
| exit 1 `bad_storyboard` | storyboard invalid | `clonemotion validate <p>`, fix per `workflows/storyboard.md` |
| `__cm.error` in the page | template id/slot/asset problem | read the error; fix storyboard.json, regenerate |
| `ready` never true | a scene never finishes loading (broken asset) | `brand validate`; check that the asset files decode |

## Don'ts
- Never hand-edit `scenes/**/index.html` (generated). Edit storyboard.json, brand.json or templates/ instead.
- Never use `.play()`, timers or `requestAnimationFrame` in templates (tests reject them).

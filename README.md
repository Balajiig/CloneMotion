# CloneMotion

CLI agent that studies a reference 2D motion video and renders an **original** video in another brand's
identity. It works in three steps: reference MP4 → motion spec (JSON: timing, structure, easing, layout
ratios) → branded MP4 (1920x1080, 1080x1920 or 1080x1080 at 30 fps). There is no web app and no server.
Claude Code orchestrates, and deterministic Python/Node scripts analyse and render.

## Quick start
```bash
python3 -m pip install -r requirements.txt
npm i && npm run vendor:gsap && npm run build:motion   # Playwright (pinned), TypeScript, vendored GSAP, dist/
python3 -m playwright install chromium
bin/clonemotion doctor                                 # prints the exact fix for anything missing
```
Optional voiceover (offline Kokoro): `bin/clonemotion doctor` prints the setup line, for example
`python3 -m pip install kokoro-onnx soundfile`, then the two model files (`kokoro-v1.0.onnx`, `voices-v1.0.bin`) into
`KOKORO_MODEL_DIR`. Without them, videos render silent.

Then put a reference in `./input/` (gitignored) and a brand folder (`brand.json` + assets; see
`tests/fixtures/brand/` for an invented example) somewhere local, open Claude Code in this repo, and ask:

> Analyse ./input/reference.mp4, adapt to the brand in ./brands/acme, 20s 9:16, add voiceover, render final

The `clone-motion` skill maps that to the command chain below, writes the copy and narration, checks a preview
contact sheet, renders the final MP4, validates it and reports what matched the reference:

```bash
bin/clonemotion analyze ./input/reference.mp4 --project reference
bin/clonemotion brand init reference --from ./brands/acme && bin/clonemotion brand validate reference
bin/clonemotion storyboard reference --aspect 9:16 --duration-ms 20000
#   (Claude edits projects/reference/storyboard/storyboard.json: copy + narration)
bin/clonemotion validate reference
bin/clonemotion voice reference                       # optional
bin/clonemotion render reference --preview
bin/clonemotion render reference                      # -> projects/reference/render/9x16/reference_9x16.mp4
bin/clonemotion validate-video projects/reference/render/9x16/reference_9x16.mp4
bin/clonemotion compare reference                     # -> projects/reference/qa/9x16/compare.md
```

## Commands
| Command | What it does |
|---|---|
| `clonemotion doctor [--json]` | dependency check, exit 3 if a required one is missing |
| `clonemotion init <name>` | create `projects/<name>/` with a manifest |
| `clonemotion analyze <video> [--project N]` | full chain: scenes, transitions, elements, eases, text -> motion-spec.json + scenes.md (cached per stage) |
| `clonemotion status <project>` | stage table: done / stale / missing |
| `clonemotion inspect <project> [--scene S2]` | compact summary |
| `clonemotion validate <project>` | motion-spec, brand.json, storyboard.json: schemas + semantic checks |
| `clonemotion brand init <project> [--from DIR]` | write `brand/brand.json` (template, or copy a profile + assets) |
| `clonemotion brand validate <project>` | assets exist, text/bg contrast >= 4.5, font fallbacks |
| `clonemotion storyboard <project> [--aspect 16:9\|9:16\|1:1] [--duration-ms N]` | draft: reference scene -> template, timing/eases/directions, brand colours/fonts/assets/copy/narration |
| `clonemotion voice <project> [--voice ID] [--script FILE]` | optional: Kokoro narration per scene, word timings, scene durations aligned to it |
| `clonemotion generate <project> [--format 16x9\|9x16\|1x1]` | self-contained file:// scene pages under `scenes/<fmt>/` |
| `clonemotion render <project> [--preview] [--format F] [--scenes B1,B3] [--music FILE\|none] [--silent]` | parallel Chromium capture -> cached parts -> stream-copy join -> H.264 MP4, narration/music mixed at -16 LUFS |
| `clonemotion validate-video <mp4>` | ffprobe targets (size, fps, frames, duration), black / frozen frames, audio length + loudness |
| `clonemotion compare <project> [--format F] [--preview]` | reference vs output measured by the same analyzer: timing, Lab palette distance, transitions, easing -> compare.md + side-by-side sheet |
| `clonemotion fixture [--out DIR] [--json] [--force]` | synthetic 12 s reference + ground truth (tests) |

Every command takes `--json` (summary on stdout, logs on stderr) and `--force`, and is idempotent.
Exit codes: 0 ok, 1 error, 2 usage, 3 missing dependency.

## Docs
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): modules, data flow, cache keys, determinism
- [docs/PROGRESS.md](docs/PROGRESS.md): milestones
- [docs/REUSE.md](docs/REUSE.md): third-party reuse decisions
- [schemas/](schemas/): JSON Schemas with examples in `schemas/examples/`
- [templates/](templates/): kinetic-typography, logo-reveal, product-showcase, image-reveal, call-to-action,
  shape-animation, floating-elements, icon-animation, zoom-transition

## Tests
`python3 -m pytest -q`. Tests use only synthetic fixtures (and a tone generator instead of Kokoro);
`tests/test_acceptance.py` runs the skill's end-to-end chain. Never commit third-party video.

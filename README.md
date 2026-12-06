# CloneMotion

CLI agent that studies a reference 2D motion video and renders an **original** video in another brand's
identity. It works in three steps: reference MP4 → motion spec (JSON: timing, structure, easing, layout
ratios) → branded MP4 (1920x1080, 1080x1920 or 1080x1080 at 30 fps). There is no web app and no server.
Claude Code orchestrates, and deterministic Python/Node scripts analyse and render.

## Setup
```bash
python3 -m pip install -r requirements.txt
npm i && npm run vendor:gsap        # Playwright (pinned), TypeScript, vendored GSAP
npm run build:motion                # compile engine/motion + templates -> dist/
bin/clonemotion doctor              # prints the exact fix for anything missing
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
| `clonemotion storyboard <project> [--aspect 16:9\|9:16\|1:1]` | draft: reference scene -> template, timing/eases/directions, brand colours/fonts/assets/copy |
| `clonemotion generate <project> [--format 16x9\|9x16\|1x1]` | self-contained file:// scene pages under `scenes/<fmt>/` |
| `clonemotion render <project> [--preview] [--format F] [--scenes B1,B3]` | Chromium frame capture -> cached clips -> H.264 MP4 (+faststart, silent) |
| `clonemotion validate-video <mp4>` | ffprobe targets (size, fps, frames, duration), black / frozen frames |
| `clonemotion fixture [--out DIR] [--json] [--force]` | synthetic 12 s reference + ground truth (tests) |

Every command takes `--json` (summary on stdout, logs on stderr) and `--force`, and is idempotent.
Exit codes: 0 ok, 1 error, 2 usage, 3 missing dependency.

## Docs
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): modules, data flow, cache keys, determinism
- [docs/PROGRESS.md](docs/PROGRESS.md): milestones
- [docs/REUSE.md](docs/REUSE.md): third-party reuse decisions
- [schemas/](schemas/): JSON Schemas with examples in `schemas/examples/`
- [templates/](templates/): kinetic-typography, logo-reveal, product-showcase, image-reveal, call-to-action

## Tests
`python3 -m pytest -q`. Tests use only synthetic fixtures. Never commit third-party video.

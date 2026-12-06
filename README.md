# CloneMotion

![Reference (left) vs CloneMotion output (right): scene-cut markers and easing curves overlaid](docs/media/compare.gif)

<sub>`clonemotion compare demo --video`: the bundled synthetic reference (left) re-made for the invented Pebblewick
brand (right). Each output scene plays against the reference scene it took its timing from; ticks under each panel
are scene cuts, and the insets plot the fitted reference ease vs the ease measured on the output.</sub>

CLI agent that studies a reference 2D motion video and renders an **original** video in another brand's
identity. It works in three steps: reference MP4 → motion spec (JSON: timing, structure, easing, layout
ratios) → branded MP4 (1920x1080, 1080x1920 or 1080x1080 at 30 fps). There is no web app and no server.
Claude Code orchestrates, and deterministic Python/Node scripts analyse and render.

## Install
The repo is the CLI and the Claude Code skill. Clone it and run the quick start below, then pick one way to give
Claude Code the `clone-motion` skill:

```bash
# A) as a skill in any project (skills CLI; copies .claude/skills/clone-motion)
npx skills add Balajiig/CloneMotion
export CLONEMOTION_HOME=/path/to/CloneMotion        # where the skill finds bin/clonemotion
```
```text
# B) as a Claude Code plugin (skill + `clonemotion` on PATH), inside Claude Code
/plugin marketplace add Balajiig/CloneMotion
/plugin install clone-motion@clonemotion
```
Inside the clone itself the skill is already active (`.claude/skills/`). Outside it, projects go to
`$CM_PROJECTS` (the skill sets it to `./projects` of your working folder).

## Try it in under 2 minutes
```bash
bin/clonemotion demo                  # examples/reference.mp4 + examples/brands/pebblewick -> preview MP4 (no voice)
bin/clonemotion render demo           # final 1080x1920
bin/clonemotion compare demo --video  # report + split-screen projects/demo/qa/9x16/compare.mp4 / .gif
```
`examples/reference.mp4` is an original synthetic clip (`python3 examples/make_example.py --force` rebuilds it) and
Pebblewick is an invented brand; nothing third-party.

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
| `clonemotion compare <project> [--format F] [--preview] [--video]` | reference vs output measured by the same analyzer: timing, Lab palette distance, transitions, easing -> compare.md + side-by-side sheet; `--video`: 1080x1080 split-screen MP4 + GIF (<= 15 s) with cut markers and ease insets |
| `clonemotion demo [--project N]` | bundled example: analyse -> adapt -> preview render, under 2 minutes, no voice |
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

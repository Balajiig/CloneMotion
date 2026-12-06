# CloneMotion

**Learn the motion of a 2D video. Re-make it in your brand.**

![Reference (left) vs CloneMotion output (right): scene-cut markers and easing curves overlaid](docs/media/compare.gif)

<sub>`clonemotion compare demo --video`: the bundled synthetic reference (left) re-made for the invented Pebblewick
brand (right). Each output scene plays against the reference scene it took its timing from. Ticks under each panel
are scene cuts, and the insets plot the fitted reference ease against the ease measured on the output.</sub>

[![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue.svg)](LICENSE)<br>
<sub>MIT covers CloneMotion's own code only. GSAP (not MIT), FFmpeg, Chromium and the optional Kokoro voice stack
(which includes GPL parts) are installed separately under their own licences; see
[THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).</sub>

CloneMotion is a CLI agent. It studies a reference 2D motion video and renders an **original** video in another
brand's identity, in three steps: reference MP4 → motion spec (JSON: timing, structure, easing, layout ratios) →
branded MP4 (1920x1080, 1080x1920 or 1080x1080 at 30 fps). Only the motion carries over; logos, text and artwork
come from your brand. There is no web app and no server: Claude Code orchestrates, and deterministic Python/Node
scripts analyse and render, offline.

## Install

### Prerequisites
| Tool | Version | Used for |
|---|---|---|
| FFmpeg + ffprobe | any recent (tested with 4.4) | decoding, encoding, muxing, loudness |
| Python | 3.11+ (3.10 works) | analysis, rendering driver, CLI |
| Node.js + npm | 20+ | TypeScript build of the motion runtime, GSAP |
| git | any | cloning |

```bash
# Ubuntu / Debian (also inside WSL2)
sudo apt update && sudo apt install -y ffmpeg git python3 python3-venv python3-pip
curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash - && sudo apt install -y nodejs
python3 --version   # Ubuntu 24.04 ships 3.12; 22.04 ships 3.10 (supported; 3.11 via the deadsnakes PPA)

# macOS (Homebrew)
brew install ffmpeg python@3.11 node@20 git

# Windows: use WSL2, then follow the Ubuntu lines above inside it
wsl --install -d Ubuntu
```

### Get CloneMotion
```bash
git clone https://github.com/Balajiig/CloneMotion && cd CloneMotion
python3 -m venv .venv && . .venv/bin/activate          # optional, recommended
python3 -m pip install -r requirements.txt
python3 -m playwright install chromium
npm ci && npm run vendor:gsap && npm run build:motion  # TypeScript, GSAP (vendored locally, never committed), dist/
bin/clonemotion doctor                                 # every required row should say ok; otherwise see Troubleshooting
```
Optional voiceover (offline Kokoro): `bin/clonemotion doctor` prints the setup line, for example
`python3 -m pip install kokoro-onnx soundfile`, plus where to put the two model files (`kokoro-v1.0.onnx`,
`voices-v1.0.bin`): in `KOKORO_MODEL_DIR`. Without them, videos render silent.

### Add the skill to Claude Code
Inside the clone the `clone-motion` skill is already active (`.claude/skills/`). To use it from other folders,
pick one:
```bash
# A) as a skill (skills CLI; copies .claude/skills/clone-motion into your project)
npx skills add Balajiig/CloneMotion
export CLONEMOTION_HOME=/path/to/CloneMotion        # where the skill finds the CLI
```
```text
# B) as a Claude Code plugin (skill + `clonemotion` on PATH), typed inside Claude Code
/plugin marketplace add Balajiig/CloneMotion
/plugin install clone-motion@clonemotion
```
Outside the clone, projects go to `$CM_PROJECTS`; the skill sets it to `./projects` in your working folder.

### Which command form to use
**In a clone, run `bin/clonemotion`. With the plugin installed, run `clonemotion` (it is on PATH).** Both are the same
program. The examples below use `bin/clonemotion`; the command table uses the bare name.

## Try the demo
```bash
bin/clonemotion demo                  # examples/reference.mp4 + examples/brands/pebblewick -> preview MP4 (no voice)
bin/clonemotion render demo           # final 1080x1920
bin/clonemotion compare demo --video  # report + split-screen projects/demo/qa/9x16/compare.mp4 / .gif
```
`demo` takes **about 20-25 s** on the test machine (see [Performance](#performance)): 17.5 s from a fresh clone and
24 s in the dev checkout. That covers analysing the 10 s example clip (about 15 s), copying and validating the brand,
drafting and validating the storyboard, and a silent 480x854 / 15 fps preview render (about 9 s). It does not
include installing the prerequisites, `npm ci` or downloading Chromium. A second run is cached and takes under 1 s.

`examples/reference.mp4` is an original synthetic clip (`python3 examples/make_example.py --force` rebuilds it), and
Pebblewick is an invented brand. Nothing in the demo is third-party.

## Use it on your own video
Put a reference in `./input/` (gitignored) and a brand folder (`brand.json` + assets; see
`examples/brands/pebblewick/` for an invented example) somewhere local. Open Claude Code in this repo and ask:

> Analyse ./input/reference.mp4, adapt to the brand in ./brands/acme, 20s 9:16, add voiceover, render final

The `clone-motion` skill maps that to the command chain below. It writes the copy and narration, checks a preview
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
| `clonemotion doctor [--json]` | dependency check; exit 3 if a required dependency is missing |
| `clonemotion init <name>` | create `projects/<name>/` with a manifest |
| `clonemotion analyze <video> [--project N]` | full chain: scenes, transitions, elements, eases, text -> motion-spec.json + scenes.md (cached per stage) |
| `clonemotion status <project>` | stage table: done / stale / missing |
| `clonemotion beats <project>` | per-frame activity curve -> beats per scene (±1 frame): beats.md + one filmstrip per beat |
| `clonemotion sheet <project> --start MS --end MS [--fps N] [--crop x,y,w,h] [--tiles ≤12] \| --beat Sn.Bk` | one labelled filmstrip of a range (timestamps + frame numbers, ≤1600 px, cached) |
| `clonemotion inspect <project> [--scene S2]` | compact summary |
| `clonemotion validate <project>` | motion-spec, brand.json, storyboard.json: schemas + semantic checks |
| `clonemotion brand init <project> [--from DIR]` | write `brand/brand.json` (a template, or a copy of a profile + assets) |
| `clonemotion brand validate <project>` | assets exist, text/bg contrast >= 4.5, font fallbacks |
| `clonemotion storyboard <project> [--aspect 16:9\|9:16\|1:1] [--duration-ms N]` | draft: reference scene -> template, timing/eases/directions, brand colours/fonts/assets/copy/narration |
| `clonemotion voice <project> [--voice ID] [--script FILE]` | optional: Kokoro narration per scene, word timings, scene durations aligned to it |
| `clonemotion generate <project> [--format 16x9\|9x16\|1x1]` | self-contained file:// scene pages under `scenes/<fmt>/` |
| `clonemotion render <project> [--preview] [--format F] [--scenes B1,B3] [--music FILE\|none] [--silent]` | parallel Chromium capture -> cached parts -> stream-copy join -> H.264 MP4, narration/music mixed at -16 LUFS |
| `clonemotion validate-video <mp4>` | ffprobe targets (size, fps, frames, duration), black / frozen frames, audio length + loudness |
| `clonemotion compare <project> [--format F] [--preview] [--video]` | reference vs output, measured by the same analyzer: timing, Lab palette distance, transitions, easing -> compare.md + side-by-side sheet. `--video` adds a 1080x1080 split-screen MP4 + GIF (<= 15 s) with cut markers and ease insets |
| `clonemotion demo [--project N]` | bundled example: analyse -> adapt -> preview render, about 20-25 s, no voice |
| `clonemotion fixture [--out DIR] [--json] [--force]` | synthetic 12 s reference + ground truth (tests) |

Every command takes `--json` (summary on stdout, logs on stderr) and `--force`, and is idempotent.
Exit codes: 0 ok, 1 error, 2 usage, 3 missing dependency.

## Performance
Measured on the test machine: Intel Core i7-5600U laptop CPU (2 cores / 4 threads, 2015), 11 GB RAM, Linux Mint 21.3,
CPU only. Wall-clock times, H.264 output:

| Job | Resolution / fps | Clip length | Time |
|---|---|---|---|
| `analyze` (first run; cached after) | source 720x1280 | 10 s | ~15 s |
| `render --preview` | 480x854 / 15 fps | 9.7 s | ~9 s |
| `render --preview` | 480x854 / 15 fps | 20 s | ~13 s |
| `render` (final) | 1080x1920 / 30 fps | 9.6 s | ~44 s |
| `render` (final) | 1080x1920 / 30 fps | 20 s | 46-73 s |
| `compare --preview --video` (analyses the output too) | 1080x1080 / 30 fps | 9.7 s | ~59 s |

Only scenes whose inputs change are re-rendered, so edits after the first render are much faster. Rendering is
split across worker processes (one Chromium each), so a machine with more cores should be faster; that has not
been measured.

## Platforms
Tested on Linux only: Linux Mint 21.3 (Ubuntu 22.04 base) locally, and `ubuntu-22.04` in CI. macOS should work with
the Homebrew prerequisites but is untested. On Windows, use WSL2; native Windows is not supported because
`bin/clonemotion` is a bash script.

## Troubleshooting
`bin/clonemotion doctor` prints the exact fix for every failing row. The three failures seen most often:

| `doctor` row | Cause | Fix |
|---|---|---|
| `py:jsonschema`, `py:opencv-python-headless`, `py:numpy` missing | Python packages were not installed into the interpreter that runs the CLI (often a different python, or a venv that isn't active) | activate the venv, then `python3 -m pip install -r requirements.txt`; or set `CM_PYTHON=/path/to/python` |
| `gsap` missing, or `motion build (dist/)` fails | `npm ci` has not been run, or GSAP was never vendored | `npm ci && npm run vendor:gsap && npm run build:motion` |
| `chromium (launch)` fails | Chromium was not downloaded, or system libraries are missing (common on minimal Linux and WSL) | `python3 -m playwright install chromium`, then `sudo python3 -m playwright install-deps chromium` if it still won't launch |

`kokoro (voice)` showing `optional-missing` is not an error: videos render silent until voice is set up.

## Known limitations
- **2D, flat motion only.** The analyzer detects cuts, fades and other gradual transitions, element entries (move,
  slide, fade, scale) and fits GSAP eases. It does not handle 3D, camera moves, particles, or footage-heavy video.
- **Detector edge cases:** flashes, gradient backgrounds and overlapping elements can split or merge scenes. A
  strong in-scene wipe can be measured as an extra cut. The bundled demo's compare shows this: 4 planned scenes, 5
  measured.
- **Easing is only measured when an element moves on its own.** Beats that move together with a panel are
  reported as "not separable" (n/a), not as a match.
- **No OCR.** Text regions are located, not read. Copy always comes from the brand profile or from Claude.
- **Assumes constant frame rate.** Variable-frame-rate inputs are flagged in `meta.json` but analysed as CFR.
- **Voice is English-first and optional.** Kokoro word timings are proportional estimates (`inferred`) unless the
  model reports phoneme durations. The voice stack includes GPL components (see THIRD_PARTY_LICENSES.md).
- **Rendering is CPU-heavy** (see [Performance](#performance)).
- **Pinned browser:** Python Playwright 1.48 / Chromium 130 keeps frames deterministic. It predates the fix for
  GHSA-7mvr-c777-76hp (see SECURITY.md).
- **Fonts:** brand fonts must be installed locally or shipped as files in the brand folder. Missing fonts fall back
  to the listed fallbacks, which changes text metrics.
- **The installed skill is only the router.** It needs a CloneMotion checkout with its dependencies to run the CLI.

## Docs
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): modules, data flow, cache keys, determinism
- [docs/PROGRESS.md](docs/PROGRESS.md): milestones
- [docs/REUSE.md](docs/REUSE.md): third-party reuse decisions
- [schemas/](schemas/): JSON Schemas with examples in `schemas/examples/`
- [templates/](templates/): kinetic-typography, logo-reveal, product-showcase, image-reveal, call-to-action,
  shape-animation, floating-elements, icon-animation, zoom-transition
- [examples/](examples/): the demo's synthetic clip, its generator, and the invented Pebblewick brand

## Tests
`python3 -m pytest -q`. Tests use only synthetic fixtures (and a tone generator instead of Kokoro);
`tests/test_acceptance.py` runs the skill's end-to-end chain. Never commit third-party video.

## Licence
MIT, see [LICENSE](LICENSE). Third-party components are installed separately and keep their own licences; this
includes GSAP, which is **not** MIT and is never committed here. See
[THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md). Contributions: [CONTRIBUTING.md](CONTRIBUTING.md),
[CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md), [SECURITY.md](SECURITY.md).

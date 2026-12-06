# CloneMotion

CLI agent that studies a reference 2D motion video and renders an **original** video in another brand's
identity. It works in three steps: reference MP4 → motion spec (JSON: timing, structure, easing, layout
ratios) → branded MP4 (1920x1080, 1080x1920 or 1080x1080 at 30 fps). There is no web app and no server.
Claude Code orchestrates, and deterministic Python/Node scripts analyse and render.

## Setup
```bash
python3 -m pip install -r requirements.txt
npm i && npm run vendor:gsap        # Playwright (pinned) + vendored GSAP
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
| `clonemotion validate <project>` | motion-spec against the schema + semantic checks |
| `clonemotion fixture [--out DIR] [--json] [--force]` | synthetic 12 s reference + ground truth (tests) |

Every command takes `--json` (summary on stdout, logs on stderr) and `--force`, and is idempotent.
Exit codes: 0 ok, 1 error, 2 usage, 3 missing dependency.

## Docs
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): modules, data flow, cache keys, determinism
- [docs/PROGRESS.md](docs/PROGRESS.md): milestones
- [docs/REUSE.md](docs/REUSE.md): third-party reuse decisions
- [schemas/](schemas/): JSON Schemas with examples in `schemas/examples/`

## Tests
`python3 -m pytest -q`. Tests use only synthetic fixtures. Never commit third-party video.

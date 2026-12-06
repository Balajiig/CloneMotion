# Contributing to CloneMotion

Thanks for helping. CloneMotion is a CLI plus a Claude Code skill. There is no web app, server or database, and
pull requests that add one will be closed. Read [CLAUDE.md](CLAUDE.md) first: its hard rules (evidence labels,
originality, determinism, CLI contract, token discipline) apply to every change.

## Setup (Linux; macOS should work but is untested)
```bash
sudo apt install ffmpeg fonts-dejavu-core           # ffmpeg/ffprobe are called as external programs
python3 -m pip install -r requirements.txt          # Python 3.11+ recommended, 3.10 works
python3 -m playwright install chromium
npm ci                                              # Node 20+: TypeScript + GSAP
npm run vendor:gsap && npm run build:motion         # engine/vendor/gsap.min.js (gitignored) + dist/
bin/clonemotion doctor                              # every required row must say ok
bin/clonemotion demo                                # bundled example, about 30 s
```
Voice is optional; see the README for Kokoro. Without it the voice tests use a tone generator.

## Run the tests
```bash
python3 -m pytest -q                       # full suite, about 7 min (renders real video)
python3 -m pytest -q tests/test_cli.py     # one file
npm run build:motion                       # type-check + compile the TypeScript runtime and templates
```
Tests that need GSAP, dist/ or Playwright skip (with the fix line) when those are missing. Kokoro tests skip unless
Kokoro is set up. CI runs the same commands (see `.github/workflows/ci.yml`).

Test rules:
- Only synthetic fixtures: `tests/fixtures/make_reference.py`, `examples/make_example.py`, invented brands. **Never
  commit third-party video, logos or fonts.**
- Rendering must stay deterministic: same input, identical frame hashes. New randomness goes through the seeded PRNG
  (`ctx.rng`), never `Math.random` or `Date.now`.

## Add a template
A template is one folder in `templates/<id>/`, picked up automatically by `generate` and the storyboard drafter.
1. `template.json`: `id`, `version`, `title`, `copy` fields (with `max` lengths), `assets`, and `beats`. Each beat
   has `type`, `t` and `dur` as fractions of the scene, `ease`, optional `dir`, and optional `from` (which reference
   element role it takes timing from). Bump `version` whenever output changes, because it is part of the render
   cache key.
2. `template.html` + `template.css`: markup using brand CSS variables only (no hard-coded colours, fonts or images),
   laid out for 16:9, 9:16 and 1:1.
3. `template.ts`: `export function build(config, tl, ctx)` adds tweens to the paused timeline. Use `enter()` from
   `engine/motion/src/motion.ts` and `ctx.beat(name)` so storyboard timing and eases apply. No real-time playback.
4. If the drafter should choose it automatically, add a rule in `engine/storyboard.py` (`pick_template`) with a
   one-line reason. The reason ends up in the storyboard as `inferred`.
5. Add the id to `TEMPLATES` in `tests/test_motion.py`. The parametrised tests check the interface, all three
   formats and determinism. Then run `npm run build:motion && python3 -m pytest -q tests/test_motion.py`.
6. List it in README.md and in the SKILL.md capabilities line.

## Pull requests
- One focused change per PR, with tests. Keep `--json` output, exit codes (0/1/2/3) and idempotency intact.
- SKILL.md stays at 120 lines or fewer and each workflow at 80 or fewer (a test checks the router).
- Fill in the PR template checklist. Be honest about what you measured and what you assumed.

By contributing you agree that your contribution is licensed under the MIT licence and that you will follow the
[Code of Conduct](CODE_OF_CONDUCT.md).

## What and why
<!-- One focused change. Link the issue if there is one. -->

## How it was tested
<!-- Commands you ran and their results; paste failures, not just "tests pass". -->

## Checklist
- [ ] `python3 -m pytest -q` passes (or I listed which tests skipped and why)
- [ ] `npm run build:motion` passes if TypeScript or templates changed
- [ ] Every command still takes `--json`, is idempotent, and keeps exit codes 0/1/2/3
- [ ] New spec values carry `src` (measured / inferred / assumed) and `conf`
- [ ] Rendering stays deterministic (seeded PRNG, `__cm.seek`, no wall clock)
- [ ] Only synthetic fixtures or invented brands; no third-party video, logos or fonts
- [ ] Docs updated (README, SKILL.md <= 120 lines, workflow <= 80 lines, docs/PROGRESS.md for milestones)

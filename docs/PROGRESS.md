# Progress

## M0 - Foundations (no features)

Plan
1. Environment check (CLI tools, Python libs, Playwright + Chromium launch, Kokoro optional).
2. Look for Reanimate / BeatReel locally (no web); record licences + decisions in docs/REUSE.md.
3. docs/ARCHITECTURE.md (<=150 lines).
4. JSON Schemas (motion-spec, brand-profile, storyboard, manifest) + one tiny valid example each.
5. Repo skeleton: package.json, requirements.txt, .env.example, .gitignore, README.md,
   bin/clonemotion (dispatcher) with `doctor`, tests/fixtures/make_reference.py (12 s synthetic reference).
6. GSAP: copy into engine/vendor/ if present in node_modules, else print the install command.
7. Run doctor + fixture generator + tests, commit.

Status: done (see "M0 result" below).

### M0 result
- Environment: node 20.20, npm 10.8, python 3.10.12 (3.11+ asked for; the only 3.11 on the box is a bare
  3.11.0rc1 with no libs, so 3.10 is used and the code avoids 3.11-only features), ffmpeg/ffprobe 4.4.2,
  git 2.34, OpenCV 5.0, NumPy 2.2, pytest 8.4, Python Playwright 1.48 (Chromium 130 launches).
- Missing: jsonschema (python), Node playwright + gsap (no `npm i` yet), kokoro-onnx (optional voice).
  `clonemotion doctor` prints the exact install command for each and exits 3 until they are installed.
- Reanimate and BeatReel exist locally, both MIT. Nothing copied in M0; see docs/REUSE.md.
- GSAP not in node_modules: run `npm i && npm run vendor:gsap`.
- Fixture: tests/fixtures/make_reference.py -> tests/fixtures/out/reference.mp4 + reference.truth.json.
- Tests: tests/test_fixture.py, tests/test_cli.py, tests/test_schemas.py (skips until jsonschema is installed).

## M1 - Project + analyzer basics

Plan
1. `engine/` becomes a Python package. `engine/cli.py` holds the subcommands `init`, `analyze`, `status` and
   `inspect`, and `bin/clonemotion` routes to it. Shared helpers (emit, errors, atomic writes, vkey) go in
   `engine/common.py`. Projects live under `$CM_PROJECTS` (default `projects/`).
2. `init <name>`: creates the project dirs + manifest.json (manifest/1). Idempotent; `--force` resets stages.
3. `analyze <video> [--project]`: hard-links or copies the video into input/, then runs the cached stages:
   - metadata: ffprobe -> cache/<vkey>/probe.json
   - frames: samples at min(fps, 8) on exact source frame indices, 320 px wide (npz in cache).
     Coarse segments come from inter-sample diff; scene detection proper is M2. One representative JPEG
     (<=960 px) per segment, plus analysis/meta.json.
   - sheets: 4x3 tiles, <=1600 px, timestamp on every tile, <=3 overview sheets
   - colors: k-means k=5 in Lab on 64 px thumbnails per sample, and a global palette -> analysis/palette.json
   - Stage key = sha1(prev key + params + analyzer version). A stage is skipped when the manifest key
     matches and its outputs exist.
4. `status`: stage table (done/stale/missing) recomputed from the live input hash and current params.
5. `inspect [--scene Sn] [--json]`: compact summary.
6. Skill: .claude/skills/clone-motion/SKILL.md (router) + workflows/analyze.md.
7. Tests: metadata, sampling schedule, sheet layout, cache hit (no recompute), idempotency, missing-file exits.

Status: done.

### M1 result
- Fixture run: 96 samples at 8 fps. 4 segments: S1 0-3000, S2 3000-6017 (cut), S3 6017-9000 (gradual,
  span 5767-6267), S4 9000-12000 (cut). The cuts match the truth exactly; the fade boundary is within one
  sample of 6000 ms. Palette recovers all 4 backgrounds within ~5 RGB levels.
- Timing: first analyze 4.8 s. Second run is a cache hit in 0.36 s (`computed: []`, no file rewritten).
  `--force` gives byte-identical meta.json and palette.json.
- Segment threshold 10 is set from measured diffs: object motion <=4, fade steps 19-26, cuts 50-100.
- Tests: 46 pass with jsonschema; without it 39 pass and the schema module is skipped.
- Known limits: CFR assumed (meta reports `vfr`). Segments are sample-level (+-125 ms) and are not scene
  detection. Sheets show <=36 evenly spaced samples, so per-scene detail sheets come in M2.

## Next
M2 - Scene detection (cuts + fades with ms boundaries vs fixture truth), motion tracks, ease fitting,
analysis/summary.md.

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

## Next
M1 - Analyzer: metadata + cache key, frames, contact sheets, scene detection (validated on the fixture's
known cuts at 3000 / 6000 (fade) / 9000 ms).

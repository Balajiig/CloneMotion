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

## M2 - Reverse-engineering: scenes, transitions, elements, easing, text, spec

Plan
1. Stage chain: metadata -> frames -> scenes -> {sheets, colors, motion, text} -> spec. Each stage is
   cached by key. Sheets now label tiles with detected scene ids. Rep frames move to the scenes stage
   (one "rest" frame per scene), and M1's coarse segments are removed.
2. scenes.py: coarse score on the 8 fps samples (160 px): colour abs-diff + colour-histogram distance, with
   adaptive threshold median + k*MAD (floor). Each candidate is refined at native fps inside +-0.5 s:
   abs-diff extent -> cut (<=2 frames) or gradual. Min scene length 0.4 s. Transition typing uses a
   2-parameter blend fit (fade/dip), Farneback flow coherence (slide dir) and radial flow (zoom in/out),
   then an A/B binary-pixel test with a moving front (wipe dir), else other. Fades also get an ease fit.
3. easing.py: GSAP models (linear, power1-3 in/out/inOut, sine, expo, back) with cubic-bezier. Grid
   search over t0/dur plus closed-form least squares of the free endpoint; RMSE relative to the observed range.
4. elements.py: per scene at 12 fps (480 px): modal border colour = bg; |frame-bg| mask -> close/open ->
   connected components; nearest-neighbour tracking with merge/occlusion gaps and edge-clipping
   correction. Entry/exit = first/last motion (move/slide + dir) or opacity change (fade); path only for movers.
5. text.py: morphological gradient + Otsu + horizontal close -> CC filtered by edge density/transitions.
   Gives size_norm and align; content/role/layer come from Claude via analysis/annotations.json (inferred).
6. spec.py: motion-spec.json (compact) + analysis/scenes.md. `clonemotion validate <project>` checks the
   schema plus semantics (exit 1 invalid, exit 3 if jsonschema is missing).
7. Tests vs fixture truth: cuts +-1 frame, fade typed as fade, ease families, spec validates, corrupt
   spec fails. Plus synthetic slide/wipe/zoom unit tests for transition typing.

Status: done.

### M2 result (fixture)
- Scenes: cuts at 3000/9000 ms (frames 90/270, exact). Fade at 6000 ms, 500 ms, ease linear (err 0.006).
- Elements: 8/8 found, backgrounds within ~5 RGB levels. Entries:
  S1 dot move right 500+2000 power2.inOut (exact). S4 dot identical, tracked through its overlap with the title.
  S4 title fade 9291+625 linear (truth 9300+600).
  S2 square slide down 3300+967 power1.out and S3 bar slide left 6533+967 power2.out (truth 3300+1200,
  6500+1000, power2.out). Off-frame starts can't be observed, so they are assumed to be just outside the
  frame and the timing is marked inferred.
- Text: 4/4 titles found by morphological gradient; glyph height within 0.02 of truth.
- Spec: 18 KB compact, `validate` OK. The analyze run took 8 s; annotating rebuilds only `spec`.
- Tests: 70 pass with jsonschema; without it 61 pass + schema tests skip.
- Deviations from the brief:
  - Scene scores use colour, not gray, abs-diff and histograms: the fixture's S2->S3 fade is near
    isoluminant (gray 143->121), so gray would miss it.
  - Phase correlation backs up Farneback for large slide shifts (>~15 px/frame at 160 px).
  - Fixture truth now records the text ink box: getTextSize metrics differ on OpenCV 5.
- Known limits:
  - Duration of off-frame slides (shape ambiguity, labelled inferred).
  - Gradient/textured backgrounds weaken the modal-border bg + diff mask.
  - Exit motions are only fitted when the element is still between entry and exit.
  - Scale/rotate entries are not detected yet; effects[] is empty.

## M3 - Brand profile, mapping, motion templates, storyboard

Plan
1. `brand init <project> [--from DIR]` writes brand/brand.json (template, or a copy of DIR's profile + assets).
   `brand validate <project>`: schema, assets exist under brand/, text/background contrast >= 4.5 (WCAG),
   every font has fallbacks and resolves (local file or installed family, else warning).
   Sample invented brand in tests/fixtures/brand/ (own SVG logo/product/images, system fonts).
2. engine/brand.py mapping: reference roles from the spec (bg per scene; primary/accent/text from the palette)
   -> brand colours by chroma/luminance rank. The text colour is the brand colour with the best contrast
   (>= 4.5 or warning). font_class -> brand font role (display/sans headline -> heading, body/serif -> body,
   mono -> mono). Asset slots (logo/product/image) are filled only from the profile; reference pixels are
   never referenced (the page loader serves only engine/, templates/, dist/, vendor and brand/).
3. engine/motion/src (TS): types.ts (SceneConfig {id, duration_ms, params}, Ctx, SceneModule.build(config,
   tl, ctx) -> tl), prng.ts (mulberry32), runtime.ts (reads window.__CM_CONFIG__, sizes the stage, loads the
   template HTML/CSS, sets brand CSS vars/fonts/assets, waits for fonts.ready + image decode, builds one paused
   timeline, exposes window.__cm = {ready, duration_ms, seek(tMs), snapshot()}). engine/motion/page.html + base.css.
   Compiled by tsc into dist/ (gitignored): `npm run build:motion`.
4. Five templates in templates/<id>/{template.html, template.css, template.ts, template.json}: kinetic-typography,
   logo-reveal, product-showcase, image-reveal (split screen), call-to-action. template.json declares copy
   slots (+ max length), asset slots and beats (defaults as fractions of the duration). Layout uses container
   units (cqw/cqh/cqmin) on a size container, plus per-aspect rules for 16:9, 9:16 and 1:1.
5. `storyboard <project> [--aspect]`: deterministic draft (storyboard/draft.json + draft.md). It picks a
   template per reference scene (roles + motion heuristics, last scene -> CTA) and copies duration,
   transition, entry eases/directions/offsets into beats, brand colours/fonts/assets into params and brand
   messaging into copy. It writes storyboard.json only if absent (or with --force); Claude edits that file
   (workflows/storyboard.md). `validate` also checks brand.json + storyboard.json (schema, template exists,
   params schema, copy slots/lengths, contrast, copy never equals reference text).
6. Tests: schemas (brand, storyboard, template params), colour mapping, contrast, brand validate (good/bad),
   storyboard draft on the fixture, and per-template seek determinism in Chromium for all 3 aspects (same t
   twice / after other seeks / across reloads = same DOM style snapshot; slots inside the frame).

Status: done.

### M3 result
- Sample brand "Fernhollow" (invented; own SVG mark, product, images; DejaVu system fonts): `brand validate` OK,
  text/bg contrast 15.37. Negative cases tested: low contrast, missing asset, SVG with external ref, path
  escaping brand/, empty fallbacks.
- Fixture storyboard: S1->kinetic-typography, S2->product-showcase (square slides down: power1.out +300 ms,
  measured beat), S3->image-reveal (bar enters left: the wipe takes its timing and direction), S4->call-to-action
  (title fade +291/625 ms linear). Scene bgs navy/orange/teal/indigo -> brand dark green/amber/cream/green;
  text contrast 5.7-15.4. `validate` checks spec + brand + storyboard: all valid.
- Templates: deterministic in Chromium for 5 templates x 3 aspects. The same t gives the same style snapshot
  twice, after seeking to the end, and across page loads. With max-length copy every slot stays in frame
  (bounded copy boxes shrink in fixed steps via [data-fit]).
- Tests: 111 pass with jsonschema + GSAP + tsc. Without them: 74 pass, 30 skip (each with its install command).
- Deviations / notes:
  - dist/ (tsc output) is generated, not committed: `npm i && npm run build:motion` (typescript devDependency).
    This session compiled with a local tsc from another project via CM_TSC and tested with a local GSAP 3.15.1
    via CM_GSAP. Nothing was copied into the repo; engine/vendor/ is still empty until `npm run vendor:gsap`.
  - The test host uses Python Playwright request routing (Node playwright is not installed yet). It serves only
    engine/motion, dist/, templates/*/template.{html,css,json}, vendor GSAP and brand/; anything else is a 404.
  - templates/typography/ became templates/kinetic-typography/; templates/image-reveal/ was added (not in the
    CLAUDE.md family list). templates/transitions/ is left for M4.
  - transition_in is carried in params but not rendered: scene-to-scene transitions belong to composition (M4).
  - Draft copy is placeholder brand messaging; Claude writes the final copy (workflows/storyboard.md).
- Known limits: template choice is heuristic (roles + mover geometry). Exits are not mapped (scenes end on
  their hold). kinetic-typography has no bounded copy box, so very long headlines in 9:16 rely on wrapping.
  docs/ARCHITECTURE.md was not updated (outside this milestone's read list).

## Next
M4 - Animate + preview: compose storyboard scenes on one timeline with transitions (templates/transitions),
per-scene render key, Node Playwright frame capture -> 480p/15 fps preview MP4 + preview contact sheet.

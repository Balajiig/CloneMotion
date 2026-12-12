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

## M4 - Generate, render, concat, validate-video

Plan
1. Runtime: one page can hold the scene plus an "under" layer (the previous scene, seeked to its tail) and a
   transition timeline (fade, wipe, slide, push, zoom, mask) = the transition is rendered as an overlapped
   timeline inside the incoming scene. `dissolve` / `other` (no deterministic CSS equivalent) fall back to
   ffmpeg xfade at concat. Optional stage scale for previews (layout stays native, pixels scale).
2. `generate <project> [--format]`: storyboard (validated) -> scenes/<fmt>/<B>/scene.json + index.html. The page
   is self-contained for file:// (no server, no fetch, no ES modules): inline CSS, inline GSAP, one classic
   script bundled from the compiled TS (core + the templates it uses), brand assets by relative URL, font
   files as data URLs. dist/ is rebuilt automatically when stale and tsc exists.
3. Timeline plan in frames: start_k = start_k-1 + dur_k-1 - overlap_k. Clip k = its frames until the next
   in-page transition starts. Render key per clip = sha1(scene + under scene/offset + transition + template
   files + runtime bundle + GSAP + brand.json + referenced asset bytes + format/fps/preview + version).
4. `render <project> [--preview] [--format 16x9|9x16|1x1] [--scenes B1,B3|S1,S3] [--force]`: Python Playwright
   Chromium (Node playwright is not installed), one page per clip, viewport = output size, seek(t) ->
   screenshot (PNG final / JPEG q90 preview) -> ffmpeg image2pipe. Process pool of 2-4 workers (CPU count).
   Final 30 fps native libx264 yuv420p crf 18; preview 480p 15 fps. Clips cached by key under
   render/<fmt>[-preview]/clips/. Concat: demuxer copy (cuts/in-page) or filter graph when xfade is needed;
   +faststart; no audio stream. Sidecar <out>.json with the targets.
5. `validate-video <mp4>`: ffprobe codec/pix_fmt/size/fps/duration (+-1 frame)/frame count (from the
   sidecar or flags), faststart, audio presence, blackdetect + freezedetect (freeze = warning for holds, error
   when the whole video is stuck).
6. `storyboard --duration-ms N`: stretch scene holds to a target total (beats keep their reference timing).
7. Tests: frame N hashed twice (fresh pages) identical, cache skip, partial re-render touches only the edited
   scene, xfade path frame count, 16x9/9x16/1x1 previews valid, validate-video negatives (black, frozen,
   wrong duration).
8. Deliver: fixture reference + sample brand -> 20 s 9:16 final MP4, validate-video report.

Status: done.

### M4 result
- Deliverable: projects/fixture-demo/render/9x16/fixture-demo_9x16.mp4 (gitignored). Storyboard: draft --aspect
  9:16 --duration-ms 20000, copy written by Claude from the brand messaging. Scenes: B1 kinetic, B2 product, B3
  image-reveal (500 ms linear fade in-page over B2), B4 CTA. validate-video: valid, h264 yuv420p 1080x1920,
  600 frames, 20003 ms (target 20000, within 1 frame), audio none, faststart, no black frames, no freezes.
- Timing: final render 79-95 s (2 workers on 4 CPUs, ~0.25 s per 1080x1920 frame per worker); preview 14 s;
  unchanged rerun 0.3 s (all clips cached, no concat).
- Determinism: 200 sampled 1080x1920 frames hash identically across 3 concurrent runs. This needed 2D-only
  transforms (gsap force3D off), no will-change, and deterministic Chromium flags (no GPU, no checker imaging, no
  partial raster, all compositor stages before draw). Before that, one frame differed under load.
- Tests: 125 pass with jsonschema + GSAP + tsc. Without them: 79 pass, 39 skip with install hints.
- Fixes found while building: an async function returning a GSAP timeline hangs (timelines are thenables), so
  return {tl}. ffmpeg `fps=` in the xfade graph padded one frame, so it was removed.
- Deviations / notes:
  - The renderer is Python (engine/render.py, Python Playwright), not TS: Node playwright is still not installed.
    The capture loop is the same: seek -> screenshot -> image2pipe.
  - Pages use file:// with no ES modules or fetch: the compiled TS is concatenated into one classic script
    (imports/exports stripped, one closure per template). The test host (tests/motion_host.py) still uses modules.
  - In-page transitions mount the previous scene as an under layer, so editing scene N re-renders N+1 when N+1
    fades in over N (correct by render key, documented in workflows/render.md).
  - New `params.ambient` (drafts write 0.03): slow scene drift so stretched holds do not freeze. Without it the
    20 s cut had 2.3-3.5 s frozen holds (warnings).
  - Preview scales the stage (layout stays native) to 854x480 / 480x854 / 480x480.
  - CM_GSAP / CM_TSC point at local copies outside the repo for this session; `npm i && npm run vendor:gsap &&
    npm run build:motion` is still required on a fresh checkout.
- Known limits: the per-frame screenshot cost dominates (a CDP screencast or beginFrame capture would be faster).
  xfade re-encodes the whole video once. Exits are still not animated. No audio yet.

## M5 - Voice, audio mix, QA compare, more templates, speed, end-to-end

Plan
1. `voice <project> [--voice id] [--script file] [--force]` (optional; nothing else depends on it). Text = each
   scene's `narration.text` (drafts write one from the copy; `--script` = JSON {"B1": "..."} or `B1: ...` lines,
   written into storyboard.json). Kokoro (kokoro-onnx) runs in a subprocess: `CM_VOICE_PYTHON` (default this
   python) + engine/voice/kokoro_worker.py, model from KOKORO_MODEL_DIR (alias CM_KOKORO_DIR). Missing model or
   package -> exact setup steps, exit 3; renders stay silent. `CM_TTS_CMD` swaps the synthesizer (same JSON
   protocol; tests use a tone generator). Per segment: audio/voice/<B>.<key>.wav cached by sha1(text, voice,
   speed, model key), duration (measured), word timings (from phoneme durations if the model exports them,
   else proportional to characters, `inferred`). Summary in audio/voice.json.
2. Alignment (part of `voice`): narration k starts at scene k's start; scene k needs
   narration + 300 ms pad + the next scene's in-page overlap. duration = max(visual, need), where visual = the
   pre-alignment duration (kept in `visual_ms`). If the storyboard has `target_ms` (written by
   `storyboard --duration-ms`) the extra time is taken back from scenes with spare hold. Only changed scenes get
   new pages, so only their clips (and an in-page successor) re-render.
3. Audio (in `render`): narration placed on a sample-exact track (numpy), two-pass loudnorm to -16 LUFS / -1.5
   dBTP; optional bed (`render --music <file>` copies it to audio/music.*) looped/trimmed, -20 dB under voice,
   sidechaincompress ducking keyed by the narration, fades; AAC 48 kHz muxed with `-c:v copy`. `--silent`
   forces no audio. Mix cached by key. validate-video: audio stream vs sidecar, audio length within 2 frames,
   integrated loudness within +-2 LU of target; video duration from the video stream.
4. `compare <project> [--format] [--preview]`: the analyzer stages run on the rendered MP4 (qa/<fmt>/, cached by
   video key), so reference and output are measured by the same code. Metrics: scene count, per-scene timing
   (ms delta and share-of-total delta), Lab Delta E (output vs planned brand colour, and vs reference for
   originality/lightness structure), transition type per boundary (ref / planned / measured), easing family per
   beat that came from a reference element. Each row is match / similar / differs; compare.md lists what
   matched and what is only similar. Side-by-side contact sheet (ref | out per scene, labels burned, <=1600 px).
5. Templates: shape-animation, floating-elements, icon-animation (built-in original line icons), zoom-transition;
   draft mapping rules for them; same interface, all formats, determinism tests.
6. Speed: CDP captureScreenshot with optimizeForSpeed (same pixels, 155 -> 73 ms per 1080x1920 frame here), one
   browser per worker process, long clips split into frame-range parts so workers stay busy, xfade boundaries
   rendered as separate short parts so the final concat is always a stream copy (unchanged scenes are never
   re-encoded), font data URLs memoised.
7. End-to-end: SKILL.md route for "analyse X, adapt to brand, N s aspect, voiceover, render final" with the
   exact command chain; tests/test_acceptance.py runs that chain as written in the skill (fixture reference +
   brand + tone TTS) and validates the MP4 with audio. Then a live run here with Kokoro. README quick start.

Status: done.

### M5 result
- Live run of the acceptance request on a real 9:16 reference (local `input/`, gitignored, not committed) with
  the invented Fernhollow brand: analyze 4 scenes; Kokoro af_heart narration (17 s; segments 2.75 / 2.65 / 2.97 /
  2.92 s, all fit, nothing retimed, 20.000 s total); preview 13 s; final 73 s. validate-video: valid, h264
  yuv420p 1080x1920, 600 frames, 20002 ms, AAC 20000 ms, -16.1 LUFS, faststart. compare (56 s): matched scene
  count 4/4, render timing 4/4, transition types vs reference 3/3 and as planned 3/3, easing 3/3 (1 not
  measurable), backgrounds vs brand 4/4, lightness 4/4; only similar: per-scene timing share (retimed to 20 s on
  purpose); differs on purpose: palette mean dE 29.4 from the reference (92% of pixels on brand).
- Fixture demo with Kokoro + synthetic bed: valid, -14.6 LUFS (within +-2 LU), audio 20000 ms.
- Tests: 168 passed (6 min 35 s). Without optional deps (no dist/, no GSAP/tsc/kokoro env): 96 passed,
  65 skipped, 0 failed. Acceptance test alone 2 min 22 s.
- Speed: final 9:16 renders 46-69 s vs 79-95 s in M4 on a CPU-saturated machine; x264 medium (crf 18) is
  ~40 CPU-s and kept. Parts are fixed 90-frame chunks keyed from the clip key (independent of worker count).

Deviations / notes
- Kokoro runs under `CM_VOICE_PYTHON` (any venv with kokoro-onnx 0.6.1, MIT, runtime dependency only; nothing
  copied). The local model exports no phoneme durations, so word timings are proportional and `inferred`;
  the measured path is covered by the fake synthesizer.
- Music bed is normalised to -30 LUFS (instead of "-20 dB under voice") then ducked; mix needs `apad` + `-t`
  so audio length equals video length.
- compare grades a measured transition with conf < 0.5, or an ease of a different type group/direction, as n/a
  ("not separable") rather than "differs"; boundaries are matched at the overlap midpoint.
- doctor now checks Python Playwright + Chromium (the renderer is Python since M4) and accepts CM_GSAP / CM_TSC.
- Empty templates/transitions/ removed (transitions live in the runtime + zoom-transition template).

## M6 - Distribution (no new core features)

Plan
1. Install paths: `.claude-plugin/plugin.json` (skills -> ./.claude/skills/clone-motion) + `.claude-plugin/marketplace.json`
   (one plugin, source ./), so `npx skills add <owner>/CloneMotion` and `/plugin marketplace add` both find the
   skill. SKILL.md gains one setup line: an installed skill runs the CLI from a CloneMotion checkout
   (`$CLONEMOTION_HOME`, or `$CLAUDE_PLUGIN_ROOT` for the plugin). README documents both. Verified on a clean
   `git clone` of the commit: `npx skills add <clone>` (local path), `claude plugin validate`.
2. examples/: `make_example.py` (original synthetic 9:16 clip, 10 s, 4 scenes, shapes + invented words; deterministic)
   with the generated `reference.mp4` committed, and `brands/tidewell/` (invented brand: brand.json + SVG assets).
   `clonemotion demo [--project N]`: analyze -> brand init/validate -> storyboard 9:16 -> validate -> preview
   render (silent), per-step timings in --json; target < 2 min on this machine.
3. `clonemotion compare <p> --video`: after the normal compare, writes qa/<fmt>/compare.mp4: 1080x1080, <= 15 s
   (sped up when the output is longer), reference left / output right, mapped scene by scene (output scene k at
   fraction f shows reference scene k at the same fraction), a timeline under each panel with scene-cut markers
   (type labelled, playhead), a boundary flash label, and an easing inset per panel (reference fitted ease vs
   measured output ease for the active beat, dot at the current progress). Also compare.gif (540 px, 12 fps).
4. README hero = docs/media/compare.gif from the example project. Tests: manifests, example brand + clip,
   demo timing, compare video size/duration. Commit, no push.

Status: done.

### M6 result
- Clean clone (`git clone` of the commit into a scratch folder, a separate empty consumer repo):
  `npx skills add <clone> -a claude-code -y --copy` (skills 1.5.18, telemetry off) found `clone-motion` via
  plugin.json and installed SKILL.md + all 8 workflows into `.claude/skills/`. `claude plugin validate` passes for
  the plugin (skill `clone-motion:clone-motion`, `clonemotion` on PATH) and the marketplace. `demo` run from the
  consumer folder via `$CLONEMOTION_HOME/bin/clonemotion` with `CM_PROJECTS=$PWD/projects`: 17.5 s cold.
- demo here: 24 s cold (analyze 15 s, preview 9 s), < 1 s cached. Final render of the demo 44 s.
- compare --video on the demo final: 288 frames 1080x1080 (9.6 s, no speed-up needed), GIF 1.1 MB -> README hero.
  The demo compare is honest about its limits: an in-scene wipe is measured as an extra cut (scene count 4 vs 5,
  one transition "differs"); easing 1/1 match, 3 beats not separable.
- Tests: 174 passed, 1 skipped (Kokoro-only) in 6 min 51 s; tests/test_distribution.py adds 7.

Deviations / notes
- `/plugin marketplace add` + `/plugin install` were validated with `claude plugin validate`, not installed into
  this machine's Claude config. `npx skills add Balajiig/CloneMotion` (GitHub) needs the push; verified with the
  local clone path, which takes the same discovery path.
- An installed skill still needs a CloneMotion checkout with its deps (the skill is the router, the CLI does the
  work); SKILL.md says how to find it (`CLONEMOTION_HOME`, `CLAUDE_PLUGIN_ROOT`, or PATH for the plugin).
- examples/make_example.py reuses the fixture generator's drawing/encoder with its own scene table; the 87 KB clip is
  committed so the demo needs no generation step. The clean clone used CM_GSAP / CM_TSC (no network for `npm i`).

## Phase 3 - Reference deep-dive (input/reference.mp4, project `reference`)
Plan (no brand work yet):
1. Use venv Python (`CM_PYTHON=venv/bin/python`, jsonschema already there); run `validate` on motion-spec.json.
2. `scripts/beats.py`: frame-by-frame diff curves (whole frame, content area, caption band) at analysis res,
   activity bursts -> sub-beat boundaries inside S1/S3 (measured, frame-exact), dense contact sheets around each
   boundary and each scene cut (timestamps + frame numbers burned in, <=1600 px, full-res crops for detail).
3. Transitions: per-band horizontal shift (phase correlation) before/during/after each cut -> push vs window slide.
4. Caption pill: no transcription tool installed (faster-whisper weights cached, package absent; not installed
   unasked) -> caption-band change events from frames, cross-checked against an audio RMS envelope (ffmpeg).
5. `projects/reference-analysis/motion-analysis.md` + symlink to `projects/reference/analysis` (no duplicate).

### Phase 3 result
- `validate reference`: ok, 6 scenes, 0 errors, 0 warnings. jsonschema 4.26.0 was already in `venv/`; the dispatcher
  uses system python3 unless `CM_PYTHON=venv/bin/python` (doctor then passes; only Kokoro optional-missing).
- `scripts/beats.py` (new): `measure` (one pass, 1713 frames in 21 s on the T450s) and `sheet` (exact frames, burned
  timestamps + frame numbers). S1 -> 4 sub-beats (cuts f193, f206, f246, f424/431), S3 -> 4 (f703, f833, f946),
  S4 -> 2 (f1212). All 5 analyzer "slide left" cuts are blur-dissolves with a power3.in leftward drift of the
  outgoing stack (-135..-160 px, 300 ms) and an expo.out window fly-in; caption band |dx| < 1 px, so no push.
- Captions: 172 onsets (58 phrase, 114 word) from caption-band diffs; 22/23 hand-checked onsets within the 3-frame
  sampling step, 0 false positives. Audio spectral-flux onsets do not resolve words (42% vs 32% chance within
  ±100 ms); 19/20 speech pauses >= 250 ms end in a phrase swap.
- Output: projects/reference-analysis/motion-analysis.md (+ evidence/, `analysis` symlink); projects/ is gitignored.
- Tests: tests/test_beats.py (4) on the synthetic fixture: cuts f90/f270 and the 5750-6250 ms fade found. Suite:
  179 passed, 1 skipped (Kokoro) in 4 min 54 s with CM_PYTHON=<abs path>/venv/bin/python (a relative path breaks tests that chdir).

## M7 - Beats and range filmstrips (reanimate method, part 1 of 3)

Audit (gap list vs code, 2026-12-06): (a) true: analysis stops at scenes. (b) true: sheets are evenly spaced 8 fps
samples, <= 36 tiles, no range/crop/fps. (c) mostly true: connected-component tracks; opacity is measured but only
as a fade entry, no per-property rows, no stagger detection. (d) true: "slide" comes from flow/phase coherence, no
blur/drift model. (e) mostly true: compare has per-scene ms deltas and per-beat ease grades, but no element/property
rows, activity curve, diff sheets or fix loop. (f) true. Reanimate is present locally (~/.claude/skills/reanimate,
MIT, (c) Niaz Morshed); read SKILL.md, references/{analysis,capture,verify}.md, scripts/{frames,sheet,compare}.ts.
scripts/beats.py (commit 7d4686e, fast-forwarded from the local /home/sonic/CloneMotion clone) is folded in:
its burst runs + exact-frame sheet move into engine; caption/audio/dx measurement stays there for M8.

Plan
1. engine/analyzer/beats.py: one native-fps decode at <= 320 px; activity curve = mean |frame - previous| (colour,
   0-255) globally and per quadrant. Signal = max(global, quadrants); threshold = max(floor, median + k*MAD).
   Scene frame ranges from scenes.json (a gradual transition is the first beat of the incoming scene). Inside a
   scene: active runs merged over gaps <= 2 frames; a beat starts at the first changed frame of a run that follows
   a quiet gap >= 4 frames, or at a single-frame spike (state change with no gap). Each beat: id Sn.Bk, f0/f1,
   t0/t1, first/last changed frame (start = first/fps, dur = (last-first+1)/fps), peak, quadrants, end-vs-start
   change -> kind (transition | cut | motion | hold) + "what changed"; src measured.
2. Pipeline stage `beats` (upstream scenes; other keys unchanged) -> analysis/beats.json, beats.md, and one
   filmstrip per beat in analysis/sheets/beats/ (<= 12 exact frames over the active span + 1 frame each side).
   `clonemotion beats <p>` runs/reads that stage (cached) and prints the table.
3. engine/analyzer/filmstrip.py: rows of exact source frames, optional crop (source px), mm:ss.mmm + frame number
   burned in, <= 1600 px. `clonemotion sheet <p> --start --end [--fps] [--crop] [--tiles <= 12] [--beat Sn.Bk]`
   -> analysis/sheets/range/<key>.jpg, cached by key. scripts/beats.py `sheet` uses it.
4. CLAUDE.md rule 6, SKILL.md invariant 4 + cheat sheet, analyze/reverse-engineer workflows: one beat/range
   filmstrip per image, <= 3 images per step, batches in beat order; never single frames in bulk.
5. Fixture: make_reference.py `--beats` -> beats.mp4 + truth (one constant background, 5 known beats incl. a
   stagger and a no-gap state change). Tests: boundaries +-1 frame, deterministic bytes, cache hit, sheet usage.
6. docs/REUSE.md rows + header comments; run `beats` on the real reference (other clone's projects/, not committed).

Result
- Rule 6 change (CLAUDE.md, SKILL.md invariant 4): still <= 3 images per step, <= 1600 px, timestamps burned in,
  never single frames in bulk; NEW: one beat or range filmstrip counts as one image, so every beat may be viewed,
  in batches of 3, in beat order, one step per batch.
- Detector as built (deviates from plan step 1): threshold from the quieter half of the frames (a motion-heavy
  clip no longer hides slow fades); runs below e_min = max(4, 8*thr) energy are "minor changes", never beats
  (compression/caption blips); a spike must reach e_min; a "surge" (>= 8 frames into a beat, >= 1.5x the prior
  median, extra energy >= e_min and a windowed picture change >= 5) splits a long continuous run (dissolve inside
  motion). Kind `change` = surge split. Every detector constant is in PARAMS["beats"] (cache key; guarded by a test).
- Fixture beats clip (640x360, 6 s, one background, 6 beats incl. a stagger and a no-gap flash): all 6 recovered
  exactly (f0/16/46/73/106/116). 12 s scene fixture: beats start on cuts f90/f270, S3 transition 170-175, title fade
  at f280. Outputs byte-identical across --force; reruns are cache hits.
- Real reference (other clone, 1080x1920, 57.1 s, not committed): 35 beats in 6 scenes, ~26 s first run; agrees
  with hand checks (f245/246, f424, f703, f833, f946, f1209/1212) and finds the f193 dissolve at f197.
- Known limits: ease-in onsets are reported at the first visible change (late by a few frames); caption swaps
  co-occur with beats (separating them is M8); beats.json for a 57 s video is ~19 KB (read beats.md).
- Repo was fast-forwarded to 7d4686e (Phase 3, from the second clone) before M7.

Status: done.

## M7.1 - Beat detection fix round (before M8)

Trigger: read-only check of M7 on the real reference (35 beats vs 17 by hand; slow typing/line draws lost as minor
changes; caption pill set 13 of 35 beat starts; one stagger split; a one-frame blip started a beat 3 frames early).
Scope: engine/analyzer/beats.py, its fixture + tests (beats-stage params in pipeline.py only). No other stage
changes. Developed against synthetic ground truth only; the real video is checked once, read-only, for the report.

Plan
1. Signal on a cell grid (48 rows x 8 cols of mean |frame - previous|) so any row band can be masked.
2. Caption band: row bins whose activity is a repeating sharp, localised swap (>= 4 events, band <= 20% of H, no
   OCR). Beat detection runs on activity outside the band; swaps go to `caption_events` [frame, t_ms, band act];
   a beat within 200 ms of a swap gets `caption_aligned: true`.
3. Continuous rule: per-cell noise thresholds; chains of low-level activity in a consistent (adjacent-cell) region,
   >= 8 frames, >= 50% filled, not decaying (not an ease-out tail) -> kind `continuous` (typing, line draws).
4. Stagger: no activity-jump split when the run already had >= 2 landing rises in the last 12 frames.
5. Onset hysteresis: a run's start is its first sustained frame (2 frames over threshold, or one >= e_min), walked
   back while activity stays above the pre-beat baseline + margin (eased-in fades early, one-frame blips ignored).
6. Transitions: per scene `transition` {t0, mid, t1} in ms and frames; the transition beat ends at t1 and the first
   activity after it starts a content beat. beats.md header: beat start = first frame of change, scene cut =
   transition mid; absolute video path + project dir. Curve moves to analysis/activity.json; beats.json < 15 KB.
7. Fixture `make_reference.py --captions`: 360x640, 10 s, caption pill swapping every 600 ms with word fades, plus
   slide (caption-aligned), typewriter line, drawn line, 4-tile stagger with a bigger last tile, eased-in fade,
   one-frame blip 3 frames before a slide; truth frames for beats and swaps. Tests: +-1 frame, captions not beats,
   determinism, cache hit. No sub-beat grouping in the detector (meaning belongs in annotations.json).

Result
- Fixture (`--captions`): all 8 beats exact vs truth [0, 31, 67, 115, 151, 203, 245, 283]; kinds hold, motion,
  continuous (typing), continuous (line draw), motion (stagger, one beat), motion (eased fade, not late), motion
  (slide; the f242 blip does not start it), change; 17/17 swaps within 1 frame; band 0.75-0.81; beats.json < 15 KB.
- Extra rules found necessary on fixtures: spike must beat both neighbours 2x (staggered landings are not spikes);
  stagger needs sustained landings (codec frame alternation is not one); ambient rise splits a new beat out of a
  low-level float; gradual transition beats end at transition t1 and the next activity starts a content beat.
- Real reference (read-only, not tuned on): 47 beats (was 35), threshold 0.25 (was 0.728: the caption band
  dominated the noise estimate), band 0.73-0.81 with 69 caption events, 0 caption-driven starts (27/47 have a
  swap within 200 ms), beats.json 12.0 KB, 39.6 s compute, cached rerun 0.1 s, forced rerun hash-identical.
  Slow events: typing f256-313 -> S1.B7/B8 continuous; strike-through f484-511 -> S1.B14 (merged with the pill
  move); chart line f846-912 -> S3.B8 continuous; "posted" f1562-1606 is still not a beat (a one-frame swap of
  0.78, below e_min). S2 f555 split gone but f584 change merged into S2.B2; old S3.B9 split gone. S4.B2 still
  f1151-1227 (split at f1212 not recovered).
- Note: analyzer cache keys cover params, not code; after code-only edits run `beats --force`.

Status: done.

## M7.2 - Last detector round (then stop; remaining small-event gaps go to M8 per-element tracking)

Scope: engine/analyzer/beats.py, filmstrip.py, scenes.py (+ cache-key params in pipeline.py and the `sheet --beat`
range), fixtures and tests. Developed on synthetic ground truth; the real video is a final read-only check.

Plan
1. Region onset: per-cell activity (cell noise thresholds, caption band masked). Inside a moving run a beat starts
   where cells become active that were quiet for the last REG_QUIET frames and are not next to anything active then
   (a moving element only enters neighbouring cells), sustained 2 of 3 frames with enough region energy. Onsets
   within STAG_GAP ms of the previous onset in the same beat continue it (stagger stays one beat).
2. Events: per-cell counts of changed pixels (> L levels; L from the clip's noise, floor 16) vs the previous frame
   and vs 6 frames back. A small sharp change outside major runs (done within 3 frames, quiet before and after,
   >= EV_AREA of the frame, still different 5 frames later) is a beat of kind `event`; one-frame flashes that
   revert and sub-size changes are not.
3. Net change: gray 128 px thumbnails; a continuous beat whose region (its active cells) at end equals its start
   (mean |diff| < NET_MIN) is dropped. "back to start" only when that region-local net change is below NET_MIN.
4. Continuity: raw continuous chains joined when the same region (dilated) is active again within CONT_JOIN ms,
   before the length / fill / decay / net filters (typing with word pauses = one beat).
5. Transition beat = [t0, t1] exactly; the next beat starts at t1 + 1 (its `first` = the content onset).
6. Onset: also walked back on the region's own signal (cells of the run's first frames) above its pre-run
   baseline, so a small eased-in fade starts where its box starts changing, not where the frame signal crosses.
7. Filmstrips: a beat strip covers f0 to the end of its activity (+ the rest if short), up to 12 tiles with
   adaptive spacing (dense over the active part); longer rests get gap strips `gap_f<a>-f<b>.jpg`. Coverage
   (frames inside some strip's range) reported in beats.md and beats.json; target 100 %.
8. scenes.py: a gradual transition whose middle frames are much blurrier than both ends (Laplacian variance
   ratio) is `dissolve`; every gradual transition gets `incoming` {type: fly_in | overlay | replace, dir,
   tilt_deg} from the flow/phase/changed-area measurements already taken (M8 uses it).
9. Threshold: unchanged rule (median + 3 sigma of the quieter half of the masked frame signal, floor 0.25),
   documented in beats.md; validated on a clean 360x640@30 and a grain-noise 540x960@25 variant of the new
   events fixture and on examples/reference.mp4 (truth from its tables).
Fixture `make_reference.py --events [--noisy]`: 3 scenes with a caption pill: slow pan + a 3-box diagram stagger
and a pill pop inside it, typing with word pauses, a back-and-forth wiggle (no net change); a blur-dissolve with
a tilted fly-in, a power3.in kicker fade, "Post" -> "Posted" one-frame event, a one-frame flash, a 2 px dot, a
slide; a blur-dissolve overlay card, a bar slide. The --captions blip becomes a one-frame flash (reverts).

Result
- Fixtures (all within +-1 frame of truth unless noted): events clean 11/11 beats (kinds hold, motion x3,
  continuous | transition, continuous kicker, event, motion | transition, motion); wiggle, flash, 2 px dot not
  beats; both transitions `dissolve` with incoming fly_in (up, tilt 7.5 deg) / overlay; transition beats end at
  t1, the next starts at t1 + 1. Noisy 540x960@25 + grain: same 11 beats, kicker +2 (its first 8-bit steps are
  under the grain), transition ends +-3. Captions 8/8 (eased fade now f203 = its first 8-bit step; the one-frame
  flash before the slab is skipped). Beats 6/6. examples/reference.mp4: 9/9 vs its tables (dot = own beat at
  f244, its first >= 0.5 px move). Coverage 100 % on all.
- Rules added beyond the plan (found on fixtures): per-cell noise median subtracted before everything (grain);
  per-cell threshold also >= 2 x the 99th percentile of quiet cells (grain tails); trailing edge of a flat element
  entering the frame is not a new region (row/column span IoU >= 0.6 with a moving group); surge splits need >=
  50 % of the rise in new cells (an accelerating element is not a new beat); a frame undone by the next one is
  not a sustained start; region onsets use the quieter half of 4 x BASE frames as baseline; scenes `extent`
  follows eased tails down to 5 % of the peak (at most half the core run); blur measured per tile against the
  expected blend energy, and a dissolve must keep >= 30 % of the blend's coarse structure (the render test's
  dip through a flat colour stays `other`, as before).
- Threshold: unchanged rule, max(0.25 floor, median + 3 sigma) of the masked frame signal over the quieter half,
  after each cell's own noise median is removed. Clean clips and the real video: set by the floor (real: median
  0.052 + 3 x 0.056 = 0.22). Grain clip: cell noise 1.58 removed, then floor. Remaining sensitivity assumption:
  a change must reach 0.25 mean level on the frame/quadrant signal, or 1.0 on a cell (40 x ~12 px at 320 px
  decode) for slow change, or > 16 levels on >= 0.02 % of the frame (36 px at 320 wide, ~20 x 20 px at 1080p)
  for an event; under grain the first sub-level steps of an eased fade are not seen.
- Real reference (read-only, not tuned on): 49 beats (M7.1: 47): S1 15, S2 2, S3 13, S4 4, S5 10, S6 5.
  Caption-driven starts 0 (M7.1: 0; band masked); starts within 1 frame of a swap 8 (M7.1: 7); cap 30 (26).
  Typing f257-307 one beat; strike-through f487 (two short continuous beats, f487/f500); chart line f848-901;
  "Posted" = event f1565 (465 px, holds); S2.B2 and old S3.B9 not split; S4 diagram split at f1214 (+2 vs f1212);
  kicker f209 (was 211); old S1.B3 split at f91, old S3.B13 at f1088, old S1.B10 not split; old S3.B4 / S3.B10 /
  S6.B4 gone, old S1.B12 kept (net d2.8). Transitions: S2, S4, S5 `dissolve`, S3, S6 still `slide` (blur 0.44 /
  0.43 vs cut 0.35); S5 now f1263/f1267/f1271; incoming fly_in left for all five (coherent flow 0.74-0.85, tilt -3.0..2.9 deg), so the
  overlay kind is not separated on this video. All transition beats end at t1; coverage 100 % (17 gap strips);
  beats.json 13.7 KB; forced reruns hash-identical; beats ~92 s forced, 0.1 s cached.
- Stop rule: no further detector tuning; remaining small-event and incoming-type gaps go to M8 (per-element).

Status: done.

## M8 - Exact values where possible (Lottie, live capture, spring fits, property rows)

Plan (one step at a time; full suite after each; no commit until asked)
1. URL input via the installed reanimate skill: workflows/url-input.md (record URL -> MP4 at a fixed
   viewport/fps, then `analyze`); router row in SKILL.md. No engine code.
2. Lottie: engine/analyzer/lottie.py parses layers, keyframes, bezier i/o handles, fr, ip/op into a compact
   analysis/lottie.json and a motion spec directly (keyframe values src measured, conf 1.0). `analyze x.json|.lottie`
   routes there (stages lottie + spec only; no frames, so sheets/beats say so). Fixture Lottie with known timings.
3. easing.py: elastic.*, bounce.*, back.inOut + a damped spring (stiffness, damping, mass=1). Oscillating models are
   only candidates when the track overshoots (spring/elastic/back) or rebounds without crossing (bounce). GSAP name
   where one exists, else CSS linear() points. Synthetic curves with known parameters must be recovered.
4. engine/capture.py + `clonemotion capture <url>`: Python Playwright, virtual clock (rAF, performance.now, Date,
   timers) + WAAPI/CSS animations paused and seeked, so `__cm.seek` exists and Shooter is reused. Per step: CDP frame,
   getAnimations() (once per animation), rect/opacity/transform of animated elements only, delta-encoded.
   actions.json: hover, click, scroll, pointer path at time offsets. Outputs input/<name>.mp4 + <name>.capture.json;
   the spec stage reads the sidecar and overrides pixel estimates (measured, 1.0). Canvas/WebGL: warning only.
5. spec.py: elements[].properties[] (prop, t0, dur, from, to, ease, stagger), "?" + conf 0 for unknowns; optional in
   the schema (old specs still validate); analysis/summary.md with an element table.
6. ARCHITECTURE.md (renderer is engine/render.py), this file.

Environment note (M8): on this machine node_modules/, engine/vendor/gsap.min.js, the compiled motion runtime (dist/)
and Python jsonschema are missing (a plain `pytest` skips 66 tests). M8 runs use ~/.cache/clonemotion-dev/env.sh
(PYTHONPATH with a local jsonschema, CM_GSAP / CM_TSC pointing at existing local copies); nothing was installed.
Needs a proper reinstall: `npm ci && npm run vendor:gsap && npm run build:motion`, `python3 -m pip install -r requirements.txt`.

Rule 1 narrowed (CLAUDE.md + SKILL.md, same wording): video-derived values stay estimates; values read directly from
a Lottie file or a live page capture are real (src measured, conf 1.0) and record their source (lottie | capture).

## Next
M8: property rows, measured transitions, patterns, captions. M9: verify loop + fidelity levels.
Earlier candidates: multi-format batch (one storyboard -> 16:9 + 9:16 + 1:1 in one command), per-word kinetic
captions from voice timings, text-region aware layout transfer, and a faster encoder preset for previews.

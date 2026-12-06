# CloneMotion architecture

CloneMotion is a CLI agent. It takes a reference 2D motion video, turns it into a motion spec (JSON), and
renders an original MP4 in another brand's identity. Claude reasons and orchestrates. Deterministic scripts do
every computation and render, with no AI calls inside analysis or rendering.

## Pipeline and data flow

```
input/ref.mp4
  │ analyze      (py)  metadata → frames → contact sheets → scenes → motion → colours → text regions
  ▼
analysis/        meta.json, scenes.json, motion/<S>.json, colors.json, text.json, sheets/*.png, summary.md
  │ reverse-engineer (py spec builder + Claude review of sheets/summary only)
  ▼
analysis/spec.json            motion-spec (schemas/motion-spec.schema.json)
  │ brand        (Claude + user)          brand/profile.json  (schemas/brand-profile.schema.json)
  │ storyboard   (Claude)                 storyboard/storyboard.json (schemas/storyboard.schema.json)
  ▼
scenes/<id>/index.html        template + params + brand → HTML/SVG/CSS + GSAP timeline (paused)
  │ voice        (py, optional)  audio/voice/<B>.<key>.wav + audio/voice.json; aligns scene durations (Kokoro)
  │ render       (py)  Playwright seeks each frame → CDP PNG → ffmpeg per 90-frame part → stream-copy join
  │                    → narration mix (-16 LUFS, ducked bed) → mux AAC
  ▼
render/<fmt>-preview/<p>_<fmt>_preview.mp4 (480p/15fps) → render/<fmt>/<p>_<fmt>.mp4 (30 fps)
  │ compare      (py)  analyzer re-run on the output → qa/<fmt>/compare.md + side-by-side sheets
```

Every stage writes its status to `projects/<name>/manifest.json` (schemas/project-manifest.schema.json).

## Module boundaries

| Module | Lang | Owns | Never does |
|---|---|---|---|
| `bin/clonemotion` | bash | arg routing, `.env` loading, picking the interpreter | business logic |
| `engine/doctor.py` | py | dependency checks and install hints | install anything |
| `engine/analyzer/` | py | all pixel measurement and spec building | rendering, AI calls |
| `engine/motion/` | ts | component library, scene interface, shared timeline | file I/O beyond assets |
| `engine/renderer/` | ts | Playwright capture, ffmpeg encode/concat, output validation | animation logic |
| `engine/voice/` | py | TTS, timing, mixing | required-path work (voice is optional) |
| `templates/*` | html/ts | parametrised scenes (typography, transitions, logo-reveal, ...) | hard-coded brand assets |
| `schemas/` | json | contracts between stages | - |
| `.claude/skills/clone-motion/` | md | router + per-workflow instructions for Claude | computation |

Stages talk to each other only through files that match a schema. Python and TypeScript never import each
other. The dispatcher calls `python3 engine/...` or `node engine/...` as a subprocess.

## Motion spec principles
- Resolution independent: positions and sizes are normalised 0-1 (`bbox_norm` = [x, y, w, h], top-left
  origin). Text size is `size_norm` = cap height / frame height.
- Times are absolute source milliseconds (`t0_ms`, entry `t0`, `dur`).
- Evidence on every leaf: `{"v": value, "src": "measured|inferred|assumed", "conf": 0-1}`. Path samples
  carry `src`/`conf` per point. We never claim access to the original layers or keyframes. "measured" means
  read from pixels; "inferred" means derived from measurements by a rule; "assumed" means a default.
- Eases use GSAP names (`power2.inOut`, `back.out`, `cubic-bezier(...)`, `steps(n)`), so the spec maps 1:1
  onto the renderer.
- Originality: the spec records only timing, structure, easing and layout ratios. Text content in the spec
  is analysis evidence, never output copy. All output copy and assets come from the brand profile.

## Cache keys
| Artifact | Key | Location |
|---|---|---|
| Source video | `sha1(size ‖ first 1 MiB ‖ last 1 MiB)` | `cache/<vkey>/` |
| Metadata, frames, sheets, scenes, motion, spec | `vkey + stage params + analyzer version` | `cache/<vkey>/<stage>-<phash>.*` |
| Scene render | `sha1(page html (scene ‖ under scene ‖ templates ‖ runtime ‖ GSAP ‖ brand) ‖ asset bytes ‖ frames/fps/size)` | `render/<fmt>/clips/<B>.<key>.<a>-<b>.mp4` (90-frame parts) |
| Voice | `sha1(text ‖ voice ‖ speed ‖ lang ‖ model content keys ‖ version)` | `audio/voice/<B>.<key>.wav` |
| Audio mix | `sha1(segment keys ‖ offsets ‖ length ‖ music content key ‖ settings)` | `render/<fmt>/audio.<key>.m4a` |
| Final | `sha1(ordered part names ‖ audio key)` | `render/<fmt>/<p>_<fmt>.mp4` + sidecar json |
| Compare | output video key + analyzer stage keys | `qa/<fmt>/` |

Commands are idempotent. When the key matches they return the cached result (`"cached": true` in `--json`).
`--force` recomputes. A changed scene invalidates only that scene's segment. Concat re-runs cheaply.
Cache JSON is compact (no indentation). Large arrays use short keys allowed by the schema.

## Determinism strategy
- Each scene page exposes `window.__cm = { ready: Promise, durationMs, seek(tMs) }`. GSAP timelines are created
  `paused: true` and seeked with `tl.seek(t/1000, false)`. Nothing ever plays in real time.
- No `Date.now`, `performance.now`, `Math.random` or rAF timing in scenes. A seeded PRNG (mulberry32, seed from
  the scene key) replaces randomness. A lint test greps templates for the banned calls.
- `document.fonts.ready` and image decode are awaited before frame 0. Fonts come from local files only (brand
  profile or bundled OFL fonts), with no network fonts.
- Chromium is pinned through the pinned Playwright version and runs with a fixed viewport, `deviceScaleFactor` 1,
  GPU off, and animations/transitions in CSS disabled unless they are driven by GSAP.
- Frame i is captured at `t = round(i * 1000 / fps)` ms. Encodes use fixed x264 params with `-threads 1` and
  bitexact flags. Tests assert identical frame hashes across two runs.
- GSAP is vendored (`engine/vendor/gsap.min.js`, version recorded) so there is no CDN and no drift.

## Token strategy (for Claude)
- Claude never views individual frames in bulk. It sees contact sheets only: at most 3 images per step,
  each <=1600 px wide, with timestamps burned in.
- `analysis/summary.md` (<=60 lines) is the entry point. Claude does not read JSON files larger than 20 KB.
  It uses `clonemotion inspect <project> --scene S2 --json` for slices instead.
- Commands print a one-line JSON summary with `--json`. Logs go to stderr so they can be dropped.
- SKILL.md is a router (<=120 lines). Each workflow file (<=80 lines) loads only when its intent is active.

## Error handling
- Exit codes: 0 ok, 1 runtime error, 2 usage error, 3 missing dependency.
- `--json` errors: `{"ok": false, "error": {"code": "...", "msg": "...", "fix": "..."}}` on stdout, details on stderr.
- A missing dependency prints the exact install command. Nothing is auto-installed and network access is not
  assumed.
- Graceful degradation: no Kokoro → silent video plus captions. Missing Node Playwright → render is refused
  with a fix line, and analysis still works.
- Stage failures set `stages.<name>.status = "failed"` with `error` in the manifest. Re-running resumes from
  the first stage that is not `done` or whose key changed.
- Writes are atomic (write to `*.tmp`, then rename), so an interrupted run never leaves a cache entry that
  looks valid.

## Environment
- `clonemotion doctor` is the first command of every session. Settings come from `.env` (see `.env.example`).
- Outputs: 1920x1080, 1080x1920, 1080x1080 at 30 fps. Preview: 480p at 15 fps.
- Tests use only synthetic fixtures (`tests/fixtures/make_reference.py`) with known ground truth.

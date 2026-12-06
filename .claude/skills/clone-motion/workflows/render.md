# Workflow: render (preview -> final MP4 -> validate)

Goal: `projects/<p>/render/<fmt>/<p>_<fmt>.mp4` (H.264, yuv420p, +faststart, 30 fps, no audio) that passes
`validate-video`.

## Steps
1. Preview first, always: `bin/clonemotion render <p> --preview [--format 9x16] --json`. That is 480p, 15 fps,
   JPEG frames, and takes seconds.
   - Make ONE contact sheet from the preview (≤12 tiles, timestamps, ≤1600 px) and view it: check entries on
     time, the transition window, copy fits, the CTA is visible at the end.
2. Fix issues in storyboard.json / brand.json, then render the preview again. Only changed clips re-render (`rendered` vs
   `cached`). Editing scene N also re-renders N+1 when N+1 fades in-page over N (N is its under layer).
3. Final: `bin/clonemotion render <p> [--format 9x16] --json` (native 1920x1080 / 1080x1920 / 1080x1080, PNG
   frames, crf 18). The cost is about 0.25 s per 1080x1920 frame per worker. Workers = 2-4 by CPU count, one Chromium each.
   - `--scenes B2,B4` (or reference ids `S2,S4`) re-renders just those clips. If others are stale, the result is
     `out: null` with a `note`. Run without `--scenes` to finish.
   - `--force` ignores the clip cache.
4. `bin/clonemotion validate-video projects/<p>/render/<fmt>/<p>_<fmt>.mp4 --json`. Targets come from the
   sidecar `<p>_<fmt>.json` (size, fps, frames, duration). It checks codec, pix_fmt, size, fps, duration ±1 frame,
   frame count, no audio stream, faststart, black frames, and frozen stretches ≥ 2 s.
5. Report: output path, size/fps/frames/duration, the validate-video result (errors and warnings verbatim),
   which clips were rendered vs cached, and the render time.

## Reading validate-video
| message | meaning / action |
|---|---|
| `frame count X != Y` / `duration ... not within 1 frame` | concat or timing bug; rerun with `--force`, then report it |
| `black frames` (error) | a scene failed to paint or the page is blank; open its index.html |
| `black frames` (warning) | brand has a near-black background; expected |
| `hold/frozen ... (>= 2.0s)` warning | long static hold; raise `params.ambient` or shorten the scene |
| `frozen ... timeline not advancing` | seek is not driving the timeline; the page is broken |
| `moov atom after mdat` | output not faststart; re-run render |

## Duration targets
`bin/clonemotion storyboard <p> --aspect 9:16 --duration-ms 20000 --force` stretches scene holds so the composed
video (scenes minus transition overlaps) hits the target. Beats keep the reference timing. `--force` resets
storyboard.json to the draft, so redo the copy pass afterwards.

## Errors
| symptom | action |
|---|---|
| exit 3 ffmpeg / playwright / GSAP / dist | relay the `fix` line; do not install unasked |
| exit 1 `render_failed` | open the named scene page in Chromium, read `__cm.error`; finished clips stay cached |
| exit 2 usage | `--format` 16x9/9x16/1x1; `--scenes` ids must exist |

# Workflow: url-input (a live web page as the reference)

Goal: turn a URL (or a local .html) into a fixed-viewport, fixed-fps MP4, then analyse it like any video.
CloneMotion's analyzer is unchanged; only the recording is borrowed from the installed `reanimate` skill.
Rule 2 still holds: the page gives timing, structure, easing and layout ratios only, never its text, logos or art.

## Needs
- The reanimate skill at `~/.claude/skills/reanimate` (MIT, used as an external tool, nothing copied: docs/REUSE.md)
  and `bun` on PATH. Check: `bun ~/.claude/skills/reanimate/scripts/capture.ts --help`.
  Missing -> say so in one line and ask the user for a screen recording (MP4/MOV/WebM) instead.
- ffmpeg (already required by `clonemotion doctor`).

## Steps
1. Pick the variables once and reuse them: `URL`, `NAME` (project), `VP` = `1920x1080` | `1080x1920` | `1080x1080`
   (one of the output sizes), `FPS=30`, `DUR_MS` (2000-15000), trigger (`load` unless the user says hover/click/
   scroll). `R=$HOME/.claude/skills/reanimate/scripts`, `OUT=projects/$NAME/cache/url-capture` (never inside input/).
2. Record on the virtual clock, so frame k is exactly t = k / FPS and a rerun gives identical frames:
   ```bash
   bun "$R/capture.ts" --url "$URL" --out "$OUT" --viewport "$VP" --fps "$FPS" --duration "$DUR_MS" \
     --trigger load --clock virtual --seed 1 --pre-roll 0
   ```
   - hover/click: `--trigger hover --target "<css>"` (or `click`); scroll reveal: `--trigger scroll`.
   - cookie banner or overlay: `--pre-js "document.querySelector('<css>')?.click()"`.
   - Do not add `--selector`/`--clip` unless the user asks for one section: the spec is per frame.
3. Frames -> MP4 at exactly `FPS` (constant frame rate, H.264, no audio):
   ```bash
   ffmpeg -y -loglevel error -framerate "$FPS" -i "$OUT/frames/%04d.png" -c:v libx264 -crf 16 \
     -pix_fmt yuv420p -vf "pad=ceil(iw/2)*2:ceil(ih/2)*2" -movflags +faststart "$OUT/$NAME.mp4"
   ```
4. Analyse it (this copies the MP4 into `projects/$NAME/input/`; stages are cached by content):
   `bin/clonemotion analyze "$OUT/$NAME.mp4" --project "$NAME" --json`, then continue with
   `workflows/analyze.md` / `workflows/reverse-engineer.md` as for any video.
5. Exact values: reanimate also writes `$OUT/inspect.json` (declared CSS/WAAPI animations). Do not Read it whole if
   it is > 20 KB; `jq '.animations | length'` / `jq -c '.animations[0].timing'` first. Quote durations, delays and
   easings from it in the report as `measured (page)` and say which spec rows they confirm or contradict.
   Never write them into motion-spec.json by hand (generated file); `clonemotion capture` (when available, see
   SKILL.md) does that merge itself.

## Report (<= 10 lines)
URL, viewport, fps, duration, trigger; scenes/beats found; which timings were confirmed from inspect.json; anything
drawn on a canvas/WebGL (inspect.json `canvases`): its motion is estimated from pixels only.

## Errors
| symptom | action |
|---|---|
| `bun` or reanimate missing | one line, then ask for a screen recording of the page |
| page blocks headless / needs login | ask the user for a screen recording; never ask for credentials |
| frames all identical | wrong trigger or the motion ended before recording: change `--trigger`, add `--pre-js` |
| analyze finds 1 scene, no beats | page has no cuts: normal for UI motion; read beats.md and element tracks instead |

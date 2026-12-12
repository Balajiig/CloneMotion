"""Python entrypoint: init, analyze, status, inspect, validate, brand, storyboard, voice, generate, render,
validate-video, compare, demo.

Contract: --json -> one compact JSON object on stdout, logs on stderr. Exit 0 ok, 1 error, 2 usage, 3 missing dep.
"""
from __future__ import annotations

import argparse
import sys

from engine.common import EXIT_ERROR, EXIT_OK, EXIT_USAGE, CliError, dumps


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise CliError(message, "usage", EXIT_USAGE)


def parser() -> argparse.ArgumentParser:
    ap = _Parser(prog="clonemotion")
    sub = ap.add_subparsers(dest="cmd", required=True, parser_class=_Parser)

    def add(name, help_):
        p = sub.add_parser(name, help=help_)
        p.add_argument("--json", action="store_true", help="machine summary on stdout")
        p.add_argument("--force", action="store_true", help="recompute even if cached")
        return p

    add("init", "create projects/<name>/ with a manifest").add_argument("name")
    a = add("analyze", "full analysis chain -> analysis/motion-spec.json (cached per stage)")
    a.add_argument("video", help="video file, or a Lottie animation (.json / .lottie: keyframes read exactly)")
    a.add_argument("--project", help="project name (default: slug of the video file name)")
    add("status", "stage table: done / stale / missing").add_argument("project")
    i = add("inspect", "compact project summary")
    i.add_argument("project")
    i.add_argument("--scene", help="one scene, e.g. S2")
    bt = add("beats", "native-fps activity curve -> beats per scene (analysis/beats.md + filmstrips)")
    bt.add_argument("project")
    sh = add("sheet", "labelled filmstrip of exact frames in a range or beat -> analysis/sheets/range/<key>.jpg")
    sh.add_argument("project")
    sh.add_argument("--start", type=float, help="start, ms")
    sh.add_argument("--end", type=float, help="end, ms")
    sh.add_argument("--fps", type=float, help="every frame at this rate (default: --tiles evenly spaced frames)")
    sh.add_argument("--crop", help="x,y,w,h in source pixels")
    sh.add_argument("--tiles", type=int, default=12, help="max tiles, <= 12")
    sh.add_argument("--beat", help="beat id from beats.md, e.g. S1.B2 (overrides --start/--end)")
    add("validate", "check motion-spec, brand.json and storyboard.json (schemas + semantics)").add_argument("project")
    b = sub.add_parser("brand", help="brand profile: init | validate")
    bsub = b.add_subparsers(dest="action", required=True, parser_class=_Parser)
    bi = bsub.add_parser("init", help="write brand/brand.json (template, or copy of --from DIR)")
    bv = bsub.add_parser("validate", help="schema, assets, contrast >= 4.5, font fallbacks")
    for p in (bi, bv):
        p.add_argument("project")
        p.add_argument("--json", action="store_true")
        p.add_argument("--force", action="store_true")
    bi.add_argument("--from", dest="src", help="directory (or brand.json) to copy, with its assets")
    s = add("storyboard", "draft storyboard from the motion spec + brand (storyboard/draft.json)")
    s.add_argument("project")
    s.add_argument("--aspect", default="16:9", help="16:9 | 9:16 | 1:1")
    s.add_argument("--duration-ms", type=int, help="stretch/shrink scene holds to this total (beats keep their timing)")
    g = add("generate", "storyboard -> scenes/<fmt>/<B>/{scene.json,index.html} (file:// pages)")
    g.add_argument("project")
    g.add_argument("--format", help="16x9 | 9x16 | 1x1 (default: storyboard aspect)")
    r = add("render", "render clips (cached per scene) and concatenate -> render/<fmt>/<project>_<fmt>.mp4")
    r.add_argument("project")
    r.add_argument("--format", help="16x9 | 9x16 | 1x1 (default: storyboard aspect)")
    r.add_argument("--preview", action="store_true", help="480p, 15 fps, JPEG frames")
    r.add_argument("--scenes", help="only these clips, e.g. B1,B3 or S1,S3 (reference ids)")
    r.add_argument("--music", help="background track to keep in audio/ (ducked under narration); 'none' removes it")
    r.add_argument("--silent", action="store_true", help="no audio stream even if narration/music exist")
    vo = add("voice", "narration -> audio/voice/<B>.wav (Kokoro, offline) + timings; aligns scene durations")
    vo.add_argument("project")
    vo.add_argument("--voice", help="Kokoro voice id for every segment (default af_heart)")
    vo.add_argument("--script", help="narration file: JSON {\"B1\": \"...\"} or lines 'B1: text' (written to storyboard)")
    c = add("compare", "reference vs output: timing, palette, transitions, easing -> qa/compare.md + side-by-side sheet")
    c.add_argument("project")
    c.add_argument("--format", help="16x9 | 9x16 | 1x1 (default: storyboard aspect)")
    c.add_argument("--preview", action="store_true", help="compare the preview render instead of the final")
    c.add_argument("--video", action="store_true", help="also write compare.mp4 + compare.gif (split screen, 1080x1080)")
    d = add("demo", "example clip + invented brand: analyse -> adapt -> preview render (no voice)")
    d.add_argument("--project", default="demo", help="project name (default demo)")
    v = add("validate-video", "ffprobe + black/frozen frame checks against the render targets")
    v.add_argument("mp4")
    for k in ("w", "h", "frames"):
        v.add_argument(f"--{k}", type=int)
    v.add_argument("--fps", type=float)
    v.add_argument("--duration-ms", type=float)
    return ap


def run(args) -> dict:
    from engine import project as proj
    if args.cmd == "init":
        return proj.init(args.name, args.force)
    if args.cmd == "brand":
        from engine import brand
        return brand.init(args.project, args.src, args.force) if args.action == "init" else brand.validate(args.project)
    if args.cmd == "storyboard":
        from engine import storyboard
        return storyboard.run(args.project, args.aspect, args.force, args.duration_ms)
    if args.cmd == "generate":
        from engine import compose
        if args.format and args.format not in compose.FORMATS:
            raise CliError(f"--format must be one of {', '.join(compose.FORMATS)}", "usage", EXIT_USAGE)
        return compose.generate(args.project, args.format, args.force)
    if args.cmd == "render":
        from engine import render
        return render.render(args.project, args.preview, args.format, args.scenes, args.force, args.music, args.silent)
    if args.cmd == "voice":
        from engine.voice import tts
        return tts.run(args.project, args.voice, args.script, args.force)
    if args.cmd == "compare":
        from engine import compare
        return compare.run(args.project, args.format, args.preview, args.force, args.video)
    if args.cmd == "demo":
        from engine import demo
        from engine.project import check_name
        return demo.run(check_name(args.project), args.force)
    if args.cmd == "validate-video":
        from engine import videocheck
        return videocheck.check(args.mp4, {"w": args.w, "h": args.h, "fps": args.fps, "frames": args.frames,
                                           "duration_ms": args.duration_ms})
    from engine.analyzer import pipeline as pl
    if args.cmd == "analyze":
        return pl.analyze(args.video, args.project, args.force)
    if args.cmd == "status":
        return pl.status(args.project)
    if args.cmd == "beats":
        return pl.beats(args.project, args.force)
    if args.cmd == "sheet":
        return pl.sheet(args.project, args.start, args.end, args.fps, args.crop, args.tiles, args.beat, args.force)
    if args.cmd == "validate":
        from engine import validate
        return validate.run(args.project)
    return pl.inspect(args.project, args.scene)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    as_json = "--json" in argv
    try:
        args = parser().parse_args(argv)
        out = run(args)
    except CliError as e:
        if as_json:
            print(dumps(e.payload()))
        print(f"clonemotion: {e.msg}" + (f"\n  fix: {e.fix}" if e.fix else ""), file=sys.stderr)
        return e.exit_code
    except KeyboardInterrupt:
        return EXIT_ERROR
    if as_json:
        print(dumps(out))
    elif out["cmd"] == "init":
        print(f"initialised {out['path']}" + (" (already existed)" if out.get("cached") else ""))
    else:
        from engine.analyzer.pipeline import human
        print(human(out))
    return EXIT_OK if out.get("ok", True) else EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())

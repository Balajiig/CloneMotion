"""Python entrypoint for project/analyzer commands: init, analyze, status, inspect.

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
    a = add("analyze", "metadata, sampling, sheets, palette (cached)")
    a.add_argument("video")
    a.add_argument("--project", help="project name (default: slug of the video file name)")
    add("status", "stage table: done / stale / missing").add_argument("project")
    i = add("inspect", "compact project summary")
    i.add_argument("project")
    i.add_argument("--scene", help="one segment, e.g. S2")
    return ap


def run(args) -> dict:
    from engine import project as proj
    if args.cmd == "init":
        return proj.init(args.name, args.force)
    from engine.analyzer import pipeline as pl
    if args.cmd == "analyze":
        return pl.analyze(args.video, args.project, args.force)
    if args.cmd == "status":
        return pl.status(args.project)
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
    else:
        from engine.analyzer.pipeline import human
        print(f"initialised {out['path']}" + (" (already existed)" if out.get("cached") else "")
              if out["cmd"] == "init" else human(out))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())

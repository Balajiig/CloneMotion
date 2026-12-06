#!/usr/bin/env python3
"""clonemotion doctor: check every dependency, print exact install commands, never install anything.

Exit codes: 0 all required deps ok, 2 usage, 3 a required dependency is missing.
--json prints one compact JSON object on stdout; the human table goes to stdout without --json.
--force is accepted for CLI uniformity; doctor never caches.
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GSAP = ROOT / "engine" / "vendor" / "gsap.min.js"
KOKORO_FILES = ("kokoro-v1.0.onnx", "voices-v1.0.bin")
PIP = f"{Path(sys.executable).name} -m pip install"


def run(cmd: list[str], timeout: int = 20, cwd: Path | None = None) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd)
        return p.returncode, (p.stdout + p.stderr).strip()
    except FileNotFoundError:
        return 127, "not found"
    except subprocess.TimeoutExpired:
        return 124, "timeout"


def first_version(text: str) -> str:
    m = re.search(r"\d+\.\d+(\.\d+)?", text)
    return m.group(0) if m else text.splitlines()[0][:40] if text else ""


def row(name, ok, version="", required=True, fix="", note=""):
    status = "ok" if ok is True else ("warn" if ok == "warn" else ("missing" if required else "optional-missing"))
    return {"name": name, "status": status, "version": version, "required": required, "fix": fix, "note": note}


def check_bin(name: str, args: list[str], required=True, fix="", min_major: int | None = None):
    if not shutil.which(name):
        return row(name, False, required=required, fix=fix)
    code, out = run([name, *args])
    ver = first_version(out)
    if code != 0:
        return row(name, False, ver, required, fix, note=out[:80])
    if min_major is not None and ver and int(ver.split(".")[0]) < min_major:
        return row(name, False, ver, required, fix, note=f"need >= {min_major}")
    return row(name, True, ver, required)


def check_py_module(mod: str, dist: str, required=True, fix_pkg: str | None = None):
    fix = f"{PIP} {fix_pkg or dist}"
    try:
        m = importlib.import_module(mod)
    except Exception as e:  # ImportError or a broken native lib
        return row(f"py:{dist}", False, required=required, fix=fix, note=type(e).__name__)
    try:
        from importlib.metadata import version
        ver = version(dist)
    except Exception:
        ver = getattr(m, "__version__", "")
    return row(f"py:{dist}", True, ver, required)


def check_python():
    v = sys.version_info
    ver = f"{v.major}.{v.minor}.{v.micro}"
    if v < (3, 10):
        return row("python3", False, ver, fix="install Python 3.11+ and set CM_PYTHON")
    if v < (3, 11):
        return row("python3", "warn", ver, note="3.11+ recommended; 3.10 supported")
    return row("python3", True, ver)


NODE_PW_PROBE = r"""
const { chromium } = require('playwright');
const v = require('playwright/package.json').version;
(async () => {
  const b = await chromium.launch({ args: ['--disable-gpu'] });
  console.log(JSON.stringify({ pw: v, chromium: b.version() }));
  await b.close();
})().catch(e => { console.log(JSON.stringify({ pw: v, err: String(e).split('\n')[0] })); process.exit(1); });
"""

PY_PW_PROBE = r"""
import json
from playwright.sync_api import sync_playwright
from importlib.metadata import version
with sync_playwright() as p:
    b = p.chromium.launch(args=['--disable-gpu'])
    print(json.dumps({'pw': version('playwright'), 'chromium': b.version}))
    b.close()
"""


def check_playwright():
    """Node Playwright drives the renderer (required). Python Playwright is only a diagnostic fallback."""
    rows = []
    has_node_pw = (ROOT / "node_modules" / "playwright" / "package.json").exists()
    if has_node_pw and shutil.which("node"):
        code, out = run(["node", "-e", NODE_PW_PROBE], timeout=90, cwd=ROOT)
        info = _last_json(out)
        if code == 0 and info.get("chromium"):
            rows.append(row("node:playwright", True, info["pw"]))
            rows.append(row("chromium (launch)", True, info["chromium"], note="via node"))
            return rows
        rows.append(row("node:playwright", True, info.get("pw", "")))
        rows.append(row("chromium (launch)", False, fix="npx playwright install chromium",
                        note=(info.get("err") or out)[:80]))
        return rows
    rows.append(row("node:playwright", False, fix="npm i"))
    # still tell the user whether a Chromium build launches on this box
    code, out = run([sys.executable, "-c", PY_PW_PROBE], timeout=90)
    info = _last_json(out)
    if code == 0 and info.get("chromium"):
        rows.append(row("chromium (launch)", True, info["chromium"], note=f"via python playwright {info['pw']}"))
    else:
        rows.append(row("chromium (launch)", False, fix="npm i && npx playwright install chromium",
                        note=out[-80:] if out else "no playwright"))
    return rows


def _last_json(out: str) -> dict:
    for line in reversed(out.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                pass
    return {}


def check_gsap():
    if GSAP.exists():
        head = GSAP.read_text(errors="ignore")[:400]
        m = re.search(r"GSAP (\d+\.\d+\.\d+)", head)
        return row("gsap (vendored)", True, m.group(1) if m else "?")
    in_nm = (ROOT / "node_modules" / "gsap" / "dist" / "gsap.min.js").exists()
    fix = "npm run vendor:gsap" if in_nm else "npm i && npm run vendor:gsap"
    return row("gsap (vendored)", False, fix=fix, note="engine/vendor/gsap.min.js absent")


def check_motion_build():
    """TypeScript compiler + compiled scene runtime (dist/ is generated, not committed)."""
    tsc = (ROOT / "node_modules" / ".bin" / "tsc").exists()
    rows = [row("typescript (tsc)", tsc, fix="npm i")]
    srcs = [*(ROOT / "engine" / "motion" / "src").glob("*.ts"), *(ROOT / "templates").glob("*/template.ts")]
    outs = [ROOT / "dist" / f.relative_to(ROOT).with_suffix(".js") for f in srcs if not f.name.endswith(".d.ts")]
    fresh = bool(outs) and all(o.exists() and o.stat().st_mtime >= s.stat().st_mtime for o, s in
                               zip(outs, [f for f in srcs if not f.name.endswith(".d.ts")]))
    rows.append(row("motion build (dist/)", fresh, fix="npm run build:motion" if tsc else "npm i && npm run build:motion",
                    note="" if fresh else "dist/ missing or older than engine/motion, templates"))
    return rows


def check_kokoro():
    r = check_py_module("kokoro_onnx", "kokoro-onnx", required=False, fix_pkg="kokoro-onnx soundfile")
    r["name"] = "kokoro (voice)"
    if r["status"] != "ok":
        r["note"] = "voice optional; videos render silent"
        return r
    d = Path(os.environ.get("CM_KOKORO_DIR", Path.home() / ".cache" / "clonemotion" / "kokoro")).expanduser()
    missing = [f for f in KOKORO_FILES if not (d / f).exists()]
    if missing:
        r.update(status="optional-missing", note=f"model files missing in {d}",
                 fix=f"download {', '.join(KOKORO_FILES)} into {d} or set CM_KOKORO_DIR")
    return r


def collect() -> list[dict]:
    rows = [
        check_bin("claude", ["--version"], required=False, fix="npm i -g @anthropic-ai/claude-code"),
        check_bin("node", ["--version"], fix="install Node 20+ (https://nodejs.org)", min_major=20),
        check_bin("npm", ["--version"], fix="ships with Node 20+"),
        check_python(),
        check_bin("ffmpeg", ["-version"], fix="sudo apt install ffmpeg"),
        check_bin("ffprobe", ["-version"], fix="sudo apt install ffmpeg"),
        check_bin("git", ["--version"], fix="sudo apt install git"),
        check_py_module("cv2", _cv2_dist() or "opencv-python-headless"),
        check_py_module("numpy", "numpy"),
        check_py_module("jsonschema", "jsonschema"),
        check_py_module("pytest", "pytest"),
        *check_playwright(),
        check_gsap(),
        *check_motion_build(),
        check_kokoro(),
    ]
    return rows


def _cv2_dist() -> str | None:
    from importlib.metadata import PackageNotFoundError, version
    for d in ("opencv-python", "opencv-python-headless", "opencv-contrib-python", "opencv-contrib-python-headless"):
        try:
            version(d)
            return d
        except PackageNotFoundError:
            continue
    return None


def table(rows: list[dict]) -> str:
    head = ("dependency", "status", "version", "fix / note")
    data = [(r["name"], r["status"], r["version"] or "-", r["fix"] or r["note"] or "") for r in rows]
    w = [max(len(x[i]) for x in [head, *data]) for i in range(3)]
    fmt = lambda t: f"{t[0]:<{w[0]}}  {t[1]:<{w[1]}}  {t[2]:<{w[2]}}  {t[3]}".rstrip()
    return "\n".join([fmt(head), fmt(tuple("-" * n for n in w) + ("-" * 10,)), *map(fmt, data)])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="clonemotion doctor", description=__doc__.splitlines()[0])
    ap.add_argument("--json", action="store_true", help="machine summary on stdout")
    ap.add_argument("--force", action="store_true", help="accepted for uniformity; doctor never caches")
    try:
        args = ap.parse_args(argv)
    except SystemExit as e:
        return 0 if e.code == 0 else 2
    rows = collect()
    missing = [r for r in rows if r["status"] == "missing"]
    ok = not missing
    if args.json:
        print(json.dumps({"ok": ok, "cmd": "doctor", "missing": [r["name"] for r in missing],
                          "fix": [r["fix"] for r in missing if r["fix"]], "checks": rows},
                         separators=(",", ":")))
    else:
        print(table(rows))
        if missing:
            print("\nRequired dependencies missing. Run:", file=sys.stderr)
            for cmd in dict.fromkeys(r["fix"] for r in missing if r["fix"]):
                print(f"  {cmd}", file=sys.stderr)
    return 0 if ok else 3


if __name__ == "__main__":
    sys.exit(main())

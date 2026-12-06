"""Shared CLI plumbing: errors with exit codes, compact JSON, atomic writes, video key."""
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION = "0.1.0"
ANALYZER_VERSION = "1"
MIB = 1 << 20

EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_MISSING_DEP = 0, 1, 2, 3


class CliError(Exception):
    """An expected failure: carries an exit code, a short machine code and an optional fix line."""

    def __init__(self, msg: str, code: str = "error", exit_code: int = EXIT_ERROR, fix: str = ""):
        super().__init__(msg)
        self.msg, self.code, self.exit_code, self.fix = msg, code, exit_code, fix

    def payload(self) -> dict:
        err = {"code": self.code, "msg": self.msg}
        if self.fix:
            err["fix"] = self.fix
        return {"ok": False, "error": err}


def log(*a) -> None:
    print(*a, file=sys.stderr)


def dumps(obj) -> str:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)


def write_atomic(path: Path, data: bytes | str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data.encode() if isinstance(data, str) else data)
    os.replace(tmp, path)


def write_json(path: Path, obj) -> None:
    write_atomic(path, dumps(obj))


def read_json(path: Path):
    return json.loads(path.read_text())


def sha1_str(*parts) -> str:
    return hashlib.sha1(dumps(parts).encode()).hexdigest()


def video_key(path: Path) -> str:
    """sha1(size + first 1 MiB + last 1 MiB): cheap, content-based, stable across renames."""
    size = path.stat().st_size
    h = hashlib.sha1(str(size).encode())
    with path.open("rb") as f:
        h.update(f.read(MIB))
        if size > MIB:
            f.seek(size - MIB)
            h.update(f.read(MIB))
    return h.hexdigest()


def projects_dir() -> Path:
    return Path(os.environ.get("CM_PROJECTS") or ROOT / "projects").expanduser().resolve()


def fmt_ms(ms: float) -> str:
    """12345 -> '00:12.345'"""
    ms = int(round(ms))
    return f"{ms // 60000:02d}:{ms // 1000 % 60:02d}.{ms % 1000:03d}"

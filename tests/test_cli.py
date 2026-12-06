import json
import subprocess

from conftest import ROOT

CM = str(ROOT / "bin/clonemotion")


def test_doctor_json_contract():
    p = subprocess.run([CM, "doctor", "--json"], capture_output=True, text=True, timeout=240)
    assert p.returncode in (0, 3), p.stderr
    s = json.loads(p.stdout)
    assert s["cmd"] == "doctor" and s["ok"] == (p.returncode == 0)
    names = {c["name"] for c in s["checks"]}
    assert {"node", "python3", "ffmpeg", "ffprobe", "chromium (launch)", "gsap", "playwright (python)", "kokoro (voice)"} <= names
    for c in s["checks"]:
        if c["status"] == "missing":
            assert c["fix"], f"{c['name']} missing without an install command"


def test_usage_errors_exit_2():
    assert subprocess.run([CM], capture_output=True).returncode == 2
    p = subprocess.run([CM, "nope", "--json"], capture_output=True, text=True)
    assert p.returncode == 2 and json.loads(p.stdout)["ok"] is False
    assert subprocess.run([CM, "doctor", "--bogus"], capture_output=True).returncode == 2

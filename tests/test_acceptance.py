"""M5 acceptance: "Analyse ./input/reference.mp4, adapt to <brand>, 20s 9:16, add voiceover, render final".

Runs the End-to-end command chain exactly as written in .claude/skills/clone-motion/SKILL.md (between the e2e
markers) with the variables the skill maps that request to. The copy pass is Claude's; the drafted copy and
narration already validate, so the chain must work without it. Voice uses the tone synthesizer
(CM_E2E_KOKORO=1 uses Kokoro instead when it is set up).
"""
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

from conftest import ROOT
from test_render import FIX, deps  # noqa: F401  (deps is a fixture)

SKILL = ROOT / ".claude/skills/clone-motion/SKILL.md"
REQUEST = "Analyse ./input/reference.mp4, adapt to Fernhollow, 20s 9:16, add voiceover, render final"


def skill_chain() -> list[str]:
    text = SKILL.read_text()
    block = re.search(r"<!-- e2e:start -->\s*```bash\n(.*?)```\s*<!-- e2e:end -->", text, re.S)
    assert block, "SKILL.md has no e2e block"
    return [ln for ln in block.group(1).splitlines() if ln.strip() and not ln.lstrip().startswith("#")]


def variables(request: str, brand_dir: str) -> dict:
    """The mapping SKILL.md documents for the example request."""
    video = re.search(r"Analyse (\S+?),", request).group(1)
    secs, aspect = re.search(r"(\d+)s (\d+:\d+)", request).groups()
    return {"VIDEO": video, "NAME": re.sub(r"[^a-z0-9_-]+", "-", os.path.splitext(os.path.basename(video))[0].lower()),
            "BRAND_DIR": brand_dir, "ASPECT": aspect, "FMT": aspect.replace(":", "x"), "DUR_MS": str(int(secs) * 1000)}


def test_skill_documents_the_example_mapping():
    text = SKILL.read_text()
    assert "VIDEO=./input/reference.mp4 NAME=reference" in text and "ASPECT=9:16 FMT=9x16 DUR_MS=20000" in text
    cmds = [ln.split()[1] for ln in skill_chain()]
    assert cmds == ["analyze", "brand", "brand", "storyboard", "validate", "voice", "render", "render",
                    "validate-video", "compare"]
    assert len(text.splitlines()) <= 120


def test_end_to_end_from_natural_language(reference, tmp_path, deps):  # noqa: F811
    work = tmp_path / "ws"
    (work / "input").mkdir(parents=True)
    shutil.copy(reference[0], work / "input/reference.mp4")
    (work / "bin").symlink_to(ROOT / "bin")
    env = {**os.environ, "CM_PROJECTS": str(work / "projects"), **variables(REQUEST, str(FIX))}
    if not os.environ.get("CM_E2E_KOKORO"):
        env["CM_TTS_CMD"] = f"{sys.executable} {ROOT / 'tests/fake_tts.py'}"
    outs = []
    for cmd in skill_chain():
        p = subprocess.run(["bash", "-c", cmd], cwd=work, env=env, capture_output=True, text=True, timeout=1200)
        assert p.returncode == 0, f"{cmd}\n{p.stderr[-1500:]}"
        outs.append(json.loads(p.stdout.strip().splitlines()[-1]))
    by = {}
    for cmd, o in zip(skill_chain(), outs):
        by.setdefault(o["cmd"] if o.get("cmd") != "brand" else cmd.split()[2], []).append(o)
    assert by["analyze"][0]["project"] == "reference" and len(by["analyze"][0]["scenes"]) == 4
    voice = by["voice"][0]
    assert len(voice["segments"]) == 4 and voice["target_ms"] == 20000
    final = by["render"][1]
    assert not final["preview"] and final["audio"] and len(final["audio"]["segments"]) == 4
    v = by["validate-video"][0]
    g = v["got"]
    assert v["ok"], v["errors"]
    assert (g["w"], g["h"], g["codec"], g["audio"], g["audio_codec"]) == (1080, 1920, "h264", True, "aac")
    if not voice["warnings"]:
        assert abs(g["duration_ms"] - 20000) <= 1000 / 30 + 1 and g["frames"] == 600
    cmp_ = by["compare"][0]
    assert cmp_["verdict"]["matched"] >= 3
    report = (work / "projects/reference" / cmp_["report"]).read_text()
    assert "## What matched" in report and "## Only similar" in report
    assert not (work / "projects/reference/render/9x16/reference_9x16.mp4").is_symlink()

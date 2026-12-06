"""M6: install manifests, examples/ (synthetic clip + invented brand), `demo`, `compare --video`."""
import json
import os
import re
import subprocess
import sys
import time

import pytest

from conftest import ROOT
from engine import compare_video as cv
from test_render import CM, deps  # noqa: F401  (deps is a fixture)

EX = ROOT / "examples"


def test_plugin_and_marketplace_point_at_the_skill():
    plugin = json.loads((ROOT / ".claude-plugin/plugin.json").read_text())
    market = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text())
    assert plugin["name"] == "clone-motion" and market["plugins"][0]["name"] == plugin["name"]
    assert market["plugins"][0]["source"] == "./"
    for rel in plugin["skills"]:
        assert rel.startswith("./")                       # `npx skills` and Claude Code only accept ./ paths
        skill = (ROOT / rel / "SKILL.md").read_text()
        name = re.search(r"^name:\s*(\S+)", skill, re.M).group(1)
        assert name == (ROOT / rel).name
    assert os.access(ROOT / "bin/clonemotion", os.X_OK)    # plugin bin/ goes on PATH


def test_readme_documents_both_install_paths_and_hero():
    md = (ROOT / "README.md").read_text()
    assert "npx skills add" in md and "/plugin marketplace add" in md and "/plugin install clone-motion" in md
    hero = re.search(r"!\[[^\]]*\]\(([^)]+\.gif)\)", md)
    assert hero and (ROOT / hero.group(1)).stat().st_size < 4_000_000


def test_example_brand_is_complete_and_invented():
    b = json.loads((EX / "brands/pebblewick/brand.json").read_text())
    paths = [b["logo"]["path"], b["logo"]["path_on_dark"]] + [i["path"] for i in b["images"] + b["product_images"]]
    assert all((EX / "brands/pebblewick" / p).exists() for p in paths)
    assert b["name"] == "Pebblewick" and "example.com" in b["cta"]["url"]


def test_example_clip_matches_its_generator(tmp_path):
    got = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height,nb_frames", "-of", "json", str(EX / "reference.mp4")],
                         capture_output=True, text=True)
    s = json.loads(got.stdout)["streams"][0]
    assert (s["width"], s["height"], int(s["nb_frames"])) == (720, 1280, 300)
    outs = []
    for d in ("a", "b"):                                   # deterministic: two fresh runs are byte-identical
        p = subprocess.run([sys.executable, str(EX / "make_example.py"), "--out", str(tmp_path / d), "--json"],
                           capture_output=True, text=True)
        assert p.returncode == 0, p.stderr
        outs.append(json.loads(p.stdout)["sha1"])
    assert outs[0] == outs[1]


def test_scene_mapping_and_active_beat():
    spec = {"scenes": [{"id": "S1", "t0_ms": {"v": 0}, "t1_ms": {"v": 2000}},
                       {"id": "S2", "t0_ms": {"v": 2000}, "t1_ms": {"v": 6000}}]}
    sb = {"scenes": [{"id": "B1", "template": "t", "ref_scene": "S1"}, {"id": "B2", "template": "t", "ref_scene": "S2"}]}
    planned = [{"start_ms": 0, "boundary_ms": 0}, {"start_ms": 9000, "boundary_ms": 9250}]
    segs = cv.segments(sb, spec, planned, 20000)
    assert [(s["o0"], s["o1"], s["r0"], s["r1"]) for s in segs] == [(0, 9250, 0, 2000), (9250, 20000, 2000, 6000)]
    rows = [{"ref_t": 100, "ref_dur": 400, "out_t": None, "plan_t": 200, "plan_dur": 800, "out_dur": None},
            {"ref_t": 900, "ref_dur": 200, "out_t": 1000, "plan_t": 1000, "plan_dur": 500, "out_dur": 400}]
    r, p = cv._beat(rows, 300, "ref")
    assert r is rows[0] and p == 0.5
    r, p = cv._beat(rows, 50, "out")                       # nothing started yet: first beat at progress 0
    assert r is rows[0] and p == 0.0
    r, p = cv._beat(rows, 1200, "out")
    assert r is rows[1] and p == 0.5


@pytest.fixture(scope="module")
def demo(tmp_path_factory, deps):  # noqa: F811
    root = tmp_path_factory.mktemp("demo")
    env = {**os.environ, "CM_PROJECTS": str(root)}
    env.pop("CM_TTS_CMD", None)
    t0 = time.monotonic()
    p = subprocess.run([CM, "demo", "--json"], env=env, capture_output=True, text=True, timeout=600)
    wall = time.monotonic() - t0
    assert p.returncode == 0, p.stderr[-1500:]
    return {"env": env, "pdir": root / "demo", "out": json.loads(p.stdout), "wall": wall}


def test_demo_runs_analyse_adapt_preview_under_two_minutes(demo):
    out = demo["out"]
    assert [s["step"] for s in out["steps"]] == ["analyze", "brand init", "brand validate", "storyboard", "validate",
                                                 "render --preview"]
    assert demo["wall"] < 120 and not (demo["pdir"] / "audio/voice.json").exists()
    v = subprocess.run([CM, "validate-video", str(demo["pdir"] / out["preview"]), "--json"], env=demo["env"],
                       capture_output=True, text=True)
    got = json.loads(v.stdout)
    assert got["ok"] and (got["got"]["w"], got["got"]["h"], got["got"]["audio"]) == (480, 854, False)
    again = subprocess.run([CM, "demo", "--json"], env=demo["env"], capture_output=True, text=True, timeout=120)
    assert json.loads(again.stdout)["total_s"] < 10                     # everything cached


def test_compare_video_is_square_short_split_screen(demo):
    p = subprocess.run([CM, "compare", "demo", "--preview", "--video", "--json"], env=demo["env"],
                       capture_output=True, text=True, timeout=900)
    assert p.returncode == 0, p.stderr[-1500:]
    vid = json.loads(p.stdout)["video"]
    mp4, gif = demo["pdir"] / vid["mp4"], demo["pdir"] / vid["gif"]
    v = json.loads(subprocess.run([CM, "validate-video", str(mp4), "--w", "1080", "--h", "1080", "--fps", "30",
                                   "--json"], env=demo["env"], capture_output=True, text=True).stdout)
    assert v["ok"], v["errors"]
    assert v["got"]["duration_ms"] <= 15000 and gif.stat().st_size > 0
    again = subprocess.run([CM, "compare", "demo", "--preview", "--video", "--json"], env=demo["env"],
                           capture_output=True, text=True, timeout=900)
    assert json.loads(again.stdout)["video"]["cached"] is True


def test_release_files_and_gsap_not_committed():
    tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout.splitlines()
    if not tracked:
        pytest.skip("not a git checkout")
    assert not [f for f in tracked if re.search(r"(^|/)gsap(\.min)?\.js$", f) or f.startswith("engine/vendor/")]
    for f in ("LICENSE", "THIRD_PARTY_LICENSES.md", "CONTRIBUTING.md", "CODE_OF_CONDUCT.md", "SECURITY.md",
              ".github/workflows/ci.yml", ".github/pull_request_template.md", "package-lock.json"):
        assert (ROOT / f).exists(), f
    assert "Balajiig" in (ROOT / "LICENSE").read_text() and "MIT License" in (ROOT / "LICENSE").read_text()
    assert "## Known limitations" in (ROOT / "README.md").read_text()
    pkg = json.loads((ROOT / "package.json").read_text())
    assert pkg["license"] == "MIT" and "gsap" in pkg["dependencies"]

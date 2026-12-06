"""End-to-end: init / analyze / status / inspect on the synthetic reference, caching and error exits."""
import json
import os
import subprocess

import pytest

from conftest import ROOT

cv2 = pytest.importorskip("cv2")
CM = str(ROOT / "bin/clonemotion")
STAGES = ["metadata", "frames", "scenes", "sheets", "beats", "colors", "motion", "text", "spec"]


def cm(env, *args):
    p = subprocess.run([CM, *args, "--json"], capture_output=True, text=True, env=env, timeout=300)
    return p.returncode, (json.loads(p.stdout) if p.stdout.strip() else None), p.stderr


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    return {**os.environ, "CM_PROJECTS": str(tmp_path_factory.mktemp("projects"))}


@pytest.fixture(scope="module")
def first(env, reference):
    code, out, err = cm(env, "analyze", str(reference[0]), "--project", "fx")
    assert code == 0, err
    return out


def pdir(env):
    return os.path.join(env["CM_PROJECTS"], "fx")


def mtimes(env):
    root = pdir(env)
    return {os.path.join(d, f): os.stat(os.path.join(d, f)).st_mtime_ns
            for d, _, fs in os.walk(root) for f in fs if f != "manifest.json"}


def test_first_run_computes_everything(first, env):
    assert first["computed"] == STAGES and first["cached"] == []
    assert len(first["scenes"]) == 4 and len(first["sheets"]) == 3
    for f in ("analysis/meta.json", "analysis/palette.json", "analysis/scenes.json", "analysis/elements.json",
              "analysis/text.json", "analysis/motion-spec.json", "analysis/scenes.md", "input/reference.mp4",
              "manifest.json"):
        assert os.path.exists(os.path.join(pdir(env), f)), f


def test_outputs_respect_limits(first, env):
    for s in first["sheets"]:
        assert cv2.imread(os.path.join(pdir(env), s)).shape[1] <= 1600
    frames = os.listdir(os.path.join(pdir(env), "analysis/frames"))
    assert len(frames) == 4
    for f in frames:
        assert cv2.imread(os.path.join(pdir(env), "analysis/frames", f)).shape[1] <= 960


def test_scene_table_in_summary(first):
    assert [x[0] for x in first["scenes"]] == ["S1", "S2", "S3", "S4"]
    assert [x[3] for x in first["scenes"]] == ["start", "cut", "fade", "cut"]


def test_palette_recovers_backgrounds(first, env):
    pal = json.loads(open(os.path.join(pdir(env), "analysis/palette.json")).read())
    got = [tuple(int(p["hex"][i:i + 2], 16) for i in (1, 3, 5)) for p in pal["global"][:4]]
    for want in ("#14213d", "#e76f51", "#2a9d8f", "#3d348b"):
        w = tuple(int(want[i:i + 2], 16) for i in (1, 3, 5))
        assert min(sum(abs(a - b) for a, b in zip(g, w)) for g in got) < 20, want
    assert len(pal["samples"]) == 96 and all(len(s["c"]) <= 5 for s in pal["samples"])


def test_second_run_is_cache_hit_without_recompute(first, env, reference):
    before = mtimes(env)
    code, out, _ = cm(env, "analyze", str(reference[0]), "--project", "fx")
    assert code == 0 and out["computed"] == [] and out["cached"] == STAGES
    assert mtimes(env) == before                                  # nothing rewritten


def test_cache_hit_in_process_never_calls_compute(first, env, reference, monkeypatch):
    from engine.analyzer import elements, metadata, pipeline, sampling, scenes, spec, text
    monkeypatch.setenv("CM_PROJECTS", env["CM_PROJECTS"])

    def boom(*a, **k):
        raise AssertionError("recomputed")
    for mod, fn in ((metadata, "probe"), (sampling, "decode_samples"), (sampling, "grab_frame"),
                    (scenes, "detect"), (elements, "analyze_scene"), (text, "regions"), (spec, "build")):
        monkeypatch.setattr(mod, fn, boom)
    out = pipeline.analyze(str(reference[0]), "fx")
    assert out["computed"] == []


def test_status_done_then_stale(first, env, reference):
    code, out, _ = cm(env, "status", "fx")
    assert code == 0 and {r["status"] for r in out["stages"]} == {"done"}
    mpath = os.path.join(pdir(env), "manifest.json")
    m = json.load(open(mpath))
    m["stages"]["sheets"]["key"] = "0" * 16
    json.dump(m, open(mpath, "w"))
    _, out, _ = cm(env, "status", "fx")
    assert {r["stage"]: r["status"] for r in out["stages"]}["sheets"] == "stale"
    _, out, _ = cm(env, "analyze", str(reference[0]), "--project", "fx")
    assert out["computed"] == ["sheets"]                              # only the stale stage reruns
    os.remove(os.path.join(pdir(env), "analysis/palette.json"))
    _, out, _ = cm(env, "status", "fx")
    assert {r["stage"]: r["status"] for r in out["stages"]}["colors"] == "missing"
    _, out, _ = cm(env, "analyze", str(reference[0]), "--project", "fx")
    assert out["computed"] == ["colors"]


def test_force_is_deterministic(first, env, reference):
    an = os.path.join(pdir(env), "analysis")
    before = {f: open(os.path.join(an, f), "rb").read()
              for f in ("meta.json", "palette.json", "scenes.json", "elements.json", "motion-spec.json")}
    code, out, _ = cm(env, "analyze", str(reference[0]), "--project", "fx", "--force")
    assert code == 0 and out["computed"] == STAGES
    assert {f: open(os.path.join(an, f), "rb").read() for f in before} == before


def test_inspect_summary_and_scene(first, env):
    code, out, _ = cm(env, "inspect", "fx")
    assert code == 0 and out["video"]["dur_ms"] == 12000 and len(out["scenes"]) == 4
    assert len(json.dumps(out)) < 2000                                # compact
    code, out, _ = cm(env, "inspect", "fx", "--scene", "S2")
    assert code == 0 and out["scene"]["id"] == "S2" and out["scene"]["transition_in"]["type"] == "cut"
    assert len(out["scene"]["elements"]) == 2 and len(json.dumps(out)) < 1500
    code, out, _ = cm(env, "inspect", "fx", "--scene", "S9")
    assert code == 1 and out["error"]["code"] == "not_found"


def test_init_idempotent(env):
    c1, o1, _ = cm(env, "init", "fresh")
    c2, o2, _ = cm(env, "init", "fresh")
    assert (c1, o1["cached"], c2, o2["cached"]) == (0, False, 0, True)
    m = json.load(open(os.path.join(env["CM_PROJECTS"], "fresh", "manifest.json")))
    assert m["v"] == "manifest/1" and m["input"] is None and m["stages"] == {}
    for d in ("input", "analysis", "brand", "storyboard", "scenes", "audio", "render", "cache"):
        assert os.path.isdir(os.path.join(env["CM_PROJECTS"], "fresh", d))


def test_errors_and_exit_codes(env, tmp_path):
    code, out, _ = cm(env, "analyze", str(tmp_path / "nope.mp4"), "--project", "fx")
    assert code == 1 and out["error"]["code"] == "not_found"
    bad = tmp_path / "bad.mp4"
    bad.write_text("not a video")
    code, out, _ = cm(env, "analyze", str(bad), "--project", "badvid")
    assert code == 1 and out["error"]["code"] == "bad_video"
    code, out, _ = cm(env, "status", "ghost")
    assert code == 1 and out["error"]["code"] == "not_found" and "init" in out["error"]["fix"]
    code, out, _ = cm(env, "init", "Bad Name!")
    assert code == 2 and out["error"]["code"] == "usage"
    code, out, _ = cm(env, "analyze")
    assert code == 2

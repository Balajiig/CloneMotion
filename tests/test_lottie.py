"""Lottie input: keyframes, bezier handles, fr and ip/op are read exactly and land in the spec as measured, conf 1.0."""
import json
import os
import subprocess
import zipfile

import pytest

from conftest import ROOT
from engine.analyzer import lottie

CM = str(ROOT / "bin/clonemotion")
FR = 30


def bez(x1, y1, x2, y2):
    """Out handle (on keyframe k) and in handle (on keyframe k+1) of one segment."""
    return {"o": {"x": [x1], "y": [y1]}}, {"i": {"x": [x2], "y": [y2]}}


def kf(t, s, out=None, inn=None, hold=False):
    k = {"t": t, "s": s if isinstance(s, list) else [s]}
    if out:
        k.update(out)
    if inn:
        k.update(inn)
    if hold:
        k["h"] = 1
    return k


def anim(*kfs):
    return {"a": 1, "k": list(kfs)}


def const(v):
    return {"a": 0, "k": v}


def ks(o=None, p=None, s=None, a=None, r=None):
    return {"o": o or const(100), "p": p or const([960, 540, 0]), "s": s or const([100, 100, 100]),
            "a": a or const([0, 0, 0]), "r": r or const(0)}


def doc():
    """Ground truth (comp 1920x1080 @30, 0-90 f = 3000 ms, marker at f45 -> scenes 0-1500, 1500-3000):
    L1 text: fade 0->100 f6-f18 power2.out          -> entry fade t0 200 dur 400
    L2 rect 200x100: slides in from off-frame left f0-f15 expo.out; fades out f75-f90 power1.in
    L3 ellipse 100x100 at (1400, 300): pop, scale 0->110 f30-36 bezier(0.2,0.6,0.4,1), 110->100 f36-42 linear
    L5 path: drawn (trim end 0->100) f50-f70 linear, layer in at f45 -> scene S2
    L9 solid #102030 1920x1080: background (bottom)"""
    o1, i1 = bez(0.33, 1, 0.68, 1)            # power2.out
    o2, i2 = bez(0.16, 1, 0.3, 1)             # expo.out
    o3, i3 = bez(0.11, 0, 0.5, 0)             # power1.in
    o4, i4 = bez(0.2, 0.6, 0.4, 1)            # not a GSAP ease -> cubic-bezier
    rect = {"ty": "gr", "it": [{"ty": "rc", "s": const([200, 100]), "p": const([0, 0]), "r": const(0)},
                               {"ty": "fl", "c": const([1, 0.5, 0, 1]), "o": const(100)}]}
    ell = {"ty": "gr", "it": [{"ty": "el", "s": const([100, 100]), "p": const([0, 0])},
                              {"ty": "fl", "c": const([0, 0.5, 1, 1]), "o": const(100)}]}
    path = {"ty": "gr", "it": [{"ty": "sh", "ks": const({"c": False, "v": [[0, 0], [300, 0]], "i": [[0, 0], [0, 0]],
                                                         "o": [[0, 0], [0, 0]]})},
                               {"ty": "st", "c": const([1, 1, 1, 1]), "w": const(6)},
                               {"ty": "tm", "s": const(0), "e": anim(kf(50, 0, *bez(0, 0, 1, 1)[:1]),
                                                                     kf(70, 100, None, bez(0, 0, 1, 1)[1])), "o": const(0)}]}
    return {"v": "5.7.0", "fr": FR, "ip": 0, "op": 90, "w": 1920, "h": 1080, "nm": "fixture",
            "markers": [{"tm": 45, "cm": "two", "dr": 0}],
            "layers": [
                {"ind": 1, "ty": 5, "nm": "title", "ip": 0, "op": 90, "st": 0,
                 "ks": ks(o=anim(kf(6, 0, o1), kf(18, 100, None, i1))),
                 "t": {"d": {"k": [{"s": {"s": 96, "t": "NEVER COPY ME", "j": 2, "f": "Inter"}, "t": 0}]}}},
                {"ind": 2, "ty": 4, "nm": "bar", "ip": 0, "op": 90, "st": 0, "shapes": [rect],
                 "ks": ks(p=anim(kf(0, [-200, 540, 0], o2), kf(15, [960, 540, 0], None, i2)),
                          o=anim(kf(75, 100, o3), kf(90, 0, None, i3)))},
                {"ind": 3, "ty": 4, "nm": "dot", "ip": 30, "op": 90, "st": 0, "shapes": [ell],
                 "ks": ks(p=const([1400, 300, 0]),
                          s=anim(kf(30, [0, 0, 100], o4), kf(36, [110, 110, 100], {"o": {"x": [0], "y": [0]}}, i4),
                                 kf(42, [100, 100, 100], None, {"i": {"x": [1], "y": [1]}})))},
                {"ind": 5, "ty": 4, "nm": "line", "ip": 45, "op": 90, "st": 0, "shapes": [path], "ks": ks()},
                {"ind": 7, "ty": 3, "nm": "null", "ip": 0, "op": 90, "st": 0, "ks": ks()},
                {"ind": 9, "ty": 1, "nm": "bg", "ip": 0, "op": 90, "st": 0, "sw": 1920, "sh": 1080, "sc": "#102030",
                 "ks": ks(a=const([960, 540, 0]))}]}


def test_ease_names():
    assert lottie.ease_name(*[h[k] for h, k in zip(bez(0.33, 1, 0.68, 1), ("o", "i"))]) == "power2.out"
    assert lottie.ease_name({"x": 0.2, "y": 0.6}, {"x": 0.4, "y": 1}) == "cubic-bezier(0.2,0.6,0.4,1)"
    assert lottie.ease_name({"x": [0.3], "y": [0.3]}, {"x": [0.7], "y": [0.7]}) == "linear"
    assert lottie.ease_name(None, None, hold=True) == "steps(1)"


def test_parse_and_spec_ground_truth():
    an = lottie.parse(doc())
    assert (an["fr"], an["w"], an["h"], an["dur_ms"], an["frames"]) == (30.0, 1920, 1080, 3000.0, 90)
    assert an["markers"] == [[1500.0, "two"]]
    L = {x["ind"]: x for x in an["layers"]}
    assert L[1]["tracks"]["o"] == [[200.0, 600.0, [0.0], [100.0], "power2.out"]]
    assert "NEVER" not in json.dumps(an)                     # text strings are never read into the analysis
    assert L[3]["tracks"]["s"][0][4] == "cubic-bezier(0.2,0.6,0.4,1)" and L[3]["tracks"]["s"][1][4] == "linear"
    meta = {"vkey": "0" * 40, "file": "input/fixture.json"}
    spec, warnings = lottie.to_spec(an, meta, {})
    assert warnings == []
    assert [(s["id"], s["t0_ms"]["v"], s["t1_ms"]["v"]) for s in spec["scenes"]] == [("S1", 0.0, 1500.0), ("S2", 1500.0, 3000.0)]
    s1, s2 = spec["scenes"]
    assert s1["bg"]["colors"] == {"v": ["#102030"], "src": "measured", "conf": 1.0, "note": "solid layer 9",
                                  "origin": "lottie"}
    els = {e["id"]: e for e in s1["elements"]}
    assert set(els) == {"S1.L1", "S1.L2", "S1.L3"}           # bg solid and null layer are not elements
    e1 = els["S1.L1"]["entry"]
    assert (e1["type"]["v"], e1["t0"]["v"], e1["dur"]["v"], e1["ease"]["v"]) == ("fade", 200.0, 400.0, "power2.out")
    assert all(e1[k]["src"] == "measured" and e1[k]["conf"] == 1.0 for k in e1)
    assert els["S1.L1"]["text"]["align"]["v"] == "center" and els["S1.L1"]["text"]["content"]["v"] == ""
    e2, x2 = els["S1.L2"]["entry"], els["S1.L2"]["exit"]
    assert (e2["type"]["v"], e2["dir"]["v"], e2["t0"]["v"], e2["dur"]["v"], e2["ease"]["v"]) == ("slide", "right", 0.0, 500.0, "expo.out")
    assert (x2["type"]["v"], x2["t0"]["v"], x2["dur"]["v"], x2["ease"]["v"]) == ("fade", 2500.0, 500.0, "power1.in")
    assert els["S1.L2"]["bbox_norm"]["v"] == [round(860 / 1920, 4), 0.4537, round(200 / 1920, 4), round(100 / 1080, 4)]
    assert [p["t"] for p in els["S1.L2"]["path"]] == [0.0, 500.0]
    e3 = els["S1.L3"]["entry"]
    assert (e3["type"]["v"], e3["dir"]["v"], e3["t0"]["v"], e3["dur"]["v"]) == ("pop", "none", 1000.0, 400.0)
    assert e3["ease"]["v"] == "cubic-bezier(0.2,0.6,0.4,1)" and e3["ease"]["src"] == "inferred"   # 2-segment chain
    assert els["S1.L3"]["bbox_norm"]["v"] == [round(1350 / 1920, 4), round(250 / 1080, 4), round(100 / 1920, 4), round(100 / 1080, 4)]
    e5 = s2["elements"][0]
    assert e5["id"] == "S2.L5" and (e5["entry"]["type"]["v"], e5["entry"]["t0"]["v"], e5["entry"]["dur"]["v"],
                                    e5["entry"]["ease"]["v"]) == ("draw", 1666.67, 666.66, "linear")
    assert spec["palette"][0]["hex"]["v"] in {"#102030", "#ff8000", "#0080ff"}


def _leaves(obj):
    if isinstance(obj, dict):
        if {"src", "conf"} <= obj.keys():
            yield obj
        else:
            for x in obj.values():
                yield from _leaves(x)
    elif isinstance(obj, list):
        for x in obj:
            yield from _leaves(x)


def test_origin_marks_measured_lottie_values_only():
    spec, _ = lottie.to_spec(lottie.parse(doc()), {"vkey": "0" * 40, "file": "input/f.json"}, {})
    leaves = list(_leaves({k: spec[k] for k in ("video", "palette", "scenes")}))
    assert all(x.get("origin") == "lottie" for x in leaves if x["src"] == "measured")
    assert not any("origin" in x for x in leaves if x["src"] != "measured")
    assert any(x["src"] != "measured" for x in leaves)


def test_spec_validates_with_and_without_origin():
    from engine import validate
    pytest.importorskip("jsonschema")
    spec, _ = lottie.to_spec(lottie.parse(doc()), {"vkey": "0" * 40, "file": "input/f.json"}, {})
    assert validate.validate_spec(spec) == []
    for x in _leaves(spec):
        x.pop("origin", None)
    assert not any("origin" in x for x in _leaves(spec))
    assert validate.validate_spec(spec) == []             # origin is optional: older specs stay valid
    bad = json.loads(json.dumps(spec))
    bad["video"]["w"]["origin"] = "video"
    assert validate.validate_spec(bad) != []


def test_not_lottie(tmp_path):
    p = tmp_path / "x.json"
    p.write_text('{"hello": 1}')
    with pytest.raises(lottie.CliError) as e:
        lottie.load(p)
    assert e.value.code == "bad_input"


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    return {**os.environ, "CM_PROJECTS": str(tmp_path_factory.mktemp("projects"))}


def cm(env, *args):
    p = subprocess.run([CM, *args, "--json"], capture_output=True, text=True, env=env, timeout=120)
    return p.returncode, (json.loads(p.stdout) if p.stdout.strip() else None), p.stderr


def test_cli_json_and_dotlottie(env, tmp_path):
    src = tmp_path / "anim.json"
    src.write_text(json.dumps(doc()))
    code, out, err = cm(env, "analyze", str(src), "--project", "lt")
    assert code == 0, err
    assert out["kind"] == "lottie" and out["computed"] == ["lottie", "spec"] and out["sheets"] == []
    assert out["scenes"] == [["S1", 0.0, 1500.0, "start"], ["S2", 1500.0, 3000.0, "cut"]]
    code, again, _ = cm(env, "analyze", str(src), "--project", "lt")
    assert code == 0 and again["computed"] == [] and again["cached"] == ["lottie", "spec"]
    code, st, _ = cm(env, "status", "lt")
    assert [(r["stage"], r["status"]) for r in st["stages"]] == [("lottie", "done"), ("spec", "done")]
    code, bt, _ = cm(env, "beats", "lt")
    assert code == 1 and bt["error"]["code"] == "not_supported"
    code, ins, _ = cm(env, "inspect", "lt", "--scene", "S1")
    assert code == 0 and ins["scene"]["elements"][0]["entry"].startswith("fade 200.0+400.0 power2.out")
    code, v, err = cm(env, "validate", "lt")
    assert code == 3 or v["files"][0]["ok"], v               # 3 = jsonschema not installed
    z = tmp_path / "anim.lottie"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("manifest.json", json.dumps({"animations": [{"id": "main"}]}))
        f.writestr("animations/main.json", json.dumps(doc()))
    code, out2, err = cm(env, "analyze", str(z), "--project", "lt2")
    assert code == 0, err
    a = json.load(open(os.path.join(env["CM_PROJECTS"], "lt", "analysis", "motion-spec.json")))
    b = json.load(open(os.path.join(env["CM_PROJECTS"], "lt2", "analysis", "motion-spec.json")))
    assert a["scenes"] == b["scenes"]


def test_manifest_without_kind_is_video(tmp_path, monkeypatch):
    """Manifests written before input.kind existed still validate and are treated as video projects."""
    pytest.importorskip("jsonschema")
    from engine import project as proj
    from engine.analyzer import pipeline as pl
    from engine.common import CliError
    monkeypatch.setenv("CM_PROJECTS", str(tmp_path))
    proj.init("old")
    pdir, m = proj.load("old")
    (pdir / "input" / "clip.mp4").write_bytes(b"\0" * 64)
    m["input"] = {"file": "input/clip.mp4", "vkey": "1" * 40, "size": 64}          # no "kind"
    proj.save(pdir, m)                                                              # validates against the schema
    assert [r["stage"] for r in pl.status("old")["stages"]] == list(pl.STAGES)
    m["input"]["kind"] = "lottie"
    proj.validate(m)
    m["input"]["kind"] = "gif"
    with pytest.raises(CliError):
        proj.validate(m)

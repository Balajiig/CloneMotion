import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


@pytest.fixture(scope="session")
def reference(tmp_path_factory):
    """Generate the synthetic reference once per session; returns (video, truth_path, summary)."""
    import json
    out = tmp_path_factory.mktemp("ref")
    p = subprocess.run([sys.executable, str(ROOT / "tests/fixtures/make_reference.py"), "--out", str(out), "--json"],
                       capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, p.stderr
    s = json.loads(p.stdout)
    return Path(s["video"]), Path(s["truth"]), s


@pytest.fixture(scope="session")
def analyzed(tmp_path_factory, reference):
    """The fixture reference analysed once per session into project 'rv' (tests must restore what they change)."""
    import json
    import os
    env = {**os.environ, "CM_PROJECTS": str(tmp_path_factory.mktemp("p"))}
    p = subprocess.run([str(ROOT / "bin/clonemotion"), "analyze", str(reference[0]), "--project", "rv", "--json"],
                       env=env, capture_output=True, text=True, timeout=600)
    assert p.returncode == 0, p.stderr
    pdir = os.path.join(env["CM_PROJECTS"], "rv")
    load = lambda f: json.load(open(os.path.join(pdir, "analysis", f)))
    truth = json.loads(reference[1].read_text())
    return {"env": env, "pdir": pdir, "load": load, "truth": truth}

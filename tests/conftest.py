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

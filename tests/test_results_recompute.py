"""The published relevance results follow from the per-topic counts."""
import subprocess
import sys
from pathlib import Path


def test_every_published_value_is_reproduced():
    script = Path(__file__).resolve().parents[1] / "results" / "recompute.py"
    run = subprocess.run([sys.executable, str(script)], capture_output=True, text=True)
    assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
    assert " 0 differences" in run.stdout

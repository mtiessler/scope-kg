"""The browser build returns the same JSON as the pipeline with the real libraries."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "demo")]

import run as demo  # noqa: E402

QUERIES = [
    {"template": "expert_finding", "question": "q", "topic": "machine learning"},
    {"template": "expert_finding", "question": "q", "topic": "reproducible workflows"},
    {"template": "latent_collab", "question": "q", "topic": "catalysis", "unit": "Faculty of Technical Chemistry"},
    {"template": "tech_transfer", "question": "q"},
]
PROBE = """
import json, sys
sys.path[:0] = {paths!r}
import browser_api
browser_api.start({merged!r})
out = [json.loads(browser_api.handle("POST", "/query", json.dumps(q))) for q in {queries!r}]
out.append(json.loads(browser_api.handle("GET", "/units?template=tech_transfer", "")))
import pydantic
assert pydantic.__file__.endswith("stubs/pydantic.py")
print(json.dumps(out))
"""


def test_stand_ins_do_not_change_the_answers(tmp_path):
    merged = demo.build(tmp_path)
    here = ROOT / "demo" / "browser"
    code = PROBE.format(paths=[str(ROOT), str(ROOT / "demo"), str(here), str(here / "stubs")], merged=str(merged), queries=QUERIES)
    # -S keeps the installed packages out, as in the browser
    run = subprocess.run([sys.executable, "-S", "-c", code], capture_output=True, text=True, cwd=tmp_path)
    assert run.returncode == 0, run.stderr[-2000:]
    *answers, units = json.loads(run.stdout)
    qp = demo.pipeline(merged)
    for q, got in zip(QUERIES, answers):
        assert got["status"] == 200
        assert got["body"] == json.loads(qp.run(**{"topic": None, "unit": None, **q}).model_dump_json())
    assert units["body"]["units"]

"""The four API endpoints as plain functions, for Pyodide (see worker.mjs)."""
import json
from pathlib import Path

import api.pipeline as pipeline_module


class _Serial:
    """The browser build of Python has no threads."""

    def __init__(self, **_):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    map = staticmethod(map)


def start(merged: str):
    import run as demo
    pipeline_module.ThreadPoolExecutor = _Serial
    global _qp
    _qp = demo.pipeline(Path(merged))


def handle(method: str, path: str, body: str) -> str:
    """Return JSON {status, body}, with the bodies that api/main.py returns."""
    try:
        return json.dumps({"status": 200, "body": _route(method, path, body)})
    except KeyError as exc:
        return json.dumps({"status": 404, "body": {"detail": f"Not found: {exc}"}})
    except Exception as exc:  # the interface shows this as a failed query
        return json.dumps({"status": 500, "body": {"detail": str(exc)}})


def _route(method: str, path: str, body: str):
    if path == "/health":
        return {"status": "ok", "neo4j": True, "opensearch": True}
    if path == "/templates":
        return {"templates": [
            {"id": "latent_collab", "label": "Latent Collaboration", "description": "", "parameters": ["topic", "unit"]},
            {"id": "expert_finding", "label": "Expert Finding", "description": "", "parameters": ["topic", "unit"]},
            {"id": "tech_transfer", "label": "Technology Transfer", "description": "", "parameters": ["unit"]},
        ]}
    if path == "/units":
        return {"units": _qp._neo4j.list_units()}
    if path == "/units?template=tech_transfer":
        units = _qp._neo4j.list_units()
        counts = _qp.tech_transfer_unit_counts([u["label"] for u in units])
        kept = [{**u, "tech_transfer_count": counts[u["label"]]} for u in units if counts.get(u["label"], 0) > 0]
        kept.sort(key=lambda u: (-u["tech_transfer_count"], u["label"]))
        total = len(_qp._select_tech_transfer_rows(_qp._tech_transfer_chain_rows()))
        return {"template": "tech_transfer", "tech_transfer_total": total, "max_answers": pipeline_module._TECH_TRANSFER_MAX_ANSWERS, "units": kept}
    if path == "/query" and method == "POST":
        q = json.loads(body)
        return _qp.run(template=q["template"], question=q["question"], topic=q.get("topic"), unit=q.get("unit"), expert_threshold=q.get("expert_threshold")).model_dump()
    raise KeyError(path)

#!/usr/bin/env python3
"""Run SCOPE end to end on the synthetic university, without any database.

    python demo/run.py            generate data, run the funnel, score it, answer three queries
    python demo/run.py --serve    the same, then serve the API on http://localhost:8000

The funnel (merging/) and the query pipeline (api/) are the real code. Only
Neo4j and OpenSearch are replaced by the in-memory classes of memory_graph.py.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(ROOT), str(HERE)]

from generate_university import ROOT_AFFILIATION, generate  # noqa: E402

EXAMPLES = [
    ("expert_finding", "machine learning", None),
    ("latent_collab", "deep learning", "Faculty of Informatics"),
    ("tech_transfer", None, None),
]


def build(data: Path, mode: str = "moderate") -> Path:
    """Generate the raw files, rebuild the organizational domain and run the funnel."""
    raw = data / "raw"
    print("generated:", generate(raw))
    env = {**os.environ, "MERGING_RAW_ROOT": str(raw), "MERGING_OUT_ROOT_BASE": str(data / "merged"),
           "SCOPE_ROOT_AFFILIATION_ID": ROOT_AFFILIATION, "SCOPE_EMAIL_DOMAIN": "example.org", "MPLBACKEND": "Agg"}
    for args in (["merging.rebuild_org_sch_from_subdirs"], ["merging.main", "--mode", mode]):
        done = subprocess.run([sys.executable, "-m", *args], cwd=ROOT, env=env, capture_output=True, text=True)
        if done.returncode:
            raise SystemExit(done.stdout[-3000:] + done.stderr[-3000:])
    return data / "merged" / f"common_{mode}"


def score(merged: Path, truth_file: Path) -> dict:
    """Pairwise precision and recall of the funnel against the known identities."""
    truth = {(r["source"], r["source_id"]): r["person"] for r in csv.DictReader(truth_file.open(encoding="utf-8"))}
    clusters = defaultdict(list)
    for row in csv.DictReader((merged / "nodes" / "000_Person_nodes.csv").open(encoding="utf-8")):
        for s in json.loads(row["source_ids"]):
            if (s["source"], s["id"]) in truth:
                clusters[row["id"]].append(truth[(s["source"], s["id"])])
    pairs = lambda n: n * (n - 1) // 2  # noqa: E731
    predicted = sum(pairs(len(c)) for c in clusters.values())
    correct = sum(pairs(n) for c in clusters.values() for n in Counter(c).values())
    possible = sum(pairs(n) for n in Counter(p for c in clusters.values() for p in c).values())
    return {"records": sum(map(len, clusters.values())), "persons_after_merge": len(clusters), "persons_true": len(set(truth.values())),
            "pair_precision": round(correct / predicted, 3), "pair_recall": round(correct / possible, 3)}


def pipeline(merged: Path):
    """The API's QueryPipeline on the in-memory graph."""
    from api.config import get_settings
    from api.pipeline import QueryPipeline
    from memory_graph import MemoryGraph, MemorySearch

    qp = QueryPipeline.__new__(QueryPipeline)
    qp._settings = get_settings()
    qp._neo4j = MemoryGraph(merged)
    qp._os = MemorySearch(qp._neo4j)
    from reasoning.engine import RuleEngine
    qp._engine = RuleEngine(expert_threshold=qp._settings.expert_threshold)
    qp._encode = lambda text: None  # no embedding model: keyword search only
    return qp


def serve(qp, port: int) -> None:
    import uvicorn

    import api.main as main
    main.QueryPipeline = lambda settings: qp
    uvicorn.run(main.app, host="127.0.0.1", port=port, log_level="warning")


def cli() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", type=Path, default=HERE / "data")
    ap.add_argument("--mode", choices=["conservative", "moderate", "aggressive"], default="moderate")
    ap.add_argument("--serve", action="store_true")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args()
    merged = build(args.data, args.mode)
    print("funnel:   ", score(merged, args.data / "truth_persons.csv"))
    qp = pipeline(merged)
    for template, topic, unit in EXAMPLES:
        r = qp.run(template=template, question=f"{template} {topic or ''}", topic=topic, unit=unit)
        print(f"\n{template} | topic={topic} | unit={unit} | {r.answer_count} answers, strategy {r.retrieval.strategy}")
        for a in r.answers[:3]:
            print("   ", a["fact"])
    if args.serve:
        print(f"\nAPI on http://localhost:{args.port} (interactive docs at /docs). Stop with Ctrl+C.")
        serve(qp, args.port)


if __name__ == "__main__":
    cli()

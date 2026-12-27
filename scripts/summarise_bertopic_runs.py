#!/usr/bin/env python3
"""Summarise the stored BERTopic runs and check whether topics are in the live graph.

Reads every data/pipeline_runs/*/03_clustering/*/topic_results.csv (outlier =
legacy_topic_id -1, the raw BERTopic outlier label) and queries Neo4j for Topic
nodes and topic relationships. Usage:
    python scripts/summarise_bertopic_runs.py --out <artefact.json>
"""
from __future__ import annotations

import argparse
import json
import os
import time
from collections import Counter
from pathlib import Path

import pandas as pd
from neo4j import GraphDatabase

REPO = Path(__file__).resolve().parents[1]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    runs = []
    for f in sorted((REPO / "data" / "pipeline_runs").glob("*/03_clustering/*/topic_results.csv")):
        t = pd.read_csv(f)
        raw = t["legacy_topic_id"] if "legacy_topic_id" in t.columns else t["topic_id"]
        runs.append({
            "run": str(f.relative_to(REPO)),
            "documents": int(len(t)),
            "entity_types": dict(Counter(t["entity_type"])),
            "topics_excluding_outlier": int(raw[raw != -1].nunique()),
            "outlier_documents": int((raw == -1).sum()),
            "outlier_rate": round(float((raw == -1).mean()), 4),
        })

    live_run = REPO / "data" / "pipeline_runs" / "20260301_154645" / "03_clustering"
    live_files = [str(p.relative_to(REPO)) for p in live_run.rglob("*") if p.is_file()] if live_run.exists() else []

    drv = GraphDatabase.driver(os.getenv("NEO4J_URI", "bolt://localhost:7687"),
                               auth=(os.getenv("NEO4J_USER", "neo4j"), os.getenv("NEO4J_PASSWORD", "12345678")))
    with drv.session() as s:
        topic_nodes = s.run("MATCH (n:Topic) RETURN count(n) AS c").single()["c"]
        rel_types = [r["t"] for r in s.run("CALL db.relationshipTypes() YIELD relationshipType AS t RETURN t")]
    drv.close()

    out = {
        "experiment": "stored BERTopic runs vs live graph",
        "generated": time.strftime("%Y-%m-%d"),
        "script": "SCOPE/scripts/summarise_bertopic_runs.py",
        "runs": runs,
        "live_build_run_clustering_files": live_files,
        "live_graph_topic_nodes": int(topic_nodes),
        "live_graph_topic_relationship_types": [t for t in rel_types if "TOPIC" in t.upper()],
    }
    Path(args.out).write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()

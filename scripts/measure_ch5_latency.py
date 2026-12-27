#!/usr/bin/env python3
"""
Interleaved latency measurement for SCOPE and the two BM25 baselines.

The evaluation reports also time each system, but sequentially: SCOPE's 16
calls for a query, then the baselines'.  On a shared machine a background job
can then land on one system and not the other.  Here every round executes
SCOPE (HTTP API), B-text and B-text+kw back to back, in an order rotated per
round, so all three see the same machine state.  Protocol per system and
query: 1 warm-up round (discarded) + ``--runs`` timed rounds; mean and
population standard deviation.  The 1-minute load average is recorded before
and after each query so contention is visible in the artefact.

Usage:
    ./.venv/bin/python scripts/measure_ch5_latency.py --runs 15 \
        --output ../master-thesis-dissertation/artefacts/ch5_latency_20261008.json
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bm25_baseline as bm25  # noqa: E402
from evaluate_rectorkg_current import (QUERY_SUITE, call_api, extract_api_answers,  # noqa: E402
                                       run_bm25_baseline)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api-url", default="http://localhost:8000")
    ap.add_argument("--runs", type=int, default=15)
    ap.add_argument("--depth", type=int, default=bm25.DEFAULT_DEPTH)
    ap.add_argument("--query-suite", default=None)
    ap.add_argument("--output", required=True)
    args = ap.parse_args(argv)

    from neo4j import GraphDatabase
    from opensearchpy import OpenSearch
    driver = GraphDatabase.driver("bolt://localhost:7687", auth=("neo4j", "12345678"))
    osc = OpenSearch(hosts=[{"host": "localhost", "port": 9200}])
    queries = QUERY_SUITE
    if args.query_suite:
        queries = json.loads(Path(args.query_suite).read_text())["queries"]

    systems = ["scope", "bm25_text", "bm25_text_kw"]
    results = []
    for q in queries:
        tpl, topic, unit = q["template"], q["topic"], q["unit"]
        resp = call_api(args.api_url, tpl, q["question"], topic, unit)
        k = 10 if tpl == "tech_transfer" else (len(extract_api_answers(tpl, resp)) or 10)

        def run(sysname):
            if sysname == "scope":
                call_api(args.api_url, tpl, q["question"], topic, unit)
            else:
                with driver.session() as s:
                    run_bm25_baseline(s, osc, tpl, topic, unit, k,
                                      bm25.VARIANT_FIELDS[sysname], args.depth)

        load_before = os.getloadavg()[0]
        times = {s: [] for s in systems}
        for rnd in range(args.runs + 1):
            order = systems[rnd % 3:] + systems[:rnd % 3]
            for sysname in order:
                t0 = time.perf_counter()
                run(sysname)
                el = time.perf_counter() - t0
                if rnd > 0:
                    times[sysname].append(el)
        load_after = os.getloadavg()[0]
        row = {"id": q["id"], "template": tpl, "topic": topic, "unit": unit,
               "load1_before": round(load_before, 2), "load1_after": round(load_after, 2)}
        for s in systems:
            row[s] = {"mean_s": round(statistics.mean(times[s]), 4),
                      "std_s": round(statistics.pstdev(times[s]), 4),
                      "runs_s": [round(t, 4) for t in times[s]]}
        results.append(row)
        print("%-4s %-15s load=%.1f  scope=%.3f±%.3f  B-text=%.3f±%.3f  B-kw=%.3f±%.3f" % (
            q["id"], tpl, load_before,
            row["scope"]["mean_s"], row["scope"]["std_s"],
            row["bm25_text"]["mean_s"], row["bm25_text"]["std_s"],
            row["bm25_text_kw"]["mean_s"], row["bm25_text_kw"]["std_s"]))

    summary = {s: round(statistics.mean(r[s]["mean_s"] for r in results), 4) for s in systems}
    out = {"protocol": __doc__.split("\n\n")[1].strip(), "runs": args.runs,
           "depth": args.depth, "cpu_count": os.cpu_count(),
           "measured_at": time.strftime("%Y-%m-%d %H:%M:%S"),
           "summary_mean_of_means_s": summary, "query_results": results}
    Path(args.output).write_text(json.dumps(out, indent=2))
    print("mean of means:", summary, "->", args.output)
    driver.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

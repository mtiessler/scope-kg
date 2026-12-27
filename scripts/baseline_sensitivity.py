#!/usr/bin/env python3
"""
Depth sensitivity of the BM25 Model-2 baseline.

The baseline aggregates the top-N retrieved documents.  N is a free parameter,
so the reported baseline precision must not rest on one fortunate choice.  This
script recomputes both variants (B-text, B-text+kw) for every N in --depths on
the 26-topic suite, at the same answer depth k as SCOPE on each topic, judges
every name with the same Jev adjudicator (cached) under both the strict and the
lenient verification rule, and writes precision with bootstrap CIs.

Usage:
    ./.venv/bin/python scripts/baseline_sensitivity.py \
        --query-suite ../master-thesis-dissertation/artefacts/query_suite_26topics.json \
        --scope-report ../master-thesis-dissertation/artefacts/ch5_eval_suite26_defensive_20261008.json \
        --cache ../master-thesis-dissertation/artefacts/jev_cache.json \
        --depths 50,100,200 --output <json>

Re-judging without re-retrieving (used for the 2026-10-11 v2-evidence rerun):
    --answers-from <earlier sensitivity json> takes every depth/variant/topic
    answer list from that file instead of querying OpenSearch, so only the
    judge evidence changes.  --evidence v1|v2 selects the judge evidence
    (jev_judge.py); use a separate --cache per version.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bm25_baseline as bm25  # noqa: E402
import ch5_stats as cs  # noqa: E402
from jev_judge import (DEFAULT_EVIDENCE, EVIDENCE_VERSIONS,  # noqa: E402
                       EvidenceProvider, JevClient, JevError, PersonResolver,
                       judge_expertise, judge_resolved)
from llm_cache import ResponseCache  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--query-suite", required=True)
    ap.add_argument("--scope-report", required=True,
                    help="evaluation report; supplies SCOPE's answer count per topic")
    ap.add_argument("--cache", required=True)
    ap.add_argument("--depths", default="50,100,200")
    ap.add_argument("--output", required=True)
    ap.add_argument("--evidence", choices=EVIDENCE_VERSIONS, default=DEFAULT_EVIDENCE)
    ap.add_argument("--answers-from", default=None,
                    help="reuse the answer lists of an earlier sensitivity artefact "
                         "instead of re-running BM25 retrieval")
    args = ap.parse_args(argv)

    from neo4j import GraphDatabase
    driver = GraphDatabase.driver("bolt://localhost:7687", auth=("neo4j", "12345678"))
    stored = {}
    osc = None
    if args.answers_from:
        prev = json.loads(Path(args.answers_from).read_text())
        for e in prev["depths"]:
            for pt in e["per_topic"]:
                stored[(e["depth"], e["variant"], pt["topic"])] = pt
    else:
        from opensearchpy import OpenSearch
        osc = OpenSearch(hosts=[{"host": "localhost", "port": 9200}])
    cache = ResponseCache(args.cache)
    client = JevClient(os.getenv("OPENROUTER_API_KEY") or "", cache=cache)
    evidence = EvidenceProvider(driver, evidence=args.evidence)
    resolver = PersonResolver.from_driver(driver)
    judge_errors = []

    def safe(fn, name, topic, rule):
        try:
            return fn()
        except JevError as exc:
            print(f"    JEV ERROR ({rule}) on {name!r}: {exc}")
            judge_errors.append({"topic": topic, "name": name, "rule": rule,
                                 "error": str(exc)})
            return {"name": name, "topic": topic, "verifiable": False,
                    "reason": f"judge error: {exc}", "noul": None}

    suite = json.loads(Path(args.query_suite).read_text())["queries"]
    rep = json.loads(Path(args.scope_report).read_text())
    k_by_topic = {q["topic"]: q["rectorkg"]["answer_count"] for q in rep["query_results"]}

    strict_memo, lenient_memo = {}, {}
    out = {"depths": [], "method": __doc__.split("\n\n")[1].strip()}
    for depth in [int(x) for x in args.depths.split(",")]:
        for vname, field in bm25.VARIANT_FIELDS.items():
            rows_s, rows_l, per_topic = [], [], []
            for q in suite:
                topic = q["topic"]
                if stored:
                    pt = stored[(depth, vname, topic)]
                    r = {"answers": pt["answers"], "meta": {"candidate_pool": pt["pool"]}}
                else:
                    with driver.session() as s:
                        r = bm25.bm25_expert_finding(s, osc, topic, None,
                                                     k_by_topic.get(topic, 10) or 10,
                                                     field, depth)
                vs, vl = [], []
                for name in r["answers"]:
                    ks = (name.strip().lower(), topic)
                    if ks not in strict_memo:
                        strict_memo[ks] = safe(
                            lambda: judge_expertise(client, evidence, name, topic),
                            name, topic, "strict")
                    vs.append(strict_memo[ks])
                    res = resolver.resolve(name)
                    kl = (res.get("identity") or "name:" + name.lower(), topic)
                    if kl not in lenient_memo:
                        lenient_memo[kl] = safe(
                            lambda: judge_resolved(client, evidence, res, topic),
                            name, topic, "lenient")
                    vl.append(lenient_memo[kl])
                rows_s.append(cs.counts_from_verdicts(vs))
                rows_l.append(cs.counts_from_verdicts(vl))
                per_topic.append({"id": q["id"], "topic": topic, "answers": r["answers"],
                                  "strict": rows_s[-1], "lenient": rows_l[-1],
                                  "pool": r["meta"]["candidate_pool"]})
            cache.save()
            entry = {"depth": depth, "variant": vname,
                     "precision_strict": cs.precision_ci(rows_s),
                     "precision_lenient": cs.precision_ci(rows_l),
                     "macro_strict": cs.precision_ci(rows_s, "macro"),
                     "per_topic": per_topic}
            out["depths"].append(entry)
            print("N=%-4d %-13s strict P=%s  lenient P=%s" % (
                depth, vname, cs.fmt_ci(entry["precision_strict"]),
                cs.fmt_ci(entry["precision_lenient"])))
    out["jev_calls"] = client.calls
    out["jev_cost_usd"] = round(client.cost, 6)
    out["evidence_version"] = args.evidence
    out["answers_from"] = args.answers_from
    out["judge_errors"] = judge_errors
    Path(args.output).write_text(json.dumps(out, indent=2, ensure_ascii=False))
    print("jev calls", client.calls, "cost $%.6f" % client.cost,
          "judge errors", len(judge_errors), "->", args.output)
    driver.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

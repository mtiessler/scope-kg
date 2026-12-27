#!/usr/bin/env python3
"""
Filter sampled keywords down to genuine research topics, using Jev.

THE PROBLEM
-----------
Keyword frequency alone cannot tell a research topic from an indexing artefact.
The graph's vocabulary mixes real areas ("density functional theory") with
Scopus descriptors ("property", "room temperature", "competition").  Asking
"who are the experts on property at TU Wien?" is not a question any system
should be scored on, and leaving such items in would depress every arm equally
while adding noise that hides real differences.

WHY NOT JUST DELETE THEM BY HAND
--------------------------------
Hand-removing items reintroduces the bias the stratified sampler exists to
avoid: the author choosing which questions the system under test must face.

THE APPROACH
------------
Each candidate is put to Jev as a typed yes/no question.  The decision is
schema-constrained, carries a probability, is cached, and is recorded per
topic in the output, so every inclusion and exclusion is auditable and
reproducible.  The filter runs BEFORE any system sees the topic, and is blind
to how well any arm performs on it.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parent))

from jev_judge import JevClient, JevError  # noqa: E402
from llm_cache import ResponseCache        # noqa: E402

TOPIC_THRESHOLD = 0.5


def is_research_topic(client: JevClient, term: str) -> Dict[str, Any]:
    questions = {
        "is_topic": {
            "type": "noul",
            "instructions": (
                "Is this term a research topic or field that a university "
                "researcher could be described as an expert in?"
            ),
            "criteria": {
                "true":  "A substantive research area, method, material or technology",
                "false": ("A bibliographic descriptor, study-type label, generic "
                          "property, measurement condition, or administrative term"),
            },
        },
    }
    body = client.decide(f"Term: {term}", questions)
    p = body["answers"]["is_topic"]["noul"]
    return {"term": term, "noul": p, "is_topic": p >= TOPIC_THRESHOLD}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input",  required=True, help="suite JSON from select_query_topics.py")
    ap.add_argument("--output", required=True)
    ap.add_argument("--cache",  default="artefacts/jev_cache.json")
    # Caps on KEPT topics per stratum; the defaults equal the sampler's candidate counts,
    # i.e. every topical candidate is kept (thesis: 31 of 44 accepted). The thesis suite of
    # 26 removed five accepted terms manually; --n-head 9 --n-mid 10 --n-tail 7 reproduces it.
    ap.add_argument("--n-head", type=int, default=14)
    ap.add_argument("--n-mid",  type=int, default=18)
    ap.add_argument("--n-tail", type=int, default=12)
    args = ap.parse_args(argv)

    api_key = os.getenv("OPENROUTER_API_KEY")
    cache = ResponseCache(args.cache)
    if not api_key and not Path(args.cache).exists():
        print("ERROR: no OPENROUTER_API_KEY and no cache", file=sys.stderr)
        return 1
    client = JevClient(api_key or "", cache=cache)

    data = json.loads(Path(args.input).read_text(encoding="utf-8"))
    decisions: List[Dict[str, Any]] = []

    print("%-6s %-9s %-42s %6s %s" % ("id", "stratum", "topic", "noul", "verdict"))
    for q in data["queries"]:
        try:
            v = is_research_topic(client, q["topic"])
        except JevError as exc:
            print(f"  JEV ERROR on {q['topic']!r}: {exc}")
            continue
        decisions.append({**v, "stratum": q["_stratum"],
                          "pubs": q["_graph_pubs"], "people": q["_graph_people"]})
        print("%-6s %-9s %-42s %6.2f %s" % (
            q["id"], q["_stratum"], q["topic"][:42], v["noul"],
            "KEEP" if v["is_topic"] else "drop"))

    wanted = {"head": args.n_head, "mid": args.n_mid, "tail": args.n_tail}
    kept: List[Dict[str, Any]] = []
    for stratum in ("head", "mid", "tail"):
        pool = [d for d in decisions if d["stratum"] == stratum and d["is_topic"]]
        pool.sort(key=lambda d: -d["pubs"])
        kept.extend(pool[:wanted[stratum]])

    suite = []
    for i, t in enumerate(kept, start=1):
        suite.append({
            "id": f"E{i}",
            "template": "expert_finding",
            "topic": t["term"],
            "unit": None,
            "question": f"Who are the experts on {t['term']} at TU Wien?",
            "_stratum": t["stratum"],
            "_graph_pubs": t["pubs"],
            "_graph_people": t["people"],
            "_topicality_noul": t["noul"],
        })

    out = {
        "generated_by": "scripts/filter_topics_jev.py",
        "source": str(args.input),
        "method": (
            "Candidates from the stratified sampler were each put to Jev as a "
            "typed yes/no question on whether the term is a research topic. "
            "The filter is blind to system performance and every decision is "
            "recorded below."
        ),
        "threshold": TOPIC_THRESHOLD,
        "decisions": decisions,
        "counts": {
            "candidates": len(decisions),
            "kept": len(suite),
            "dropped": len(decisions) - len(suite),
            "by_stratum": {s: sum(1 for q in suite if q["_stratum"] == s)
                           for s in ("head", "mid", "tail")},
        },
        "queries": suite,
    }
    Path(args.output).write_text(json.dumps(out, indent=2, ensure_ascii=False),
                                 encoding="utf-8")
    cache.save()
    print("\nkept %d of %d  %s" % (len(suite), len(decisions), out["counts"]["by_stratum"]))
    print("jev calls=%d cost=$%.6f" % (client.calls, client.cost))
    print("written to", args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

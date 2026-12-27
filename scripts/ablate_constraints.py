#!/usr/bin/env python3
"""
Ablation of the two graph-enforced constraints.

WHY THIS IS SEPARATE FROM THE EXPERT-FINDING ABLATION
-----------------------------------------------------
The co-authorship exclusion and the temporal ordering constraint are currently
justified by counting violations in the baseline's CANDIDATE POOL. That shows
the constraints have something to remove; it does not show that the deployed
system's own output is free of violations, which is the claim that matters. A
pool statistic would look identical whether the constraint fires correctly or
not at all.

This script measures violations in the OUTPUT, with the constraint on and off:

  latent_collab   fraction of returned pairs that are in fact co-authors
  tech_transfer   fraction of returned publication-patent pairs where the
                  patent does not post-date the publication

With the constraint enabled both should be zero. With it disabled they should
not be, and the difference is the constraint's contribution.

Both ablations act on the shipped pipeline rather than a reimplementation. The
co-authorship ablation replaces the pair lookup with one returning no pairs.
The temporal ablation removes exactly one line from the deployed Cypher by
rewriting the query as it is sent, so the rest of the query, including its
ordering and limits, is unchanged.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evaluate_rectorkg_current import extract_api_answers  # noqa: E402

TEMPORAL_CONDITION = "AND pub_year < patent_year"


def coauthor_pairs_in(driver, db: str, names: List[frozenset]) -> Tuple[int, int]:
    """Count how many returned pairs are actually co-authors."""
    checked = violations = 0
    with driver.session(database=db) as session:
        for pair in names:
            members = sorted(str(x) for x in pair)
            if len(members) != 2:
                continue
            checked += 1
            row = session.run(
                """
                MATCH (a:Person)-[:AUTHORED]->(d)<-[:AUTHORED]-(b:Person)
                WHERE a.name = $a AND b.name = $b
                RETURN count(d) AS shared LIMIT 1
                """, a=members[0], b=members[1]).single()
            if row and row["shared"] > 0:
                violations += 1
    return violations, checked


def temporal_violations_in(driver, db: str, pairs: List[tuple]) -> Tuple[int, int]:
    """Count returned publication-patent pairs where the patent does not follow."""
    checked = violations = 0
    with driver.session(database=db) as session:
        for pair in pairs:
            if not isinstance(pair, (list, tuple)) or len(pair) < 2:
                continue
            checked += 1
            row = session.run(
                """
                MATCH (pub:Publication), (pat:Patent)
                WHERE pub.title = $pub AND pat.title = $pat
                RETURN toInteger(pub.year) AS py,
                       toInteger(coalesce(
                         nullIf(trim(toString(pat.year_application)), ''),
                         nullIf(trim(toString(pat.year_patented)), ''))) AS ty
                LIMIT 1
                """, pub=str(pair[0]), pat=str(pair[1])).single()
            if row and row["py"] is not None and row["ty"] is not None:
                if not (row["py"] < row["ty"]):
                    violations += 1
    return violations, checked


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", required=True)
    args = ap.parse_args(argv)

    from api.config import Settings
    from api.pipeline import QueryPipeline
    from neo4j import GraphDatabase

    settings = Settings()
    pipeline = QueryPipeline(settings)
    driver = GraphDatabase.driver(
        settings.neo4j_uri, auth=(settings.neo4j_user, settings.neo4j_password))
    db = settings.neo4j_database

    QUERIES = [
        {"id": "Q4", "template": "latent_collab", "topic": "machine learning",
         "unit": "Faculty of Informatics",
         "question": "Who could collaborate on machine learning at Faculty of Informatics?"},
        {"id": "Q5", "template": "latent_collab", "topic": "construction", "unit": None,
         "question": "Who could collaborate on construction at TU Wien?"},
        {"id": "Q6", "template": "tech_transfer", "topic": None,
         "unit": "Faculty of Technical Chemistry",
         "question": "What technology transfer happened at Faculty of Technical Chemistry?"},
        {"id": "Q7", "template": "tech_transfer", "topic": None,
         "unit": "Institute of Applied Synthetic Chemistry",
         "question": "What technology transfer happened at Institute of Applied Synthetic Chemistry?"},
    ]

    cls = pipeline.__class__
    orig_global = cls._global_coauthor_pairs
    orig_local  = cls._coauthor_pairs
    orig_session = pipeline._neo4j._driver.session

    def disable_coauthor():
        cls._global_coauthor_pairs = lambda self, ids: set()
        cls._coauthor_pairs = staticmethod(lambda doc_people: set())

    def enable_coauthor():
        cls._global_coauthor_pairs = orig_global
        cls._coauthor_pairs = orig_local

    def disable_temporal():
        def patched_session(*a, **k):
            sess = orig_session(*a, **k)
            real_run = sess.run
            def run(query, *qa, **qk):
                if isinstance(query, str) and TEMPORAL_CONDITION in query:
                    query = query.replace(TEMPORAL_CONDITION, "")
                return real_run(query, *qa, **qk)
            sess.run = run
            return sess
        pipeline._neo4j._driver.session = patched_session

    def enable_temporal():
        pipeline._neo4j._driver.session = orig_session

    results = []
    print("%-4s %-15s %-12s %10s %12s" % ("Q", "template", "constraint", "returned", "violations"))
    for q in QUERIES:
        row = {"id": q["id"], "template": q["template"], "variants": {}}
        for state in ("enabled", "disabled"):
            if q["template"] == "latent_collab":
                (disable_coauthor if state == "disabled" else enable_coauthor)()
            else:
                (disable_temporal if state == "disabled" else enable_temporal)()
            try:
                resp = pipeline.run(template=q["template"], question=q["question"],
                                    topic=q["topic"], unit=q["unit"])
                payload = resp.model_dump() if hasattr(resp, "model_dump") else resp.dict()
                answers = extract_api_answers(q["template"], payload)
                if q["template"] == "latent_collab":
                    v, n = coauthor_pairs_in(driver, db, answers)
                else:
                    v, n = temporal_violations_in(driver, db, answers)
                row["variants"][state] = {"returned": n, "violations": v,
                                          "violation_pct": round(v / n * 100, 1) if n else None}
                print("%-4s %-15s %-12s %10d %12d" % (q["id"], q["template"], state, n, v))
            except Exception as exc:
                row["variants"][state] = {"error": str(exc)}
                print("%-4s %-15s %-12s   ERROR: %s" % (q["id"], q["template"], state, exc))
            finally:
                enable_coauthor(); enable_temporal()
        results.append(row)

    out = {
        "experiment": "ablation of the two graph-enforced constraints",
        "method": (
            "Violations are counted in the SYSTEM OUTPUT, not in a candidate pool. "
            "The co-authorship ablation replaces the pair lookup on the deployed "
            "pipeline; the temporal ablation removes exactly the condition "
            "'AND pub_year < patent_year' from the deployed Cypher as it is sent, "
            "leaving the rest of the query unchanged."
        ),
        "query_results": results,
    }
    Path(args.output).write_text(json.dumps(out, indent=2), encoding="utf-8")
    print("\nwritten to", args.output)
    driver.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

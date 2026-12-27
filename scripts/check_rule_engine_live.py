#!/usr/bin/env python3
"""Run the reference RuleEngine on live Neo4j subgraphs (Chapter 4 check).

For each production template, builds the seed set and 2-hop subgraph exactly as
the engine path of api/pipeline.py does, loads base facts with the engine's
relationship->predicate map, applies the rules, and records which predicates
are derivable on the deployed schema and how many answers result.

Usage: python scripts/check_rule_engine_live.py --out <artefact.json>
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from api.config import get_settings  # noqa: E402
from api.pipeline import QueryPipeline  # noqa: E402
from reasoning.engine import _REL_TO_PREDICATE  # noqa: E402

CASES = [
    ("latent_collab", "machine learning", "Faculty of Informatics"),
    ("expert_finding", "machine learning", None),
    ("tech_transfer", None, None),
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    p = QueryPipeline(get_settings())
    with p._neo4j._driver.session(database=p._neo4j._database) as s:
        live_types = sorted(r["t"] for r in s.run("CALL db.relationshipTypes() YIELD relationshipType AS t RETURN t"))
    mapped_present = sorted(t for t in _REL_TO_PREDICATE if t in live_types)
    mapped_absent = sorted(t for t in _REL_TO_PREDICATE if t not in live_types)

    rows = []
    for template, topic, unit in CASES:
        question = " ".join(x for x in (template, topic or "", unit or "") if x)
        seeds = [e.id for e in p._retrieve_entities(question, topic, unit)]
        if topic:
            seeds += p._neo4j.find_nodes_by_name(topic, label="Keyword")
        if unit:
            seeds += p._neo4j.find_nodes_by_name(unit, label="Faculty")
            seeds += p._neo4j.find_nodes_by_name(unit, label="Affiliation")
        sg = p._neo4j.extract_subgraph(list(dict.fromkeys(seeds)))
        base = p._engine._load_base_facts(sg)
        res = p._engine.evaluate(
            subgraph=sg, query_template=template, parameters={"topic": topic, "unit": unit},
            unit_filter=p._resolve_filter(sg, unit, ("Faculty", "Affiliation")),
            topic_filter=p._resolve_filter(sg, topic, ("Keyword", "Topic")),
        )
        rows.append({
            "template": template, "topic": topic, "unit": unit,
            "subgraph_nodes": len(sg["nodes"]), "subgraph_relationships": len(sg["relationships"]),
            "subgraph_rel_types": dict(Counter(r["type"] for r in sg["relationships"])),
            "base_facts_by_predicate": dict(Counter(f.predicate for f in base)),
            "derived_facts_by_predicate": dict(Counter(f.predicate for f in res.all_derived)),
            "answers": len(res.answers),
        })

    out = {
        "experiment": "reference RuleEngine on live Neo4j subgraphs",
        "generated": time.strftime("%Y-%m-%d"),
        "script": "SCOPE/scripts/check_rule_engine_live.py",
        "engine_rel_types_present_in_live_graph": mapped_present,
        "engine_rel_types_absent_from_live_graph": mapped_absent,
        "patent_year_property_used_by_engine": "filing_year",
        "cases": rows,
    }
    Path(args.out).write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()

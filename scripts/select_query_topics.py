#!/usr/bin/env python3
"""
Select an expanded, defensible query topic suite from the graph.

WHY NOT HAND-PICK
-----------------
The original suite had seven queries, of which five yield person answers.  Any
conclusion drawn from five queries is fragile, and a hand-chosen larger suite
would simply move the objection from "too few" to "chosen to flatter".  This
script samples topics from the graph's own keyword distribution, deterministically,
so the suite can be regenerated and audited.

METHOD
------
1. Take every keyword carrying at least MIN_PUBS publications.
2. Drop indexing artefacts.  Scopus and MeSH contribute terms like "article",
   "human", "controlled study" and the "general <field>" subject categories.
   These are publication metadata, not research topics, and would produce
   questions no expert-finding system should be expected to answer.
3. Stratify by publication count (head / mid / tail) so the suite is not made
   up solely of large, easy topics.  A system that only works on head topics
   should be visibly penalised.
4. Sample each stratum with a FIXED seed, so the suite is reproducible.

Deliberately NOT done: filtering to topics where SCOPE returns good answers.
That would bias the suite toward the system under test.  Topics on which an arm
returns nothing are kept, and that is itself a result.
"""

from __future__ import annotations

import argparse
import json
import random
import re
from pathlib import Path
from typing import Any, Dict, List

MIN_PUBS = 5
SEED = 42
# Thesis run (ch5_provenance_20261007/suite_candidates_44.json): 14 + 18 + 12 = 44 screened
# candidates, seed 42; 26 survived the Jev topicality filter (filter_topics_jev.py).
DEFAULT_N_HEAD, DEFAULT_N_MID, DEFAULT_N_TAIL = 14, 18, 12

# Scopus/MeSH indexing vocabulary and publication-type descriptors.  These are
# not research topics; a question like "who are the experts on article?" is
# meaningless and would pollute the evaluation.
_STOP_EXACT = {
    "article", "human", "humans", "nonhuman", "controlled study", "procedures",
    "animals", "animal", "female", "male", "adult", "review", "conference paper",
    "priority journal", "major clinical study", "letter", "editorial", "erratum",
    "note", "chapter", "book", "proceedings", "austria", "vienna", "europe",
    "comparative study", "retrospective study", "prospective study", "methodology",
    "metabolism", "procedures and techniques", "physiology", "chemistry",
    "unclassified drug", "drug effect", "pathology",
}
# Scopus subject-area buckets, e.g. "general physics and astronomy".
_STOP_PATTERNS = [
    re.compile(r"^general\s"),
    re.compile(r"^\d+$"),
    re.compile(r"^[a-z]$"),
]


def is_topical(name: str) -> bool:
    if not name:
        return False
    n = name.strip().lower()
    if n in _STOP_EXACT:
        return False
    if any(p.search(n) for p in _STOP_PATTERNS):
        return False
    if len(n) < 4:                       # initialisms are too ambiguous to query
        return False
    return True


def stratify(rows: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    head, mid, tail = [], [], []
    for r in rows:
        if r["pubs"] >= 200:
            head.append(r)
        elif r["pubs"] >= 30:
            mid.append(r)
        else:
            tail.append(r)
    return {"head": head, "mid": mid, "tail": tail}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keywords", required=True,
                    help="JSON produced from the graph: [{name, pubs, people}]")
    ap.add_argument("--output", required=True)
    ap.add_argument("--n-head", type=int, default=DEFAULT_N_HEAD)
    ap.add_argument("--n-mid",  type=int, default=DEFAULT_N_MID)
    ap.add_argument("--n-tail", type=int, default=DEFAULT_N_TAIL)
    ap.add_argument("--seed",   type=int, default=SEED)
    args = ap.parse_args(argv)

    rows = json.loads(Path(args.keywords).read_text(encoding="utf-8"))
    kept = [r for r in rows if r["pubs"] >= MIN_PUBS and is_topical(r.get("name"))]
    dropped = len(rows) - len(kept)

    strata = stratify(kept)
    rng = random.Random(args.seed)

    selected: List[Dict[str, Any]] = []
    for stratum, n in (("head", args.n_head), ("mid", args.n_mid), ("tail", args.n_tail)):
        pool = sorted(strata[stratum], key=lambda r: r["name"])   # stable order
        if len(pool) <= n:
            pick = pool
        else:
            pick = rng.sample(pool, n)
        for p in sorted(pick, key=lambda r: -r["pubs"]):
            selected.append({**p, "stratum": stratum})

    suite: List[Dict[str, Any]] = []
    for i, t in enumerate(selected, start=1):
        topic = t["name"]
        suite.append({
            "id": f"E{i}",
            "template": "expert_finding",
            "topic": topic,
            "unit": None,
            "question": f"Who are the experts on {topic} at TU Wien?",
            "_stratum": t["stratum"],
            "_graph_pubs": t["pubs"],
            "_graph_people": t["people"],
        })

    out = {
        "generated_by": "scripts/select_query_topics.py",
        "method": (
            "Keywords with >=%d publications, indexing artefacts removed, "
            "stratified by publication count (head >=200, mid 30-199, tail 5-29) "
            "and sampled with seed %d. Topics were NOT filtered by whether any "
            "system answers them well." % (MIN_PUBS, args.seed)
        ),
        "seed": args.seed,
        "counts": {
            "keywords_considered": len(rows),
            "dropped_as_non_topical": dropped,
            "eligible": len(kept),
            "selected": len(suite),
            "by_stratum": {s: sum(1 for q in suite if q["_stratum"] == s)
                           for s in ("head", "mid", "tail")},
        },
        "queries": suite,
    }
    Path(args.output).write_text(json.dumps(out, indent=2, ensure_ascii=False),
                                 encoding="utf-8")

    print("considered %d keywords, dropped %d as non-topical, %d eligible"
          % (len(rows), dropped, len(kept)))
    print("selected %d topics: %s" % (len(suite), out["counts"]["by_stratum"]))
    for q in suite:
        print("   %-5s %-9s pubs=%-5d %s" % (q["id"], q["_stratum"],
                                             q["_graph_pubs"], q["topic"][:45]))
    print("\nwritten to", args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

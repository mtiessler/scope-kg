#!/usr/bin/env python3
"""
Extract the keyword frequency distribution used to build the query suite.

This exists as a script rather than an ad-hoc query because the query suite
must be REGENERABLE: select_query_topics.py samples from this file, so if the
file cannot be reproduced exactly, neither can the suite, and the evaluation
loses its claim to being auditable.

Counts are per keyword: distinct publications carrying it, and distinct people
authoring those publications.  Keywords below MIN_PUBS are dropped here because
a topic with almost no publications cannot support an expert-finding question
at all.
"""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path

MIN_PUBS = 5

QUERY = """
MATCH (k:Keyword)<-[:PUBLICATION_HAS_KEYWORD]-(p:Publication)
OPTIONAL MATCH (p)<-[:AUTHORED]-(a:Person)
WITH k.keyword AS name, count(DISTINCT p) AS pubs, count(DISTINCT a) AS people
WHERE pubs >= $min_pubs
RETURN name, pubs, people
ORDER BY pubs DESC, name ASC
"""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", required=True)
    ap.add_argument("--min-pubs", type=int, default=MIN_PUBS)
    ap.add_argument("--neo4j-uri",      default="bolt://localhost:7687")
    ap.add_argument("--neo4j-user",     default="neo4j")
    ap.add_argument("--neo4j-password", default="12345678")
    ap.add_argument("--neo4j-db",       default="neo4j")
    args = ap.parse_args(argv)

    from neo4j import GraphDatabase
    driver = GraphDatabase.driver(
        args.neo4j_uri, auth=(args.neo4j_user, args.neo4j_password))
    with driver.session(database=args.neo4j_db) as session:
        rows = session.run(QUERY, min_pubs=args.min_pubs).data()
    driver.close()

    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(json.dumps(rows, ensure_ascii=False),
                                 encoding="utf-8")

    pubs = [r["pubs"] for r in rows]
    print("keywords with >=%d publications: %d" % (args.min_pubs, len(rows)))
    if pubs:
        print("pubs/keyword: max=%d median=%d min=%d"
              % (max(pubs), statistics.median(pubs), min(pubs)))
    print("written to", args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

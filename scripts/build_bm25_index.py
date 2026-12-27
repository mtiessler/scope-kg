#!/usr/bin/env python3
"""
Build the full-corpus BM25 document index used by the Chapter 5 baseline.

WHY THIS EXISTS
---------------
The original retrieval-only baseline searched the live ``tuwien_index``.  That
index holds 1,988 publications, while the graph holds 24,289 publications and
10,230 projects, and of the fields the baseline queried only ``title`` exists in
it.  The baseline was therefore fuzzy title search over roughly 6% of the
documents, which is not "the same underlying data without the graph layer".

This script indexes EVERY Publication and Project node that has at least one
person link (AUTHORED or PARTICIPATED_IN), straight from Neo4j, so the baseline
sees exactly the documents the graph-grounded system can reach.

FIELDS
------
doc_id      Neo4j ``id`` of the document (keyword)
doc_type    ``publication`` | ``project`` (keyword)
title       publication title; project English + original title
abstract    publication abstract; project English + original abstract and
            short description (deduplicated)
keywords    the document's source keyword STRINGS (the text of the Keyword
            nodes it is linked to via *_HAS_KEYWORD), as an array
text        title + abstract                         -> baseline B-text
text_kw     title + abstract + keyword strings       -> baseline B-text+kw

All text fields use the built-in ``english`` analyser (stemming, stop words).
The index has ONE shard so BM25 collection statistics, and therefore scores,
are deterministic.  No fuzziness is used at query time.

Usage:
    ./.venv/bin/python scripts/build_bm25_index.py \
        --manifest ../master-thesis-dissertation/artefacts/bm25_index_manifest_20261008.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List

INDEX_NAME = "scope_bm25_docs"

MAPPING: Dict[str, Any] = {
    "settings": {
        "number_of_shards": 1,
        "number_of_replicas": 0,
        "refresh_interval": "-1",
    },
    "mappings": {
        "properties": {
            "doc_id":     {"type": "keyword"},
            "doc_type":   {"type": "keyword"},
            "title":      {"type": "text", "analyzer": "english"},
            "abstract":   {"type": "text", "analyzer": "english"},
            "keywords":   {"type": "text", "analyzer": "english"},
            "text":       {"type": "text", "analyzer": "english"},
            "text_kw":    {"type": "text", "analyzer": "english"},
            "n_keywords": {"type": "integer"},
            "has_abstract": {"type": "boolean"},
        }
    },
}

# Excel export artefacts such as "_x000D_" appear inside some abstracts.
_XML_ESCAPE = re.compile(r"_x[0-9A-Fa-f]{4}_")


def clean(text: Any) -> str:
    if text is None:
        return ""
    s = str(text)
    s = _XML_ESCAPE.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


def _dedup_join(parts: Iterable[str]) -> str:
    seen: List[str] = []
    for p in parts:
        p = clean(p)
        if p and p.lower() not in {x.lower() for x in seen}:
            seen.append(p)
    return " ".join(seen)


def build_doc(row: Dict[str, Any]) -> Dict[str, Any]:
    """Turn one Neo4j row into an index document (pure; unit-tested)."""
    if row["doc_type"] == "publication":
        title = _dedup_join([row.get("title")])
        abstract = _dedup_join([row.get("abstract")])
    else:
        title = _dedup_join([row.get("title_en"), row.get("title_original")])
        abstract = _dedup_join([row.get("abstract_en"), row.get("abstract_original"),
                                row.get("short_description")])
    keywords = sorted({clean(k) for k in (row.get("keywords") or []) if clean(k)})
    text = " ".join(x for x in (title, abstract) if x)
    text_kw = " ".join(x for x in (text, " ; ".join(keywords)) if x)
    return {
        "doc_id": str(row["doc_id"]),
        "doc_type": row["doc_type"],
        "title": title,
        "abstract": abstract,
        "keywords": keywords,
        "text": text,
        "text_kw": text_kw,
        "n_keywords": len(keywords),
        "has_abstract": bool(abstract),
    }


PUB_QUERY = """
MATCH (d:Publication)
WHERE EXISTS { MATCH (:Person)-[:AUTHORED|PARTICIPATED_IN]->(d) }
OPTIONAL MATCH (d)-[:PUBLICATION_HAS_KEYWORD]->(k:Keyword)
WITH d, collect(DISTINCT coalesce(k.keyword, k.name, k.label)) AS kws
RETURN d.id AS doc_id, 'publication' AS doc_type, d.title AS title,
       d.abstract AS abstract, kws AS keywords
"""

PROJ_QUERY = """
MATCH (d:Project)
WHERE EXISTS { MATCH (:Person)-[:AUTHORED|PARTICIPATED_IN]->(d) }
OPTIONAL MATCH (d)-[:PROJECT_HAS_KEYWORD]->(k:Keyword)
WITH d, collect(DISTINCT coalesce(k.keyword, k.name, k.label)) AS kws
RETURN d.id AS doc_id, 'project' AS doc_type, d.title_en AS title_en,
       d.title_original AS title_original, d.abstract_en AS abstract_en,
       d.abstract_original AS abstract_original,
       d.short_description AS short_description, kws AS keywords
"""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--neo4j-uri", default="bolt://localhost:7687")
    ap.add_argument("--neo4j-user", default="neo4j")
    ap.add_argument("--neo4j-password", default="12345678")
    ap.add_argument("--neo4j-db", default="neo4j")
    ap.add_argument("--opensearch-host", default="localhost")
    ap.add_argument("--opensearch-port", type=int, default=9200)
    ap.add_argument("--index", default=INDEX_NAME)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args(argv)

    from neo4j import GraphDatabase
    from opensearchpy import OpenSearch, helpers

    driver = GraphDatabase.driver(args.neo4j_uri, auth=(args.neo4j_user, args.neo4j_password))
    docs: List[Dict[str, Any]] = []
    with driver.session(database=args.neo4j_db) as s:
        for q in (PUB_QUERY, PROJ_QUERY):
            for r in s.run(q):
                docs.append(build_doc(r.data()))
        totals = s.run(
            "MATCH (p:Publication) WITH count(p) AS pubs "
            "MATCH (j:Project) RETURN pubs, count(j) AS projects").single().data()
    driver.close()

    ids = Counter(d["doc_id"] for d in docs)
    dup = [i for i, c in ids.items() if c > 1]
    if dup:
        print(f"ERROR: {len(dup)} duplicate doc ids across labels, e.g. {dup[:5]}",
              file=sys.stderr)
        return 1
    docs.sort(key=lambda d: (d["doc_type"], d["doc_id"]))

    client = OpenSearch(hosts=[{"host": args.opensearch_host, "port": args.opensearch_port}],
                        http_compress=True, timeout=120)
    if client.indices.exists(index=args.index):
        client.indices.delete(index=args.index)
    client.indices.create(index=args.index, body=MAPPING)

    t0 = time.perf_counter()
    actions = ({"_index": args.index, "_id": d["doc_id"], "_source": d} for d in docs)
    ok, errors = helpers.bulk(client, actions, chunk_size=2000, request_timeout=300,
                              raise_on_error=False)
    client.indices.put_settings(index=args.index, body={"index": {"refresh_interval": "1s"}})
    client.indices.refresh(index=args.index)
    client.indices.forcemerge(index=args.index, max_num_segments=1, request_timeout=600)
    client.indices.refresh(index=args.index)
    elapsed = time.perf_counter() - t0
    count = client.count(index=args.index)["count"]

    by_type = Counter(d["doc_type"] for d in docs)
    with_abs = Counter(d["doc_type"] for d in docs if d["has_abstract"])
    with_kw = Counter(d["doc_type"] for d in docs if d["n_keywords"] > 0)
    digest = hashlib.sha256(
        "\n".join(f"{d['doc_id']}\t{d['text_kw']}" for d in docs).encode("utf-8")
    ).hexdigest()

    manifest = {
        "index": args.index,
        "built_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "script": "scripts/build_bm25_index.py",
        "source": "Neo4j, every Publication and Project with >=1 AUTHORED|PARTICIPATED_IN link",
        "graph_totals": totals,
        "indexed_docs": count,
        "bulk_ok": ok,
        "bulk_errors": len(errors) if isinstance(errors, list) else errors,
        "by_type": dict(by_type),
        "with_nonempty_abstract": dict(with_abs),
        "with_at_least_one_keyword": dict(with_kw),
        "mapping": MAPPING,
        "analyzer": "english (OpenSearch built-in)",
        "similarity": "BM25 (Lucene default k1=1.2, b=0.75)",
        "content_sha256": digest,
        "build_seconds": round(elapsed, 1),
    }
    Path(args.manifest).parent.mkdir(parents=True, exist_ok=True)
    Path(args.manifest).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in manifest.items() if k != "mapping"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

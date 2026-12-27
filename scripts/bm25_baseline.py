#!/usr/bin/env python3
"""
Document-centric BM25 expert-finding baseline (Balog et al., 2006, "Model 2").

    score(p, q) = sum_{d in top-N BM25(q)}  BM25(d, q) * a(d, p)
    a(d, p)     = 1 / |people linked to d|        if p is linked to d, else 0

People are linked to documents through AUTHORED | PARTICIPATED_IN in Neo4j,
exactly the links the graph-grounded system uses.  Documents come from the
full-corpus index built by ``build_bm25_index.py`` (every linked Publication
and Project), searched with the English analyser and NO fuzziness.

Two variants are exposed through the searched field:

    B-text      field ``text``     title + abstract
    B-text+kw   field ``text_kw``  title + abstract + source keyword strings

The second variant gives the baseline the keyword TEXT that SCOPE grounds on,
without the keyword GRAPH structure (node identity, token-level topic match,
evidence threshold).  Comparing SCOPE against both isolates what the graph
structure adds beyond the keyword vocabulary itself.

Ranking is deterministic: score descending, then person id ascending.  The
legacy baseline broke ties on the person's NAME, which made the ranking depend
on how a name happened to be spelt.

The pure scoring functions are unit-tested in tests/test_bm25_baseline.py.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, FrozenSet, Iterable, List, Optional, Sequence, Set, Tuple

BM25_INDEX = "scope_bm25_docs"
DEFAULT_DEPTH = 100                      # N: documents retrieved per query
VARIANT_FIELDS = {"bm25_text": "text", "bm25_text_kw": "text_kw"}
SCORE_DECIMALS = 9                       # tie detection tolerance for float sums


# ---------------------------------------------------------------------------
# Pure scoring
# ---------------------------------------------------------------------------

def model2_scores(
    hits: Sequence[Tuple[str, float]],
    doc_people: Dict[str, Sequence[str]],
) -> Dict[str, float]:
    """Balog Model 2 with document-centric association a(d,p) = 1/|people(d)|.

    ``hits`` is the ranked list of (doc_id, bm25_score); documents with no
    linked people contribute nothing.
    """
    scores: Dict[str, float] = defaultdict(float)
    for doc_id, s in hits:
        people = sorted(set(doc_people.get(doc_id, ())))
        if not people:
            continue
        share = float(s) / len(people)
        for pid in people:
            scores[pid] += share
    return dict(scores)


def rank_people(scores: Dict[str, float]) -> List[Tuple[str, float]]:
    """Sort by score descending, then by person id ascending (never by name)."""
    return sorted(
        ((pid, sc) for pid, sc in scores.items()),
        key=lambda kv: (-round(kv[1], SCORE_DECIMALS), _id_key(kv[0])),
    )


def _id_key(pid: str):
    """Numeric ids sort numerically, others lexically, deterministically."""
    s = str(pid)
    return (0, int(s), "") if s.isdigit() else (1, 0, s)


def rank_pairs(
    ranked: Sequence[Tuple[str, float]], top_k: int
) -> List[Tuple[str, str]]:
    """All unordered pairs over the candidate pool, ranked by summed score,
    then by the weaker member's score, then by ids.  No co-authorship check:
    that is the constraint the baseline lacks."""
    sc = dict(ranked)
    pids = [p for p, _ in ranked]
    pairs = []
    for i, a in enumerate(pids):
        for b in pids[i + 1:]:
            x, y = sorted((a, b), key=_id_key)
            pairs.append((x, y))
    pairs.sort(key=lambda pr: (
        -round(sc[pr[0]] + sc[pr[1]], SCORE_DECIMALS),
        -round(min(sc[pr[0]], sc[pr[1]]), SCORE_DECIMALS),
        _id_key(pr[0]), _id_key(pr[1]),
    ))
    return pairs[:top_k]


# ---------------------------------------------------------------------------
# I/O
# ---------------------------------------------------------------------------

def bm25_search(os_client, query: str, field: str, depth: int,
                index: str = BM25_INDEX) -> List[Tuple[str, float]]:
    """Top-``depth`` documents for ``query`` on one analysed field.

    Plain ``match`` (OR of analysed terms), no fuzziness.  Ties in the BM25
    score are broken by doc_id so the retrieved set is deterministic.
    """
    body = {
        "size": depth,
        "track_scores": True,
        "query": {"match": {field: {"query": query}}},
        "sort": [{"_score": "desc"}, {"doc_id": "asc"}],
        "_source": ["doc_id"],
    }
    resp = os_client.search(index=index, body=body)
    out = []
    for h in resp.get("hits", {}).get("hits", []):
        out.append((str(h["_source"]["doc_id"]), float(h["_score"])))
    return out


def fetch_doc_people(session, doc_ids: List[str]) -> Tuple[Dict[str, List[str]], Dict[str, str]]:
    """doc_id -> linked person ids, and person id -> display name."""
    rows = session.run(
        """
        MATCH (p:Person)-[:AUTHORED|PARTICIPATED_IN]->(d)
        WHERE d.id IN $doc_ids AND (d:Publication OR d:Project)
        RETURN d.id AS doc_id, p.id AS pid,
               coalesce(p.name,
                        trim(coalesce(p.first_name,'') + ' ' + coalesce(p.last_name,'')),
                        p.id) AS name
        """,
        doc_ids=doc_ids,
    )
    dp: Dict[str, Set[str]] = defaultdict(set)
    names: Dict[str, str] = {}
    for r in rows:
        if r["pid"] is None:
            continue
        dp[str(r["doc_id"])].add(str(r["pid"]))
        names[str(r["pid"])] = str(r["name"])
    return {k: sorted(v, key=_id_key) for k, v in dp.items()}, names


def candidates_for(session, os_client, topic: str, field: str, depth: int,
                   unit_people: Optional[Set[str]] = None
                   ) -> Tuple[List[Tuple[str, float]], Dict[str, str], Dict[str, Any]]:
    hits = bm25_search(os_client, topic, field, depth)
    doc_people, names = fetch_doc_people(session, [d for d, _ in hits])
    scores = model2_scores(hits, doc_people)
    if unit_people is not None:
        scores = {p: s for p, s in scores.items() if p in unit_people}
    ranked = rank_people(scores)
    meta = {"docs_retrieved": len(hits),
            "docs_with_people": sum(1 for d, _ in hits if doc_people.get(d)),
            "candidate_pool": len(ranked)}
    return ranked, names, meta


def bm25_expert_finding(session, os_client, topic, unit_people, top_k, field, depth):
    ranked, names, meta = candidates_for(session, os_client, topic, field, depth, unit_people)
    top = ranked[:top_k]
    return {
        "answers": [names.get(p, p) for p, _ in top],
        "answer_pids": [p for p, _ in top],
        "scores": [round(s, 6) for _, s in top],
        "pool_pids": [p for p, _ in ranked],
        "meta": meta,
    }


def bm25_latent_collab(session, os_client, topic, unit_people, top_k, field, depth):
    ranked, names, meta = candidates_for(session, os_client, topic, field, depth, unit_people)
    pairs = rank_pairs(ranked, top_k)
    n = len(ranked)
    meta = dict(meta, pair_pool=n * (n - 1) // 2)
    return {
        "answers": [frozenset({names.get(a, a), names.get(b, b)}) for a, b in pairs],
        "answer_pid_pairs": [list(pr) for pr in pairs],
        "pool_pids": [p for p, _ in ranked],
        "meta": meta,
    }


TECH_NO_TEMPORAL_QUERY = """
MATCH (p:Person)-[:AUTHORED]->(pub:Publication),
      (p)-[:INVENTED]->(pat:Patent)
WHERE pub.year IS NOT NULL AND trim(toString(pub.year)) <> ''
  AND (
      (pat.year_application IS NOT NULL AND trim(toString(pat.year_application)) <> '')
      OR (pat.year_patented IS NOT NULL AND trim(toString(pat.year_patented)) <> '')
  )
WITH p, pub, pat, toInteger(pub.year) AS pub_year,
     toInteger(coalesce(nullIf(trim(toString(pat.year_application)), ''),
                        nullIf(trim(toString(pat.year_patented)), ''))) AS patent_year
WHERE patent_year IS NOT NULL
RETURN p.id AS pid, pub.id AS pub_id,
       coalesce(pub.title, pub.title_en, pub.id) AS pub_label, pub_year,
       pat.id AS patent_id, coalesce(pat.title, pat.id) AS patent_label, patent_year
"""


def select_tech_rows(rows: List[Dict[str, Any]], top_k: int) -> List[Dict[str, Any]]:
    """SCOPE's own selection (two most recent publications per person-patent,
    then most recent patent first) applied WITHOUT the temporal predicate."""
    by_patent: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_patent[(str(r["pid"]), str(r["patent_id"]))].append(r)
    selected = []
    for key in sorted(by_patent, key=lambda k: (_id_key(k[0]), str(k[1]))):
        rs = sorted(by_patent[key], key=lambda r: (-int(r["pub_year"]), str(r["pub_label"])))
        selected.extend(rs[:2])
    selected.sort(key=lambda r: (-int(r["patent_year"]), -int(r["pub_year"]),
                                 str(r["patent_label"]), str(r["pub_label"])))
    return selected[:top_k]


def tech_transfer_no_temporal(session, unit_people: Optional[Set[str]], top_k: int):
    rows = [r.data() for r in session.run(TECH_NO_TEMPORAL_QUERY)]
    if unit_people is not None:
        rows = [r for r in rows if str(r["pid"]) in unit_people]
    pairs = {}
    for r in rows:
        pairs[(str(r["pub_id"]), str(r["patent_id"]))] = int(r["pub_year"]) >= int(r["patent_year"])
    top = select_tech_rows(rows, top_k)
    return {
        "answers": [(str(r["pub_label"]), str(r["patent_label"])) for r in top],
        "meta": {
            "pool_rows": len(rows),
            "pool_rows_invalid": sum(1 for r in rows if int(r["pub_year"]) >= int(r["patent_year"])),
            "pool_pairs": len(pairs),
            "pool_pairs_invalid": sum(1 for v in pairs.values() if v),
            "returned": len(top),
            "returned_invalid": sum(1 for r in top if int(r["pub_year"]) >= int(r["patent_year"])),
        },
    }


def coauthor_pairs_among(session, person_ids: List[str]) -> Set[FrozenSet[str]]:
    if len(person_ids) < 2:
        return set()
    rows = session.run(
        """
        MATCH (p1:Person)-[:AUTHORED]->(d)<-[:AUTHORED]-(p2:Person)
        WHERE p1.id IN $ids AND p2.id IN $ids AND p1.id < p2.id
        RETURN DISTINCT p1.id AS p1, p2.id AS p2
        """, ids=person_ids)
    return {frozenset({str(r["p1"]), str(r["p2"])}) for r in rows}

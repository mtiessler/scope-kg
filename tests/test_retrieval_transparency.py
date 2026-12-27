"""
Retrieval transparency and ranking inputs added to QueryResponse.

The pipeline must report which branch produced an answer (exact graph-keyword
grounding, fallback text retrieval, a direct graph pattern, or nothing), why a
fallback happened, and the counts it actually ranked by. These are unit tests
over a fake Neo4j session; they do not need the Docker services.
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Dict, List

import pytest

from api.models import EntityHit, QueryResponse, SubgraphStats
from api.pipeline import QueryPipeline


class _Row(dict):
    """Behaves like a neo4j Record: row["k"], row.get("k") and row.data()."""

    def data(self) -> Dict[str, Any]:
        return dict(self)


class _Session:
    def __init__(self, router):
        self._router = router

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def run(self, query: str, **params):
        return [_Row(r) for r in self._router(query, params)]


class _FakeNeo4j:
    def __init__(self, router, unit_people=None):
        self._database = "neo4j"
        self._driver = SimpleNamespace(session=lambda database=None: _Session(router))
        self._unit_people = unit_people or {}

    def find_people_by_unit(self, unit):
        return set(self._unit_people.get(unit, set()))


def _pipeline(router, unit_people=None, retrieved: List[EntityHit] | None = None) -> QueryPipeline:
    pipe = QueryPipeline.__new__(QueryPipeline)
    pipe._settings = SimpleNamespace(expert_threshold=3, entity_search_top_k=10)
    pipe._neo4j = _FakeNeo4j(router, unit_people)
    pipe._retrieve_entities = lambda **kwargs: list(retrieved or [])
    pipe._vocab_cache = [
        ("machine learning", "machine learning", 459),
        ("deep learning", "deep learning", 120),
        ("banana ripening", "banana ripening", 3),
    ]
    return pipe


def _kg_row(doc, pid, name, keyword, year="2021", doi=None, doc_type="Publication"):
    return {
        "doc_id": doc,
        "doc_type": doc_type,
        "doc_label": f"Title {doc}",
        "source": "org_sch",
        "keyword_label": keyword,
        "pid": pid,
        "person_label": name,
        "doc_year": year,
        "doc_doi": doi or f"10.1000/{doc}",
    }


def _kg_router(rows):
    def route(query, params):
        if "MATCH (k:Keyword)" in query and "WITH collect(DISTINCT k)" in query:
            return rows
        if "p1.id < p2.id" in query:  # global co-author check
            return []
        return []

    return route


# ---------------------------------------------------------------------------
# Keyword match classification
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "keyword,topic,expected",
    [
        ("machine learning", "machine learning", "exact"),
        ("Machine Learning", "machine learnings", "exact"),
        ("adversarial machine learning", "machine learning", "narrower"),
        ("bread", "banana bread", "partial"),
        ("learning", "machne learning", "partial"),
        ("deep learning", "machine learning", None),
        ("", "machine learning", None),
    ],
)
def test_classify_keyword_match(keyword, topic, expected):
    assert QueryPipeline._classify_keyword_match(keyword, topic) == expected
    # The boolean matcher used for grounding is unchanged: it accepts exactly these.
    assert QueryPipeline._keyword_matches_topic(keyword, topic) is (expected is not None)


# ---------------------------------------------------------------------------
# Evidence strength rule
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "args,expected",
    [
        (("exact_kg_match", "exact", False, True), "strong"),
        (("exact_kg_match", "narrower", False, True), "moderate"),
        (("exact_kg_match", "partial", False, True), "weak"),
        (("exact_kg_match", "exact", True, True), "weak"),
        (("fallback_retrieval", None, False, True), "weak"),
        (("graph_pattern", None, False, True), "moderate"),
        (("exact_kg_match", "exact", False, False), "none"),
    ],
)
def test_evidence_strength_rule(args, expected):
    strength, basis = QueryPipeline._evidence_strength(*args)
    assert strength == expected
    assert basis


def test_very_short_topic_is_weak():
    strength, _ = QueryPipeline._evidence_strength("exact_kg_match", "narrower", False, True, very_short_topic=True)
    assert strength == "weak"


# ---------------------------------------------------------------------------
# Exact knowledge-graph match
# ---------------------------------------------------------------------------


def _ml_rows():
    rows = []
    # Alice: 7 documents (more than the 5 listed in supporting facts)
    for i in range(7):
        rows.append(_kg_row(f"a{i}", "p1", "Alice", "machine learning", year=str(2015 + i)))
    rows.append(_kg_row("a0", "p1", "Alice", "adversarial machine learning", year="2015"))
    # Bob: 2 documents, one without a year
    rows.append(_kg_row("b0", "p2", "Bob", "machine learning", year="2020"))
    rows.append(_kg_row("b1", "p2", "Bob", "machine learning", year=""))
    # Carol: 1 document, below the default minimum of 2
    rows.append(_kg_row("c0", "p3", "Carol", "machine learning"))
    return rows


def test_exact_match_reports_strategy_keywords_and_strength():
    pipe = _pipeline(_kg_router(_ml_rows()))
    resp = pipe._fallback_topic_query("expert_finding", "q", "machine learning", None, None)
    assert resp is not None
    r = resp.retrieval
    assert r.strategy == "exact_kg_match"
    assert r.match_quality == "exact"
    assert r.evidence_strength == "strong"
    assert r.fallback_reason is None
    assert r.expert_threshold_requested == 2 and r.expert_threshold_applied == 2
    assert [m.keyword for m in r.matched_keywords] == ["machine learning", "adversarial machine learning"]
    assert r.matched_keywords[0].match == "exact"
    assert r.matched_keywords[0].document_count == 10  # a0..a6, b0, b1, c0
    assert r.matched_keywords[1].match == "narrower"
    assert r.suggestions == []
    assert r.warnings == []


def test_ranking_uses_full_document_count_and_aligns_with_facts():
    pipe = _pipeline(_kg_router(_ml_rows()))
    resp = pipe._fallback_topic_query("expert_finding", "q", "machine learning", None, None)
    ranking = resp.ranking
    assert ranking.criteria[0].startswith("Number of matching documents")
    assert len(ranking.answers) == len(resp.answers) == 2  # Carol is below the minimum

    alice = ranking.answers[0].people[0]
    assert ranking.answers[0].position == 1
    assert alice.name == "Alice"
    assert alice.document_count == 7  # not capped at the 5 listed facts
    assert alice.keyword_hits == 8
    assert (alice.first_year, alice.last_year) == (2015, 2021)

    facts = resp.answers[0]["derivation"]["supporting_facts"]
    assert len(facts) == 5 == len(alice.documents)
    assert [f["args"][1] for f in facts] == [d.title for d in alice.documents]
    assert alice.documents[0].doi == "10.1000/a0"
    assert alice.documents[0].year == 2015

    bob = ranking.answers[1].people[0]
    assert bob.document_count == 2
    assert (bob.first_year, bob.last_year) == (2020, 2020)  # the empty year is ignored


def test_existing_fields_are_unchanged_by_the_additions():
    pipe = _pipeline(_kg_router(_ml_rows()))
    resp = pipe._fallback_topic_query("expert_finding", "q", "machine learning", None, None)
    assert [a["args"][0] for a in resp.answers] == ["Alice", "Bob"]
    assert resp.answers[0]["derivation"]["rule_name"] == "kg_keyword_expert"
    assert resp.negative_constraints_checked == ["Matched KG keywords: adversarial machine learning, machine learning"]
    assert resp.answer_count == 2


def test_latent_collab_reports_pairs_and_whole_graph_coauthor_check():
    pipe = _pipeline(_kg_router(_ml_rows()))
    resp = pipe._fallback_topic_query("latent_collab", "q", "machine learning", None, None)
    assert resp.retrieval.coauthorship_check == "whole_graph"
    first = resp.ranking.answers[0]
    assert [p.name for p in first.people] == ["Alice", "Bob"]
    assert first.combined_document_count == 9
    assert first.min_document_count == 2


# ---------------------------------------------------------------------------
# Partial match: grounded, but weak
# ---------------------------------------------------------------------------


def test_partial_match_is_weak_and_names_the_unmatched_terms():
    rows = [_kg_row("d1", "p1", "Alice", "bread")]
    pipe = _pipeline(_kg_router(rows))
    resp = pipe._fallback_topic_query("expert_finding", "q", "banana bread", None, None)
    r = resp.retrieval
    assert r.strategy == "exact_kg_match"
    assert r.match_quality == "partial"
    assert r.unmatched_topic_terms == ["banana"]
    assert r.evidence_strength == "weak"
    codes = {w.code for w in r.warnings}
    assert {"partial_topic_match", "threshold_relaxed"} <= codes
    assert r.expert_threshold_applied == 1
    assert [s.keyword for s in r.suggestions] == ["banana ripening"]
    assert r.suggestions[0].reason == "shares_term"


# ---------------------------------------------------------------------------
# Fallback retrieval
# ---------------------------------------------------------------------------


def _fallback_router(query, params):
    if "WITH collect(DISTINCT k)" in query:
        return []  # no graph keyword matches
    if "WHERE d.id IN $doc_ids" in query:
        return [
            {"pid": "p1", "person_label": "Alice", "doc_id": "d2", "doc_label": "Doc 2", "source": "org_sch", "doc_year": "2019", "doc_doi": "10.1/d2"},
            {"pid": "p1", "person_label": "Alice", "doc_id": "d3", "doc_label": "Doc 3", "source": "org_sch", "doc_year": "2022", "doc_doi": None},
            {"pid": "p2", "person_label": "Bob", "doc_id": "d1", "doc_label": "Doc 1", "source": "org_sch", "doc_year": "2018", "doc_doi": "10.1/d1"},
            {"pid": "p2", "person_label": "Bob", "doc_id": "d3", "doc_label": "Doc 3", "source": "org_sch", "doc_year": "2022", "doc_doi": None},
        ]
    return []


_RETRIEVED = [EntityHit(id=f"d{i}", label=f"Doc {i}", entity_type="publication", score=1.0) for i in (1, 2, 3)]


def test_fallback_retrieval_is_labelled_weak_with_reason():
    pipe = _pipeline(_fallback_router, retrieved=_RETRIEVED)
    resp = pipe._fallback_topic_query("expert_finding", "q", "machne lerning", None, None)
    r = resp.retrieval
    assert r.strategy == "fallback_retrieval"
    assert r.fallback_reason == "no_keyword_match"
    assert r.fallback_detail
    assert r.evidence_strength == "weak"
    assert any(w.code == "fallback_retrieval" for w in r.warnings)
    assert r.suggestions and r.suggestions[0].keyword == "machine learning"
    assert r.suggestions[0].reason == "similar_spelling"
    # ranking inputs come from the retrieval itself
    alice = next(a for a in resp.ranking.answers if a.people[0].name == "Alice").people[0]
    assert alice.document_count == 2
    assert alice.best_retrieval_rank == 2
    assert [d.retrieval_rank for d in alice.documents] == [2, 3]


def test_fallback_latent_collab_skips_pairs_coauthored_in_retrieved_docs():
    pipe = _pipeline(_fallback_router, retrieved=_RETRIEVED)
    # Alice and Bob share d3, so no uncoauthored pair exists within the retrieved documents.
    assert pipe._fallback_topic_query("latent_collab", "q", "asdfgh", None, None) is None


def test_fallback_latent_collab_flags_local_coauthor_check():
    def router(query, params):
        rows = _fallback_router(query, params)
        return [r for r in rows if not (r.get("pid") == "p2" and r.get("doc_id") == "d3")] + (
            [{"pid": "p2", "person_label": "Bob", "doc_id": "d4", "doc_label": "Doc 4", "source": "org_sch", "doc_year": None, "doc_doi": None}]
            if "WHERE d.id IN $doc_ids" in query
            else []
        )

    retrieved = _RETRIEVED + [EntityHit(id="d4", label="Doc 4", entity_type="publication", score=1.0)]
    pipe = _pipeline(router, retrieved=retrieved)
    resp = pipe._fallback_topic_query("latent_collab", "q", "asdfgh", None, None)
    assert resp.retrieval.strategy == "fallback_retrieval"
    assert resp.retrieval.coauthorship_check == "retrieved_documents"
    assert any(w.code == "coauthorship_checked_locally" for w in resp.retrieval.warnings)
    assert resp.ranking.answers[0].combined_document_count == 4


def test_unknown_unit_is_reported_as_not_applied():
    pipe = _pipeline(_kg_router(_ml_rows()), unit_people={})
    resp = pipe._fallback_topic_query("expert_finding", "q", "machine learning", "Faculty of Nowhere", None)
    assert resp.retrieval.unit_filter_applied is False
    assert any(w.code == "unit_filter_not_applied" for w in resp.retrieval.warnings)


def test_unit_filter_applied_is_reported():
    pipe = _pipeline(_kg_router(_ml_rows()), unit_people={"Informatics": {"p1", "p2"}})
    resp = pipe._fallback_topic_query("expert_finding", "q", "machine learning", "Informatics", None)
    assert resp.retrieval.unit_filter_applied is True
    assert not any(w.code == "unit_filter_not_applied" for w in resp.retrieval.warnings)


# ---------------------------------------------------------------------------
# Suggestions
# ---------------------------------------------------------------------------


def test_suggestions_only_use_graph_keywords():
    pipe = _pipeline(_kg_router([]))
    assert pipe._keyword_suggestions("qwertz", ["qwertz"]) == []
    out = pipe._keyword_suggestions("deep lerning", ["lerning"])
    assert [s.keyword for s in out] == ["deep learning"]


def test_suggestions_survive_a_vocabulary_failure():
    pipe = _pipeline(_kg_router([]))
    pipe._vocab_cache = None

    def boom():
        raise RuntimeError("neo4j down")

    pipe._keyword_vocabulary = boom
    assert pipe._keyword_suggestions("deep lerning", ["lerning"]) == []


# ---------------------------------------------------------------------------
# Technology transfer
# ---------------------------------------------------------------------------


def _tt_router(query, params):
    if "(p)-[:INVENTED]->(pat:Patent)" in query:
        return [
            {
                "pid": "p1", "person_label": "Alice", "pub_id": "pub1", "pub_label": "Pub", "pub_year": "2016",
                "pub_source": "org_sch", "patent_id": "pat1", "patent_label": "Patent", "patent_year": "2020",
                "patent_source": "projects_patents", "pub_doi": "10.1/pub1", "patent_number": "EP-1-A1",
            }
        ]
    return []


def test_tech_transfer_reports_graph_pattern_and_chronology():
    pipe = _pipeline(_tt_router)
    resp = pipe._fallback_tech_transfer_query("tech_transfer", "q", None)
    assert resp.retrieval.strategy == "graph_pattern"
    assert resp.retrieval.evidence_strength == "moderate"
    a = resp.ranking.answers[0]
    assert a.publication.doi == "10.1/pub1" and a.publication.year == 2016
    assert a.patent.patent_number == "EP-1-A1" and a.patent.year == 2020
    assert a.years_between == 4
    assert a.people[0].name == "Alice" and a.people[0].document_count is None
    assert resp.ranking.criteria[0] == "Most recent patent year first"


def test_tech_transfer_without_chains_is_none():
    pipe = _pipeline(lambda q, p: [])
    resp = pipe._fallback_tech_transfer_query("tech_transfer", "q", None)
    assert resp.answer_count == 0
    assert resp.retrieval.strategy == "none"
    assert resp.retrieval.evidence_strength == "none"


# ---------------------------------------------------------------------------
# Backward compatibility
# ---------------------------------------------------------------------------


def test_response_without_new_fields_still_validates():
    resp = QueryResponse(
        template="expert_finding",
        question="q",
        seed_entities=[],
        subgraph=SubgraphStats(node_count=0, relationship_count=0, seed_entity_count=0),
        answers=[],
        intermediate_facts=[],
        supporting_paths=[],
        provenance=[],
        negative_constraints_checked=[],
        answer_count=0,
    )
    dumped = resp.model_dump()
    assert dumped["retrieval"] is None and dumped["ranking"] is None

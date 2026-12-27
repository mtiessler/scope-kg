"""
Person display names (api/person_names.py).

Some Person nodes store `name` surname-first ("Dalgaard Samir") while
first_name/last_name hold the parts. Everything a reader sees uses the display
name; the ranking keeps sorting on the stored label. These are unit tests over
a fake Neo4j session; they do not need the Docker services.
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest

from api.models import EntityHit
from api.person_names import person_display_name
from api.pipeline import QueryPipeline


# ---------------------------------------------------------------------------
# (a) Display-name construction
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name,first,last,fallback,expected",
    [
        # surname-first stored name: first + last wins
        ("Dalgaard Samir", "Samir", "Dalgaard", "Dalgaard Samir", "Samir Dalgaard"),
        # already in display order: unchanged
        ("Mustafo Sharekin", "Mustafo", "Sharekin", "Mustafo Sharekin", "Mustafo Sharekin"),
        # parts are trimmed and inner whitespace collapsed
        ("x", "  Anna  Maria ", " Zeller ", "x", "Anna Maria Zeller"),
        # only one part: stored name
        ("Dalgaard Samir", None, "Dalgaard", "Dalgaard Samir", "Dalgaard Samir"),
        ("Dalgaard Samir", "Samir", "", "Dalgaard Samir", "Dalgaard Samir"),
        ("Dalgaard Samir", "   ", "Dalgaard", "Dalgaard Samir", "Dalgaard Samir"),
        # no stored name: the single part present
        (None, None, "Dalgaard", "Dalgaard", "Dalgaard"),
        ("  ", "Samir", None, "Samir", "Samir"),
        # nothing: the fallback (ranking key, ultimately the node id)
        (None, None, None, "person:42", "person:42"),
        ("", "", "", "person:42", "person:42"),
    ],
)
def test_display_name_rules(name, first, last, fallback, expected):
    assert person_display_name(name, first, last, fallback) == expected


# ---------------------------------------------------------------------------
# Fake Neo4j session (same shape as tests/test_retrieval_transparency.py)
# ---------------------------------------------------------------------------


class _Row(dict):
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
    def __init__(self, router):
        self._database = "neo4j"
        self._driver = SimpleNamespace(session=lambda database=None: _Session(router))

    def find_people_by_unit(self, unit):
        return set()


def _pipeline(router, retrieved: Optional[List[EntityHit]] = None) -> QueryPipeline:
    pipe = QueryPipeline.__new__(QueryPipeline)
    pipe._settings = SimpleNamespace(expert_threshold=3, entity_search_top_k=10)
    pipe._neo4j = _FakeNeo4j(router)
    pipe._retrieve_entities = lambda **kwargs: list(retrieved or [])
    pipe._vocab_cache = []
    return pipe


# (pid, stored name, first_name, last_name). Every person has 2 documents and
# 2 keyword hits, so all ranking keys tie until the alphabetical tie-break.
# Sorted by stored name the order is p1 < p2 < p3 < p4; sorted by display
# name it would be p3 ("Anna Zeller") < p2 < p4 ("Rupert Garnelo") < p1.
PEOPLE = [
    ("p1", "Bernd Maier", "Bernd", "Maier"),
    ("p2", "Christa Huber", "Christa", "Huber"),
    ("p3", "Zeller Anna", "Anna", "Zeller"),
    ("p4", "Garnelo Rupert", "Rupert", "Garnelo"),
]
STORED = {pid: name for pid, name, _, _ in PEOPLE}
DISPLAY = {pid: f"{first} {last}" for pid, _, first, last in PEOPLE}


def _kg_rows(with_name_parts: bool) -> List[Dict[str, Any]]:
    rows = []
    for pid, name, first, last in PEOPLE:
        for k in range(2):
            row = {
                "doc_id": f"{pid}-d{k}",
                "doc_type": "Publication",
                "doc_label": f"Title {pid}-{k}",
                "source": "org_sch",
                "keyword_label": "machine learning",
                "pid": pid,
                "person_label": name,
                "doc_year": "2021",
                "doc_doi": None,
            }
            if with_name_parts:
                row.update(person_name=name, person_first_name=first, person_last_name=last)
            rows.append(row)
    return rows


def _kg_router(rows):
    def route(query, params):
        if "MATCH (k:Keyword)" in query and "WITH collect(DISTINCT k)" in query:
            return rows
        return []  # no co-authorship anywhere

    return route


def _people_order(resp) -> List[List[str]]:
    return [[p.name for p in a.people] for a in resp.ranking.answers]


# ---------------------------------------------------------------------------
# (b) Ranking unchanged; only labels change
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("template", ["expert_finding", "latent_collab"])
def test_ranking_order_is_unchanged_by_display_names(template):
    """Same graph rows with and without the name parts: identical ranking."""
    legacy = _pipeline(_kg_router(_kg_rows(with_name_parts=False)))
    current = _pipeline(_kg_router(_kg_rows(with_name_parts=True)))
    before = legacy._fallback_topic_query(template, "q", "machine learning", None, None)
    after = current._fallback_topic_query(template, "q", "machine learning", None, None)

    assert _people_order(after) == _people_order(before)
    assert [a.combined_document_count for a in after.ranking.answers] == [
        a.combined_document_count for a in before.ranking.answers
    ]
    assert after.answer_count == before.answer_count
    assert [e.id for e in after.seed_entities] == [e.id for e in before.seed_entities]
    assert after.provenance == before.provenance


def test_expert_tie_break_sorts_on_the_stored_name():
    pipe = _pipeline(_kg_router(_kg_rows(with_name_parts=True)))
    resp = pipe._fallback_topic_query("expert_finding", "q", "machine learning", None, None)
    # Stored-name order, not display order ("Anna Zeller" would come first).
    assert _people_order(resp) == [[STORED[p]] for p in ("p1", "p2", "p4", "p3")]
    assert resp.ranking.criteria[-1] == "Tie-break: name, alphabetically"


def test_pair_tie_break_sorts_on_the_stored_names():
    pipe = _pipeline(_kg_router(_kg_rows(with_name_parts=True)))
    resp = pipe._fallback_topic_query("latent_collab", "q", "machine learning", None, None)
    stored_pairs = _people_order(resp)
    assert stored_pairs == sorted(stored_pairs)
    assert stored_pairs[0] == ["Bernd Maier", "Christa Huber"]


def test_readable_strings_use_display_names():
    pipe = _pipeline(_kg_router(_kg_rows(with_name_parts=True)))
    resp = pipe._fallback_topic_query("latent_collab", "q", "machine learning", None, None)
    for answer, ranking in zip(resp.answers, resp.ranking.answers):
        p1, p2 = ranking.people
        assert [p1.display_name, p2.display_name] == answer["args"][:2]
        assert answer["fact"] == f"latent_collab({p1.display_name}, {p2.display_name}, machine learning)"
        for expert, person in zip(answer["derivation"]["supporting_facts"], (p1, p2)):
            assert expert["args"][0] == person.display_name
            assert expert["fact"].startswith(f"expert_in({person.display_name}, ")
            assert all(f["args"][0] == person.display_name for f in expert["derivation"]["supporting_facts"])
    stored = set(STORED.values()) - set(DISPLAY.values())  # the surname-first ones
    text = " ".join(resp.supporting_paths + resp.negative_constraints_checked)
    assert not any(s in text for s in stored)
    assert "NOT coauthor(Bernd Maier, Rupert Garnelo)" in resp.negative_constraints_checked
    assert any(p.startswith("Anna Zeller -[topic_doc]-> ") for p in resp.supporting_paths)


def test_person_evidence_keeps_stored_name_and_adds_display_name():
    pipe = _pipeline(_kg_router(_kg_rows(with_name_parts=True)))
    resp = pipe._fallback_topic_query("expert_finding", "q", "machine learning", None, None)
    by_stored = {a.people[0].name: a.people[0] for a in resp.ranking.answers}
    assert by_stored["Zeller Anna"].display_name == "Anna Zeller"
    assert by_stored["Bernd Maier"].display_name == "Bernd Maier"


def test_rows_without_name_parts_display_the_stored_label():
    pipe = _pipeline(_kg_router(_kg_rows(with_name_parts=False)))
    resp = pipe._fallback_topic_query("expert_finding", "q", "machine learning", None, None)
    for answer, ranking in zip(resp.answers, resp.ranking.answers):
        person = ranking.people[0]
        assert person.display_name == person.name == answer["args"][0]


# ---------------------------------------------------------------------------
# Fallback retrieval and technology transfer
# ---------------------------------------------------------------------------


def _fallback_router(query, params):
    if "WITH collect(DISTINCT k)" in query:
        return []
    if "WHERE d.id IN $doc_ids" in query:
        out = []
        for pid, name, first, last in PEOPLE[2:]:  # Zeller Anna, Garnelo Rupert
            for doc in ("d1", "d2"):
                out.append({
                    "pid": pid, "person_label": name, "person_name": name,
                    "person_first_name": first, "person_last_name": last,
                    "doc_id": f"{pid}-{doc}", "doc_label": f"Doc {pid}-{doc}", "source": "org_sch",
                    "doc_year": "2020", "doc_doi": None,
                })
        return out
    return []


def test_fallback_retrieval_ties_on_stored_name_and_displays_first_last():
    retrieved = [
        EntityHit(id=f"{pid}-{doc}", label=f"Doc {pid}-{doc}", entity_type="publication", score=1.0)
        for pid in ("p3", "p4") for doc in ("d1", "d2")
    ]
    pipe = _pipeline(_fallback_router, retrieved=retrieved)
    resp = pipe._fallback_topic_query("expert_finding", "q", "zzzz", None, None)
    assert resp.retrieval.strategy == "fallback_retrieval"
    # Tied on 2 documents: "Garnelo Rupert" < "Zeller Anna" (stored), as before.
    assert _people_order(resp) == [["Garnelo Rupert"], ["Zeller Anna"]]
    assert [a["args"][0] for a in resp.answers] == ["Rupert Garnelo", "Anna Zeller"]
    assert resp.supporting_paths[0].startswith("Rupert Garnelo -[relevant_doc]-> ")


def test_tech_transfer_displays_first_last_and_keeps_stored_label():
    def router(query, params):
        if "(p)-[:INVENTED]->(pat:Patent)" in query:
            return [{
                "pid": "p9", "person_label": "Samir Dalgaard", "person_name": "Dalgaard Samir",
                "person_first_name": "Samir", "person_last_name": "Dalgaard",
                "pub_id": "pub1", "pub_label": "Pub", "pub_year": "2016", "pub_source": "org_sch",
                "patent_id": "pat1", "patent_label": "Patent", "patent_year": "2020",
                "patent_source": "projects_patents", "pub_doi": None, "patent_number": None,
            }]
        return []

    resp = _pipeline(router)._fallback_tech_transfer_query("tech_transfer", "q", None)
    person = resp.ranking.answers[0].people[0]
    assert person.name == "Samir Dalgaard"  # unchanged trim(first_name + ' ' + last_name)
    assert person.display_name == "Samir Dalgaard"
    base = resp.answers[0]["derivation"]["supporting_facts"]
    assert base[0]["fact"] == "authored(Samir Dalgaard, Pub)"
    assert resp.supporting_paths == ["Samir Dalgaard -[authored]-> Pub", "Samir Dalgaard -[invented]-> Patent"]

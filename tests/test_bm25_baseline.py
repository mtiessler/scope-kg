"""Tests for the BM25 Model-2 baseline, the LLM response classifier and the
lenient person resolver used in the repaired Chapter 5 evaluation."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import bm25_baseline as bm  # noqa: E402
from build_bm25_index import build_doc  # noqa: E402
from llm_response_class import classify_llm_response  # noqa: E402
from jev_judge import PersonResolver, VERIFIED, AMBIGUOUS, ABSENT  # noqa: E402


# ---- Model 2 -------------------------------------------------------------

def test_model2_divides_document_score_among_its_people():
    hits = [("d1", 6.0), ("d2", 2.0)]
    people = {"d1": ["a", "b", "c"], "d2": ["a"]}
    s = bm.model2_scores(hits, people)
    assert s == {"a": pytest.approx(4.0), "b": pytest.approx(2.0), "c": pytest.approx(2.0)}


def test_model2_ignores_documents_without_people_and_duplicate_links():
    s = bm.model2_scores([("d1", 3.0), ("d2", 5.0)], {"d1": ["a", "a"]})
    assert s == {"a": pytest.approx(3.0)}


def test_ranking_breaks_ties_on_id_not_name():
    ranked = bm.rank_people({"10": 1.0, "9": 1.0, "2": 2.0})
    assert [p for p, _ in ranked] == ["2", "9", "10"]


def test_ranking_treats_float_noise_as_tie():
    ranked = bm.rank_people({"5": 0.1 + 0.2, "3": 0.3})
    assert [p for p, _ in ranked] == ["3", "5"]


def test_rank_pairs_orders_by_summed_score_and_has_no_coauthor_check():
    ranked = [("1", 3.0), ("2", 2.0), ("3", 1.0)]
    assert bm.rank_pairs(ranked, 10) == [("1", "2"), ("1", "3"), ("2", "3")]


def test_tech_selection_keeps_invalid_pairs():
    rows = [
        {"pid": "1", "patent_id": "P", "pub_id": "a", "pub_label": "A", "pub_year": 2020,
         "patent_label": "PX", "patent_year": 2018},
        {"pid": "1", "patent_id": "P", "pub_id": "b", "pub_label": "B", "pub_year": 2015,
         "patent_label": "PX", "patent_year": 2018},
    ]
    sel = bm.select_tech_rows(rows, 10)
    assert [r["pub_id"] for r in sel] == ["a", "b"]


def test_build_doc_publication_and_project_fields():
    pub = build_doc({"doc_type": "publication", "doc_id": 7, "title": "Datalog_x000D_ rules",
                     "abstract": "", "keywords": ["datalog", "datalog", " logic "]})
    assert pub["title"] == "Datalog rules"
    assert pub["keywords"] == ["datalog", "logic"]
    assert pub["text"] == "Datalog rules" and "logic" in pub["text_kw"]
    assert pub["has_abstract"] is False
    proj = build_doc({"doc_type": "project", "doc_id": "9", "title_en": "X", "title_original": "x",
                      "abstract_en": "A", "abstract_original": None, "short_description": "S",
                      "keywords": []})
    assert proj["title"] == "X" and proj["abstract"] == "A S"


# ---- response classes ---------------------------------------------------

@pytest.mark.parametrize("raw,cls", [
    ('["Greta Halvorsen", "Tomas Eklund"]', "answered"),
    ("```json\n[\"A B\"]\n```", "answered"),
    ("[]", "explicit_empty"),
    ("I do not know.\n\n[]", "explicit_empty"),
    ('["Hannes P. H. H. H. H. H. H. H. H. H. H. H.', "malformed"),
    ('["Samir Dalgaard", "Karl M. Göransson", "Stef', "malformed"),
    ("I cannot answer that.", "malformed"),
    ("[1, 2]", "malformed"),
])
def test_classify(raw, cls):
    assert classify_llm_response(raw, "expert_finding")["class"] == cls


def test_classify_degenerate_subtype_and_transport_error():
    out = classify_llm_response('["Hannes P. H. H. H. H. H. H. H. H. H.', "expert_finding")
    assert out["subtype"] == "degenerate_repetition"
    err = classify_llm_response(None, "expert_finding", error="Error code: 429 - rate")
    assert err == {"class": "transport_error", "subtype": "http_429", "items": 0}


def test_classify_latent_pairs():
    assert classify_llm_response('[["A B", "C D"]]', "latent_collab")["class"] == "answered"


# ---- lenient resolver ---------------------------------------------------

ROWS = [
    {"uid": "u1", "full_name": "Eklund Tomas", "first_name": "Tomas", "last_name": "Eklund"},
    {"uid": "u2", "full_name": "Tomas Eklund", "first_name": "Tomas", "last_name": "Eklund"},
    {"uid": "u3", "full_name": "Tomas S. Eklund", "first_name": "Tomas S.", "last_name": "Eklund"},
    {"uid": "u4", "full_name": "Malena Orduvan", "first_name": "Malena", "last_name": "Orduvan"},
    {"uid": "u5", "full_name": "Greta Halvorsen", "first_name": "Greta", "last_name": "Halvorsen"},
]


def test_exact_token_set_merges_name_orders_into_one_identity():
    R = PersonResolver(ROWS)
    a, b = R.resolve("Tomas Eklund"), R.resolve("Eklund Tomas")
    assert a["status"] == b["status"] == VERIFIED
    assert a["identity"] == b["identity"] and a["uids"] == ["u1", "u2"]
    assert a["canonical_name"] == b["canonical_name"]


def test_surname_initial_unique_is_verified():
    r = PersonResolver(ROWS).resolve("M. Orduvan")
    assert r["status"] == VERIFIED and r["tier"] == "surname_initial"


def test_multiple_identities_are_ambiguous_not_best_picked():
    r = PersonResolver(ROWS).resolve("T. Eklund")
    assert r["status"] == AMBIGUOUS and r["candidates"] == 2 and "identity" not in r


def test_surname_only_can_be_disabled_and_absent_names():
    R = PersonResolver(ROWS)
    assert R.resolve("Halvorsen")["status"] == VERIFIED
    assert R.resolve("Halvorsen", allow_surname_only=False)["status"] == ABSENT
    assert R.resolve("Nobody Here")["status"] == ABSENT

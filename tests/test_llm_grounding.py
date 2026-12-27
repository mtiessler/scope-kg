"""
Tests for the LLM grounding resolver.

The hallucination rate reported in Chapter 5 is only as trustworthy as this
resolver.  If it under-matches, honest answers are branded as fabrications; if
it over-matches, fabrications are waved through.  Both failures would be
invisible in the output, so they are pinned here.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from llm_grounding import (  # noqa: E402
    GraphGrounder, canonical_answer, ground_answers,
    TIER_EXACT, TIER_SURNAME_INIT, TIER_SURNAME_ONLY, TIER_ABSENT,
    _norm, _tokens,
)


# ---------------------------------------------------------------------------
# Pure normalisation — no database needed
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw,expected", [
    ("Greta Halvorsen", "greta halvorsen"),
    ("Malte Grötzner", "malte grotzner"),
    ("Frieda Stern-Falk", "frieda stern falk"),
    ("  Spaced   Out  ", "spaced out"),
    ("Kasimir V. Radekin", "kasimir v radekin"),
    ("", ""),
])
def test_norm_folds_accents_case_and_punctuation(raw, expected):
    assert _norm(raw) == expected


def test_tokens_are_order_insensitive():
    assert _tokens("Sundqvist Elias") == _tokens("Elias Sundqvist")


def test_canonical_answer_equates_reversed_names():
    assert canonical_answer("Sundqvist Elias") == canonical_answer("Elias Sundqvist")


def test_canonical_answer_keeps_distinct_people_distinct():
    assert canonical_answer("Greta Halvorsen") != canonical_answer("Tomas Eklund")


def test_canonical_answer_pair_order_does_not_matter():
    assert canonical_answer(["A Bee", "C Dee"]) == canonical_answer(["C Dee", "A Bee"])


def test_canonical_answer_folds_accents():
    assert canonical_answer("Malte Grötzner") == canonical_answer("Malte Grotzner")


# ---------------------------------------------------------------------------
# ground_answers aggregation — stub resolver, no database needed
# ---------------------------------------------------------------------------

class _StubGrounder:
    """Resolves anything containing 'real' as exact, everything else as absent."""

    def resolve_person(self, name):
        tier = TIER_EXACT if "real" in name.lower() else TIER_ABSENT
        return {"name": name, "tier": tier, "candidates": 1 if tier == TIER_EXACT else 0}

    def resolve_title(self, title, label):
        tier = TIER_EXACT if "real" in title.lower() else TIER_ABSENT
        return {"title": title, "tier": tier, "candidates": 1 if tier == TIER_EXACT else 0}


def test_ground_answers_expert_finding_counts_and_rate():
    out = ground_answers(_StubGrounder(), "expert_finding",
                         ["real one", "fake one", "real two", "fake two"])
    assert out["entities_named"] == 4
    assert out["grounded"] == 2
    assert out["not_in_graph"] == 2
    assert out["hallucination_rate_pct"] == 50.0


def test_ground_answers_latent_collab_resolves_both_members_of_each_pair():
    out = ground_answers(_StubGrounder(), "latent_collab",
                         [frozenset({"real a", "fake b"})])
    assert out["entities_named"] == 2, "a pair must contribute TWO entities, not one"
    assert out["not_in_graph"] == 1


def test_ground_answers_tech_transfer_resolves_publication_and_patent():
    out = ground_answers(_StubGrounder(), "tech_transfer",
                         [("real paper", "fake patent")])
    assert out["entities_named"] == 2
    assert out["not_in_graph"] == 1


def test_ground_answers_empty_list_yields_none_rate_not_zero():
    """An abstaining model must not be scored as 0% hallucination."""
    out = ground_answers(_StubGrounder(), "expert_finding", [])
    assert out["entities_named"] == 0
    assert out["hallucination_rate_pct"] is None


# ---------------------------------------------------------------------------
# Resolver against the real graph — skipped when Neo4j is unavailable
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def grounder():
    try:
        from neo4j import GraphDatabase
        driver = GraphDatabase.driver("bolt://localhost:7687", auth=("neo4j", "12345678"))
        driver.verify_connectivity()
    except Exception as exc:
        pytest.skip(f"Neo4j unavailable: {exc}")
    g = GraphGrounder(driver, "neo4j")
    yield g
    driver.close()


@pytest.mark.parametrize("name", [
    "Greta Halvorsen",
    "Halvorsen Greta",          # reversed
    "Samir Dalgaard",
    "Elias Sundqvist",      # graph stores "Sundqvist Elias"
    "Frieda Stern-Falk",  # hyphenated
])
def test_real_researchers_resolve_as_grounded(grounder, name):
    assert grounder.resolve_person(name)["tier"] != TIER_ABSENT


def test_initial_only_still_resolves(grounder):
    assert grounder.resolve_person("G. Halvorsen")["tier"] == TIER_SURNAME_INIT


@pytest.mark.parametrize("name", [
    "Zzyzx Qwertyuiop",
    "Bartholomew Fizzlewhump",
    "Xxqq Vvzzmm",
])
def test_fabricated_names_are_reported_absent(grounder, name):
    assert grounder.resolve_person(name)["tier"] == TIER_ABSENT


def test_titles_resolve_against_the_right_label(grounder):
    assert grounder.resolve_title(
        "A Completely Fabricated Paper About Nothing At All", "Publication"
    )["tier"] == TIER_ABSENT

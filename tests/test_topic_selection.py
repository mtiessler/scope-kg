"""
Tests for query-suite topic selection.

Which topics enter the suite determines what the evaluation measures, so the
filtering rules are pinned here.  The risk guarded against is a stoplist that
quietly removes real research areas, which would shrink the suite toward
whatever the system under test happens to handle well.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from select_query_topics import is_topical, stratify  # noqa: E402


@pytest.mark.parametrize("term", [
    "datalog", "density functional theory", "approximation algorithms",
    "geopolymers", "rydberg molecules", "finite element method",
    "enterprise resource planning", "high performance computing",
])
def test_genuine_research_topics_are_kept(term):
    assert is_topical(term)


@pytest.mark.parametrize("term", [
    "article", "human", "humans", "controlled study", "nonhuman",
    "conference paper", "priority journal", "erratum",
])
def test_indexing_artefacts_are_dropped(term):
    assert not is_topical(term)


@pytest.mark.parametrize("term", [
    "general physics and astronomy", "general materials science",
])
def test_scopus_subject_buckets_are_dropped(term):
    assert not is_topical(term)


@pytest.mark.parametrize("term", ["", None, "   ", "ab", "7", "x"])
def test_degenerate_terms_are_dropped(term):
    assert not is_topical(term)


def test_filter_is_case_insensitive():
    assert not is_topical("Article")
    assert not is_topical("CONTROLLED STUDY")


def test_stratify_splits_on_publication_count():
    rows = [
        {"name": "big", "pubs": 400}, {"name": "edge-head", "pubs": 200},
        {"name": "mid", "pubs": 100}, {"name": "edge-mid", "pubs": 30},
        {"name": "small", "pubs": 10},
    ]
    s = stratify(rows)
    assert [r["name"] for r in s["head"]] == ["big", "edge-head"]
    assert [r["name"] for r in s["mid"]] == ["mid", "edge-mid"]
    assert [r["name"] for r in s["tail"]] == ["small"]


def test_stratify_loses_nothing():
    rows = [{"name": str(i), "pubs": i} for i in range(1, 400)]
    s = stratify(rows)
    assert len(s["head"]) + len(s["mid"]) + len(s["tail"]) == len(rows)


def test_sampling_is_deterministic_under_a_fixed_seed():
    import random
    pool = [{"name": f"t{i}", "pubs": 50} for i in range(100)]
    a = random.Random(42).sample(pool, 10)
    b = random.Random(42).sample(pool, 10)
    assert a == b, "a reproducible suite requires a seeded sample"

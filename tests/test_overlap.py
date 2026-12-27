"""
Tests for answer_overlap.

The overlap figure is cited directly in Chapter 5.  It previously compared raw
strings, which misses genuine agreement because the graph stores person names
in both orders ("Sundqvist Elias" next to "Luca Benvenuti" in a single
result set).  These tests pin the corrected behaviour AND pin the legacy raw
figure, so the size of the correction can never drift unnoticed.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from evaluate_rectorkg_current import answer_overlap  # noqa: E402


def test_identical_sets_overlap_fully():
    out = answer_overlap(["Greta Halvorsen", "Tomas Eklund"],
                         ["Greta Halvorsen", "Tomas Eklund"])
    assert out["overlap_pct"] == 100.0
    assert out["shared"] == 2


def test_disjoint_sets_do_not_overlap():
    out = answer_overlap(["Greta Halvorsen"], ["Jonas Keller"])
    assert out["shared"] == 0
    assert out["overlap_pct"] == 0.0


def test_reversed_name_order_counts_as_agreement():
    """The regression this whole change exists for."""
    out = answer_overlap(["Sundqvist Elias"], ["Elias Sundqvist"])
    assert out["shared"] == 1
    assert out["overlap_pct"] == 100.0


def test_raw_figure_still_reports_the_old_miss():
    """The legacy field must keep understating, so the correction stays visible."""
    out = answer_overlap(["Sundqvist Elias"], ["Elias Sundqvist"])
    assert out["shared_raw"] == 0
    assert out["overlap_pct_raw"] == 0.0
    assert out["shared"] > out["shared_raw"]


def test_accented_and_unaccented_spellings_agree():
    out = answer_overlap(["Malte Grötzner"], ["Malte Grotzner"])
    assert out["shared"] == 1


def test_pairs_match_regardless_of_member_order():
    a = [frozenset({"Alice Ann", "Bob Bee"})]
    b = [frozenset({"Bob Bee", "Alice Ann"})]
    assert answer_overlap(a, b)["shared"] == 1


def test_pair_answers_given_as_tuples_match_frozensets():
    a = [frozenset({"Alice Ann", "Bob Bee"})]
    b = [("Bob Bee", "Alice Ann")]
    assert answer_overlap(a, b)["shared"] == 1


def test_distinct_pairs_do_not_collapse():
    a = [frozenset({"Alice Ann", "Bob Bee"})]
    b = [frozenset({"Alice Ann", "Carol Cee"})]
    assert answer_overlap(a, b)["shared"] == 0


def test_empty_sets_do_not_divide_by_zero():
    out = answer_overlap([], [])
    assert out["overlap_pct"] == 0.0
    assert out["shared"] == 0


def test_empty_against_populated_is_zero_not_error():
    out = answer_overlap(["Greta Halvorsen"], [])
    assert out["shared"] == 0
    assert out["baseline_k"] == 0


def test_percentage_is_relative_to_the_rectorkg_set():
    out = answer_overlap(["A One", "B Two"], ["A One", "B Two", "C Three", "D Four"])
    assert out["rectorkg_k"] == 2
    assert out["shared"] == 2
    assert out["overlap_pct"] == 100.0


def test_duplicates_within_a_set_are_deduplicated():
    out = answer_overlap(["Greta Halvorsen", "Halvorsen Greta"], ["Greta Halvorsen"])
    assert out["rectorkg_k"] == 1, "reversed duplicates must collapse to one person"
    assert out["shared"] == 1


def test_note_documents_which_field_to_cite():
    out = answer_overlap(["X Y"], ["X Y"])
    assert "canonical" in out["comparison_note"]
    assert "UNDERSTATE" in out["comparison_note"]

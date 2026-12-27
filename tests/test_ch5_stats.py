"""
Tests for the Chapter 5 statistics: precision definitions and bootstrap
determinism.  These decide every CI in the chapter, so the conventions are
pinned: undefined is not zero, micro pools names, macro averages topics, the
bootstrap is reproducible and differences are paired.
"""

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import ch5_stats as cs  # noqa: E402


def test_micro_pools_names():
    rows = [(10, 9), (2, 0)]
    assert cs.micro_precision(rows) == pytest.approx(9 / 12)


def test_macro_averages_topics():
    rows = [(10, 9), (2, 0)]
    assert cs.macro_precision(rows) == pytest.approx((0.9 + 0.0) / 2)


def test_topics_without_verified_names_are_ignored_not_zero():
    rows = [(10, 5), (0, 0)]
    assert cs.micro_precision(rows) == pytest.approx(0.5)
    assert cs.macro_precision(rows) == pytest.approx(0.5)


def test_no_verified_names_is_undefined():
    assert cs.micro_precision([(0, 0), (0, 0)]) is None
    assert cs.macro_precision([]) is None


def test_counts_from_verdicts_threshold_and_unverifiable():
    vs = [{"verifiable": True, "noul": 0.5}, {"verifiable": True, "noul": 0.49},
          {"verifiable": False, "noul": None}, {"verifiable": True, "noul": 0.8}]
    assert cs.counts_from_verdicts(vs, 0.5) == (3, 2)
    assert cs.counts_from_verdicts(vs, 0.8) == (3, 1)


def test_bootstrap_is_deterministic_for_fixed_seed():
    rows = [(10, i % 10) for i in range(26)]
    a = cs.precision_ci(rows, B=2000, seed=7)
    cs._INDEX_CACHE.clear()
    b = cs.precision_ci(rows, B=2000, seed=7)
    assert a == b


def test_bootstrap_changes_with_seed():
    rows = [(10, i % 10) for i in range(26)]
    a = cs.precision_ci(rows, B=2000, seed=7)
    b = cs.precision_ci(rows, B=2000, seed=8)
    assert (a["lo"], a["hi"]) != (b["lo"], b["hi"])


def test_vectorised_matches_scalar_on_resamples():
    rows = [(10, 3), (8, 8), (0, 0), (5, 1), (10, 10)]
    idx = cs.bootstrap_indices(len(rows), B=50, seed=3)
    for stat in ("micro", "macro"):
        vec = cs._vectorised(rows, idx, stat)
        for b in range(50):
            res = [rows[i] for i in idx[b]]
            want = cs.STATS[stat](res)
            if want is None:
                assert np.isnan(vec[b])
            else:
                assert vec[b] == pytest.approx(want)


def test_ci_brackets_point_estimate():
    rows = [(10, i % 7) for i in range(26)]
    ci = cs.precision_ci(rows, B=2000, seed=1)
    assert ci["lo"] <= ci["point"] <= ci["hi"]


def test_paired_difference_of_identical_systems_is_exactly_zero():
    rows = [(10, i % 10) for i in range(26)]
    d = cs.paired_diff_ci(rows, rows, B=1000, seed=1)
    assert d["point"] == 0 and d["lo"] == 0 and d["hi"] == 0


def test_paired_difference_detects_dominance():
    a = [(10, 9)] * 20
    b = [(10, 2)] * 20
    d = cs.paired_diff_ci(a, b, B=1000, seed=1)
    assert d["point"] == pytest.approx(0.7)
    assert d["excludes_zero"]


def test_paired_rows_must_align():
    with pytest.raises(ValueError):
        cs.paired_diff_ci([(1, 1)], [(1, 1), (1, 0)])


def test_duplicate_slots_detects_name_variants_of_one_person():
    from analyse_ch5 import duplicate_slots
    names = ["Eklund Tomas", "Greta Halvorsen", "Tomas S. Eklund", "Halvorsen Greta", "Anna Eklund"]
    assert duplicate_slots(names) == [2, 3]

"""
Tests for the Jev adjudication layer.

precision_at_k decides how every arm is scored, and its treatment of
unverifiable answers is a judgement call with real consequences: counting them
as wrong would punish arms that answer a lot, counting them as right would
reward fabrication.  They are excluded from the denominator and reported
separately, which is pinned here.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from jev_judge import (  # noqa: E402
    precision_at_k, RELEVANCE_THRESHOLD, RELEVANCE_THRESHOLD_STRICT,
)


def v(name, noul, verifiable=True):
    return {
        "name": name, "topic": "t", "verifiable": verifiable,
        "noul": noul,
        "relevant": (noul is not None and noul >= RELEVANCE_THRESHOLD),
        "relevant_strict": (noul is not None and noul >= RELEVANCE_THRESHOLD_STRICT),
    }


def test_all_relevant_gives_precision_one():
    out = precision_at_k([v("a", 0.9), v("b", 0.95)])
    assert out["precision"] == 1.0
    assert out["relevant"] == 2


def test_none_relevant_gives_precision_zero():
    out = precision_at_k([v("a", 0.02), v("b", 0.07)])
    assert out["precision"] == 0.0


def test_unverifiable_excluded_from_denominator_not_counted_wrong():
    """Two relevant, one unjudgeable -> 1.0 over 2, not 0.667 over 3."""
    out = precision_at_k([v("a", 0.9), v("b", 0.9), v("c", None, verifiable=False)])
    assert out["k"] == 3
    assert out["verifiable"] == 2
    assert out["unverifiable"] == 1
    assert out["precision"] == 1.0


def test_unverifiable_is_reported_not_hidden():
    out = precision_at_k([v("a", None, verifiable=False)])
    assert out["unverifiable"] == 1
    assert out["precision"] is None, "no verifiable answers must not read as 0.0"


def test_empty_answer_set_yields_none_not_zero():
    """An abstaining arm must not be scored as perfectly wrong."""
    out = precision_at_k([])
    assert out["precision"] is None
    assert out["k"] == 0


def test_strict_threshold_is_stricter():
    verdicts = [v("a", 0.6), v("b", 0.95)]
    assert precision_at_k(verdicts)["precision"] == 1.0
    assert precision_at_k(verdicts, strict=True)["precision"] == 0.5


def test_threshold_boundary_is_inclusive():
    assert precision_at_k([v("a", RELEVANCE_THRESHOLD)])["precision"] == 1.0
    assert precision_at_k([v("a", RELEVANCE_THRESHOLD_STRICT)],
                          strict=True)["precision"] == 1.0


def test_reported_threshold_matches_the_mode_used():
    assert precision_at_k([v("a", 0.9)])["threshold"] == RELEVANCE_THRESHOLD
    assert precision_at_k([v("a", 0.9)], strict=True)["threshold"] == RELEVANCE_THRESHOLD_STRICT


def test_k_counts_every_answer_including_unverifiable():
    out = precision_at_k([v("a", 0.9), v("b", None, verifiable=False),
                          v("c", 0.1)])
    assert out["k"] == 3 and out["verifiable"] == 2 and out["unverifiable"] == 1

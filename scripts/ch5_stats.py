#!/usr/bin/env python3
"""
Statistics for the Chapter 5 relevance evaluation.

Unit of resampling is the TOPIC (query).  Names within a topic are not
independent -- they share a question, a judge prompt and a retrieval -- so a
bootstrap over names would understate the uncertainty.  Every system is scored
on the same resampled topic indices, which makes differences PAIRED.

Precision definitions (per system, over a set of topics T)
----------------------------------------------------------
For topic t let v_t be the number of returned names that were judged
(verified) and r_t the number judged relevant (noul >= threshold).

    micro (pooled)  P = sum_t r_t / sum_t v_t        over t with v_t > 0
    macro           P = mean_t (r_t / v_t)           over t with v_t > 0

A topic on which a system returned nothing verifiable contributes nothing to
either: precision is undefined there, not zero.  This is the definition used by
adjudicate_ch5.py (micro), so the headline numbers are unchanged by moving the
computation here.

Bootstrap
---------
``B`` resamples of topic indices are drawn ONCE from ``numpy.random.
RandomState(seed)`` and shared by all statistics computed with the same
(n_topics, B, seed), so CIs are reproducible bit-for-bit and differences are
paired.  The 95% interval is the percentile interval.  Resamples in which a
statistic is undefined (no verified names at all) are dropped and counted.
"""

from __future__ import annotations

import math
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

DEFAULT_B = 10_000
DEFAULT_SEED = 20261008

Row = Tuple[int, int]          # (verified, relevant) for one topic


# ---------------------------------------------------------------------------
# Point estimates
# ---------------------------------------------------------------------------

def micro_precision(rows: Sequence[Row]) -> Optional[float]:
    v = sum(r[0] for r in rows)
    if v == 0:
        return None
    return sum(r[1] for r in rows) / v


def macro_precision(rows: Sequence[Row]) -> Optional[float]:
    vals = [r[1] / r[0] for r in rows if r[0] > 0]
    if not vals:
        return None
    return float(sum(vals) / len(vals))


STATS: Dict[str, Callable[[Sequence[Row]], Optional[float]]] = {
    "micro": micro_precision,
    "macro": macro_precision,
}


def counts_from_verdicts(verdicts: Sequence[dict], threshold: float = 0.5) -> Row:
    """(verified, relevant) for one topic from a list of verdict dicts."""
    judged = [v for v in verdicts if v.get("verifiable") and v.get("noul") is not None]
    return len(judged), sum(1 for v in judged if v["noul"] >= threshold)


# ---------------------------------------------------------------------------
# Bootstrap
# ---------------------------------------------------------------------------

_INDEX_CACHE: Dict[Tuple[int, int, int], np.ndarray] = {}


def bootstrap_indices(n: int, B: int = DEFAULT_B, seed: int = DEFAULT_SEED) -> np.ndarray:
    key = (n, B, seed)
    if key not in _INDEX_CACHE:
        rs = np.random.RandomState(seed)
        _INDEX_CACHE[key] = rs.randint(0, n, size=(B, n))
    return _INDEX_CACHE[key]


def _vectorised(rows: Sequence[Row], idx: np.ndarray, stat: str) -> np.ndarray:
    v = np.array([r[0] for r in rows], dtype=float)
    r = np.array([r[1] for r in rows], dtype=float)
    V = v[idx]
    R = r[idx]
    if stat == "micro":
        num = R.sum(axis=1)
        den = V.sum(axis=1)
        with np.errstate(invalid="ignore", divide="ignore"):
            out = np.where(den > 0, num / np.where(den > 0, den, 1), np.nan)
        return out
    if stat == "macro":
        with np.errstate(invalid="ignore", divide="ignore"):
            p = np.where(V > 0, R / np.where(V > 0, V, 1), np.nan)
        cnt = np.sum(~np.isnan(p), axis=1)
        s = np.nansum(p, axis=1)
        return np.where(cnt > 0, s / np.where(cnt > 0, cnt, 1), np.nan)
    raise ValueError(stat)


def _ci(samples: np.ndarray, alpha: float = 0.05) -> Tuple[Optional[float], Optional[float], int]:
    ok = samples[~np.isnan(samples)]
    dropped = int(samples.size - ok.size)
    if ok.size == 0:
        return None, None, dropped
    lo, hi = np.percentile(ok, [100 * alpha / 2, 100 * (1 - alpha / 2)])
    return float(lo), float(hi), dropped


def precision_ci(rows: Sequence[Row], stat: str = "micro", B: int = DEFAULT_B,
                 seed: int = DEFAULT_SEED) -> Dict[str, Optional[float]]:
    point = STATS[stat](rows)
    if not rows:
        return {"point": None, "lo": None, "hi": None, "n_topics": 0, "dropped": 0}
    idx = bootstrap_indices(len(rows), B, seed)
    lo, hi, dropped = _ci(_vectorised(rows, idx, stat))
    return {"point": point, "lo": lo, "hi": hi, "n_topics": len(rows),
            "n_topics_with_verified": sum(1 for r in rows if r[0] > 0),
            "dropped": dropped}


def paired_diff_ci(rows_a: Sequence[Row], rows_b: Sequence[Row], stat: str = "micro",
                   B: int = DEFAULT_B, seed: int = DEFAULT_SEED) -> Dict[str, Optional[float]]:
    """CI of stat(A) - stat(B), A and B aligned topic-by-topic."""
    if len(rows_a) != len(rows_b):
        raise ValueError("rows must be aligned on the same topics")
    pa, pb = STATS[stat](rows_a), STATS[stat](rows_b)
    point = None if pa is None or pb is None else pa - pb
    if not rows_a:
        return {"point": None, "lo": None, "hi": None, "n_topics": 0, "dropped": 0}
    idx = bootstrap_indices(len(rows_a), B, seed)
    d = _vectorised(rows_a, idx, stat) - _vectorised(rows_b, idx, stat)
    lo, hi, dropped = _ci(d)
    ok = d[~np.isnan(d)]
    p_le0 = float(np.mean(ok <= 0)) if ok.size else None
    return {"point": point, "lo": lo, "hi": hi, "n_topics": len(rows_a),
            "dropped": dropped,
            "share_resamples_le_0": p_le0,
            "p_two_sided": bootstrap_p(ok),
            "excludes_zero": (lo is not None and (lo > 0 or hi < 0))}


def bootstrap_p(diffs: np.ndarray) -> Optional[float]:
    """Two-sided bootstrap p-value for H0: difference = 0.

    p = min(1, 2 * min(#(d* <= 0) + 1, #(d* >= 0) + 1) / (B' + 1)), B' the
    number of defined resamples.  The +1 keeps p > 0 (resolution 1/(B'+1)).
    A percentile CI excluding 0 corresponds to p < 0.05 up to that resolution.
    """
    if diffs.size == 0:
        return None
    n = diffs.size
    le = int(np.sum(diffs <= 0))
    ge = int(np.sum(diffs >= 0))
    return float(min(1.0, 2 * min(le + 1, ge + 1) / (n + 1)))


def holm(pvalues: Sequence[float], alpha: float = 0.05) -> Tuple[List[float], List[bool]]:
    """Holm-Bonferroni step-down adjusted p-values and rejections (FWER alpha)."""
    m = len(pvalues)
    order = sorted(range(m), key=lambda i: pvalues[i])
    adj = [0.0] * m
    running = 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (m - rank) * pvalues[i]))
        adj[i] = running
    return adj, [a <= alpha for a in adj]


def subset(rows: Sequence[Row], mask: Sequence[bool]) -> List[Row]:
    return [r for r, m in zip(rows, mask) if m]


def fmt_ci(d: Dict[str, Optional[float]], nd: int = 3) -> str:
    if d.get("point") is None:
        return "n/a"
    if d.get("lo") is None:
        return f"{d['point']:.{nd}f}"
    return f"{d['point']:.{nd}f} [{d['lo']:.{nd}f}, {d['hi']:.{nd}f}]"


def is_close(a: Optional[float], b: Optional[float], tol: float = 1e-9) -> bool:
    if a is None or b is None:
        return a is b
    return math.isclose(a, b, abs_tol=tol)

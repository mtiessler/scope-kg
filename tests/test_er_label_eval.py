"""Unit tests for the pairwise scoring in scripts/er_label_eval.py."""

import importlib.util
from pathlib import Path

import pandas as pd

_SPEC = importlib.util.spec_from_file_location(
    "er_label_eval", Path(__file__).resolve().parents[1] / "scripts" / "er_label_eval.py"
)
er = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(er)


def test_norm_orcid_label():
    assert er._norm_orcid_label("0000-0002-1825-0097") == "0000000218250097"
    assert er._norm_orcid_label("0000-0002-1825-009x") == "000000021825009X"
    assert er._norm_orcid_label("123") == ""
    assert er._norm_orcid_label(None) == ""


def test_pairs_from_clusters_only_within_cluster_and_keyset():
    cluster_of = {"a": "u1", "b": "u1", "c": "u1", "d": "u2", "e": "u3"}
    pairs = {frozenset(p) for p in er._pairs_from_clusters(cluster_of, ["a", "b", "c", "d"])}
    assert pairs == {frozenset(("a", "b")), frozenset(("a", "c")), frozenset(("b", "c"))}


def test_score_assignment_counts(tmp_path):
    # Records: a,b share ORCID X; c has ORCID Y; d,e have no ORCID.
    assign = pd.DataFrame({
        "source": ["s"] * 5,
        "id": ["a", "b", "c", "d", "e"],
        "uid": ["u1", "u1", "u1", "u2", "u2"],
    })
    path = tmp_path / "assign.csv"
    assign.to_csv(path, index=False)
    keys = {("s", k) for k in "abcde"}
    labels = {("s", "a"): "X", ("s", "b"): "X", ("s", "c"): "Y", ("s", "d"): "", ("s", "e"): ""}
    res = er._score_assignment(path, None, keys, labels, positives=1)
    # labelled predicted pairs: (a,b) TP, (a,c) FP, (b,c) FP
    assert res["true_positives"] == 1
    assert res["false_positives"] == 2
    assert res["recall"] == 1.0
    assert abs(res["precision"] - 1 / 3) < 1e-3
    # (d,e) is the only pair with an unlabelled record; both records linked
    assert res["pairs_with_unlabelled_record"] == 1
    assert res["unlabelled_records_linked"] == 2

"""
Tests for the judge's v2 evidence (2026-10-11 re-adjudication).

The v1 evidence showed the judge at most 25 titles per person in alphabetical
order, an arbitrary slice for prolific researchers.  v2 shows everything,
labelled by type, and falls back to a seeded, type-stratified random sample
only when a person would not fit the endpoint's input limit.  What must hold:

* deterministic: same person -> same evidence, run after run;
* topic-independent: the evidence never depends on the topic being judged;
* type-labelled: the state says which titles are publications, projects and
  patents, and says so when it shows a sample;
* v1 reproduces the 2026-10-08 payload byte for byte, so the old cache stays
  valid for the old artefacts.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import jev_judge as jj  # noqa: E402
from jev_judge import (  # noqa: E402
    EVIDENCE_V1, EVIDENCE_V2, build_questions, evidence_chars, evidence_seed,
    format_state_v2, normalise_items, select_evidence,
)


def _items(n_pub=40, n_proj=8, n_pat=2):
    rows = [("publication", f"Paper {i:03d} on topic {i % 7}") for i in range(n_pub)]
    rows += [("project", f"Project {i:03d}") for i in range(n_proj)]
    rows += [("patent", f"Patent {i:03d}") for i in range(n_pat)]
    return normalise_items(rows)


# ---------------------------------------------------------------------------
# normalisation
# ---------------------------------------------------------------------------

def test_normalise_dedups_case_and_whitespace_within_type_only():
    rows = [("publication", "Datalog in  Wonderland"),
            ("publication", "datalog in wonderland"),
            ("project", "Datalog in Wonderland")]
    out = normalise_items(rows)
    assert len(out) == 2
    assert {t for t, _ in out} == {"publication", "project"}


def test_normalise_order_is_independent_of_input_order():
    rows = [("patent", "Z"), ("publication", "b"), ("project", "a"),
            ("publication", "A paper"), ("publication", "B")]
    assert normalise_items(rows) == normalise_items(list(reversed(rows)))
    out = normalise_items(rows)
    assert [t for t, _ in out] == ["publication"] * 2 + ["project", "patent"]


def test_normalise_drops_unknown_types_and_blank_titles():
    out = normalise_items([("other", "x"), ("publication", "   "),
                           ("publication", None), ("publication", "ok")])
    assert out == [("publication", "ok")]


# ---------------------------------------------------------------------------
# selection: everything when it fits
# ---------------------------------------------------------------------------

def test_all_items_shown_when_within_budget():
    items = _items()
    shown, meta = select_evidence(items, ["u1"], budget_chars=10**6)
    assert shown == items
    assert meta["evidence_sampled"] is False
    assert meta["evidence_count"] == meta["evidence_total"] == len(items)
    assert meta["evidence_by_type"] == {"publication": 40, "project": 8, "patent": 2}


def test_not_capped_at_25_like_v1():
    items = _items(n_pub=300, n_proj=0, n_pat=0)
    shown, meta = select_evidence(items, ["u1"])
    assert len(shown) == 300 and not meta["evidence_sampled"]


# ---------------------------------------------------------------------------
# selection: safety-net sample
# ---------------------------------------------------------------------------

def test_sample_fits_budget_and_is_flagged():
    items = _items(n_pub=400, n_proj=50, n_pat=5)
    budget = evidence_chars(items) // 4
    shown, meta = select_evidence(items, ["u1", "u2"], budget_chars=budget)
    assert meta["evidence_sampled"] is True
    assert evidence_chars(shown) <= budget
    assert meta["evidence_total"] == len(items)
    assert 0 < meta["evidence_count"] == len(shown) < len(items)


def test_sample_is_deterministic():
    items = _items(n_pub=400, n_proj=50, n_pat=5)
    budget = evidence_chars(items) // 3
    a = select_evidence(items, ["u2", "u1"], budget_chars=budget)
    b = select_evidence(items, ["u1", "u2"], budget_chars=budget)   # uid order irrelevant
    assert a == b


def test_sample_depends_on_person_not_on_anything_else():
    items = _items(n_pub=400, n_proj=50, n_pat=5)
    budget = evidence_chars(items) // 3
    a, _ = select_evidence(items, ["person-A"], budget_chars=budget)
    b, _ = select_evidence(items, ["person-B"], budget_chars=budget)
    assert a != b, "different people get different (independent) samples"
    assert evidence_seed(["x", "y"]) == evidence_seed(["y", "x"])


def test_sample_is_stratified_by_type_and_keeps_every_type():
    items = _items(n_pub=400, n_proj=50, n_pat=2)
    budget = evidence_chars(items) // 5
    shown, meta = select_evidence(items, ["u"], budget_chars=budget)
    by = meta["evidence_by_type"]
    assert by["patent"] >= 1 and by["project"] >= 1
    share_pub = by["publication"] / sum(by.values())
    assert abs(share_pub - 400 / 452) < 0.05


def test_sample_keeps_display_order():
    items = _items(n_pub=200, n_proj=20, n_pat=2)
    shown, _ = select_evidence(items, ["u"], budget_chars=evidence_chars(items) // 2)
    pos = {it: i for i, it in enumerate(items)}
    assert [pos[it] for it in shown] == sorted(pos[it] for it in shown)


# ---------------------------------------------------------------------------
# topic independence end to end: the state never contains the topic
# ---------------------------------------------------------------------------

class _FakeClient:
    def __init__(self):
        self.states = []
        self.questions = []

    def decide(self, state, questions):
        self.states.append(state)
        self.questions.append(questions)
        return {"answers": {"is_expert": {"noul": 0.7},
                            "evidence_strength": {"score": 2.0, "confidence": 0.8}}}


def test_state_is_identical_across_topics():
    items = _items()
    c = _FakeClient()
    for topic in ("datalog", "machine learning", "concretes"):
        jj._judge_titles(c, "Ada Lovelace", items, topic, EVIDENCE_V2, ["u1"])
    assert len(set(c.states)) == 1
    assert all("datalog" not in s for s in c.states)


def test_state_identical_across_topics_even_when_sampled(monkeypatch):
    items = _items(n_pub=400, n_proj=40, n_pat=3)
    monkeypatch.setattr(jj, "MAX_EVIDENCE_CHARS", evidence_chars(items) // 3)
    c = _FakeClient()
    for topic in ("datalog", "erosion"):
        jj._judge_titles(c, "Ada Lovelace", items, topic, EVIDENCE_V2, ["u1"])
    assert c.states[0] == c.states[1]
    assert "random sample" in c.states[0]


def test_input_too_long_shrinks_deterministically():
    items = _items(n_pub=100)

    class Picky(_FakeClient):
        def decide(self, state, questions):
            if len(state) > 1500:
                raise jj.JevInputTooLong("400 max_tokens_exceeded")
            return super().decide(state, questions)

    a, b = Picky(), Picky()
    va = jj._judge_titles(a, "X", items, "t1", EVIDENCE_V2, ["u"])
    jj._judge_titles(b, "X", items, "t2", EVIDENCE_V2, ["u"])
    assert va["evidence_sampled"] is True
    assert a.states == b.states


# ---------------------------------------------------------------------------
# labelling and wording
# ---------------------------------------------------------------------------

def test_state_labels_each_type_with_counts():
    items = _items(n_pub=3, n_proj=2, n_pat=1)
    shown, meta = select_evidence(items, ["u"])
    st = format_state_v2("Ada Lovelace", shown, meta)
    lines = st.split("\n")
    assert lines[0] == "Researcher: Ada Lovelace"
    assert "Publication titles (3):" in lines
    assert "Project titles (2):" in lines
    assert "Patent titles (1):" in lines
    assert lines.index("Publication titles (3):") < lines.index("Project titles (2):") \
        < lines.index("Patent titles (1):")


def test_state_omits_empty_types():
    shown, meta = select_evidence(_items(n_pub=2, n_proj=0, n_pat=0), ["u"])
    st = format_state_v2("A", shown, meta)
    assert "Project titles" not in st and "Patent titles" not in st


def test_v2_question_describes_the_evidence_truthfully():
    q = build_questions("datalog", EVIDENCE_V2)["is_expert"]["instructions"]
    assert q == ("Based only on these publication, project and patent titles, "
                 "is this researcher an expert on datalog?")


def test_v1_payload_is_byte_identical_to_the_20261008_runs():
    """A cached 2026-10-08 payload (from jev_cache.json) must be rebuilt
    exactly, or the v1 artefacts would no longer replay from the cache."""
    cached_prompt = (
        '{"model": "typesafe/jev-1.13", "questions": {"evidence_strength": '
        '{"criteria": ["None", "Weak", "Moderate", "Strong"], "instructions": '
        '"How strong is the evidence of expertise on datalog?", "type": "score"}, '
        '"is_expert": {"criteria": {"false": "The titles show no meaningful work on '
        'datalog", "true": "The titles show direct, substantial work on datalog"}, '
        '"instructions": "Based only on these publication titles, is this researcher '
        'an expert on datalog?", "type": "noul"}}, "state": "Researcher: Lindt Quell '
        'Lindt Dahlo\\nPublication titles:\\n- Convergence of Datalog over (Pre-) '
        'Semirings\\n- Convergence of datalog over (Pre-) Semirings\\n- Datalog in '
        'Wonderland\\n- Optimizing Recursive Queries with Progam Synthesis"}')
    titles = ["Convergence of Datalog over (Pre-) Semirings",
              "Convergence of datalog over (Pre-) Semirings",
              "Datalog in Wonderland",
              "Optimizing Recursive Queries with Progam Synthesis"]
    c = _FakeClient()
    jj._judge_titles(c, "Lindt Quell Lindt Dahlo", titles, "datalog", EVIDENCE_V1)
    payload = {"model": jj.JEV_MODEL, "state": c.states[0], "questions": c.questions[0]}
    assert json.dumps(payload, sort_keys=True, ensure_ascii=False) == cached_prompt


def test_v2_verdict_records_evidence_metadata():
    c = _FakeClient()
    v = jj._judge_titles(c, "A", _items(), "t", EVIDENCE_V2, ["u"])
    assert v["evidence_version"] == EVIDENCE_V2
    assert v["evidence_total"] == v["evidence_count"] == 50
    assert v["evidence_sampled"] is False
    assert v["relevant"] is True and v["relevant_strict"] is False


# ---------------------------------------------------------------------------
# Holm adjustment used for the paired-difference family
# ---------------------------------------------------------------------------

def test_holm_matches_textbook_example():
    import ch5_stats as cs
    adj, rej = cs.holm([0.01, 0.04, 0.03, 0.005])
    assert [round(a, 3) for a in adj] == [0.03, 0.06, 0.06, 0.02]
    assert rej == [True, False, False, True]


def test_bootstrap_p_two_sided():
    import numpy as np
    import ch5_stats as cs
    assert cs.bootstrap_p(np.array([1.0] * 999)) == 2 / 1000
    assert cs.bootstrap_p(np.array([-1.0, 1.0])) == 1.0

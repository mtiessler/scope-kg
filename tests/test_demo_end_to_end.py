"""End-to-end run on the synthetic university: raw files -> funnel -> query pipeline.

No database, network or API key is needed.
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "demo")]

import run as demo  # noqa: E402


@pytest.fixture(scope="module")
def merged(tmp_path_factory):
    return demo.build(tmp_path_factory.mktemp("demo"))


@pytest.fixture(scope="module")
def qp(merged):
    return demo.pipeline(merged)


def test_funnel_merges_without_false_positives(merged):
    result = demo.score(merged, merged.parents[1] / "truth_persons.csv")
    assert result["records"] > result["persons_after_merge"] >= result["persons_true"]
    assert result["pair_precision"] == 1.0
    assert result["pair_recall"] > 0.7


def test_generator_is_deterministic(tmp_path):
    from generate_university import generate
    a, b = tmp_path / "a", tmp_path / "b"
    generate(a), generate(b)
    files = sorted(p.relative_to(a) for p in a.rglob("*.csv"))
    assert files and all((a / f).read_bytes() == (b / f).read_bytes() for f in files)


def test_expert_finding_returns_evidence(qp):
    r = qp.run(template="expert_finding", question="experts", topic="machine learning")
    assert r.answer_count == 10 and r.retrieval.strategy == "exact_kg_match"
    assert r.supporting_paths and r.provenance
    assert all(a["derivation"]["supporting_facts"] for a in r.answers)
    counts = [a.people[0].document_count for a in r.ranking.answers]
    assert counts == sorted(counts, reverse=True) and counts[-1] >= 2


def test_latent_collaboration_excludes_coauthors(qp):
    r = qp.run(template="latent_collab", question="pairs", topic="deep learning", unit="Faculty of Informatics")
    assert r.answer_count > 0 and r.retrieval.unit_filter_applied is True
    graph = qp._neo4j
    by_name = {}
    for pid, name in graph.person_display_names(graph.ids("Person")).items():
        by_name.setdefault(name, set()).add(pid)
    for a in r.answers:
        first, second = (set().union(*(graph.out["AUTHORED"][p] for p in by_name[n])) if len(by_name[n]) == 1 else set() for n in a["args"][:2])
        assert not first & second, f"{a['args'][:2]} share a publication"


def test_technology_transfer_respects_time(qp):
    r = qp.run(template="tech_transfer", question="patents")
    assert r.answer_count > 0
    assert all(a.publication.year < a.patent.year for a in r.ranking.answers)


def test_unknown_topic_uses_the_marked_fallback(qp):
    r = qp.run(template="expert_finding", question="experts", topic="reproducible workflows")
    assert r.retrieval.strategy == "fallback_retrieval"
    assert r.retrieval.evidence_strength == "weak"


def test_http_api(qp, monkeypatch):
    from fastapi.testclient import TestClient

    import api.main as main
    monkeypatch.setattr(main, "QueryPipeline", lambda settings: qp)
    with TestClient(main.app) as client:
        assert client.get("/health").json()["status"] == "ok"
        assert len(client.get("/units").json()["units"]) == 40
        r = client.post("/query", json={"template": "expert_finding", "question": "x", "topic": "datalog"})
        assert r.status_code == 200 and r.json()["answer_count"] > 0
        assert client.post("/query", json={"template": "nope", "question": "x"}).status_code == 400

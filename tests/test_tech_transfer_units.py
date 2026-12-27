"""
GET /units?template=tech_transfer must agree with POST /query tech_transfer.

Runs against the live Neo4j (skipped when it is not reachable). For every
organisational unit, a positive tech_transfer_count must mean that POST /query
returns at least one unit-filtered answer, and a unit left out of the list must
get none. The answer count must equal min(count, cap).
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api import main
from api.config import get_settings


def _neo4j_reachable() -> bool:
    try:
        from neo4j import GraphDatabase

        s = get_settings()
        driver = GraphDatabase.driver(s.neo4j_uri, auth=(s.neo4j_user, s.neo4j_password))
        try:
            driver.verify_connectivity()
            return True
        finally:
            driver.close()
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _neo4j_reachable(), reason="live Neo4j not reachable")


@pytest.fixture(scope="module")
def client():
    with TestClient(main.app) as c:  # runs the lifespan: real pipeline
        yield c


def test_unit_list_without_template_is_unchanged(client):
    units = client.get("/units").json()["units"]
    assert len(units) > 100
    assert all("tech_transfer_count" not in u for u in units)


def test_unknown_template_filter_is_rejected(client):
    assert client.get("/units", params={"template": "expert_finding"}).status_code == 400


def test_tech_transfer_counts_match_query_for_every_unit(client):
    body = client.get("/units", params={"template": "tech_transfer"}).json()
    cap = body["max_answers"]
    counts = {u["label"]: u["tech_transfer_count"] for u in body["units"]}
    assert counts, "expected at least one unit with tech-transfer answers"
    assert all(c > 0 for c in counts.values())
    assert [u["tech_transfer_count"] for u in body["units"]] == sorted(counts.values(), reverse=True)

    overall = client.post("/query", json={"template": "tech_transfer", "question": "q"}).json()
    assert overall["answer_count"] == min(body["tech_transfer_total"], cap)

    labels = sorted({u["label"] for u in client.get("/units").json()["units"]})
    mismatches = []
    for label in labels:
        resp = client.post(
            "/query", json={"template": "tech_transfer", "question": "q", "unit": label}
        ).json()
        filtered = resp["retrieval"]["unit_filter_applied"] is True
        answers = resp["answer_count"] if filtered else 0
        expected = min(counts.get(label, 0), cap)
        if answers != expected:
            mismatches.append((label, counts.get(label, 0), resp["answer_count"], filtered))
    assert not mismatches, mismatches[:20]

"""
Unit membership (Neo4jClient.find_people_by_unit) must be complete,
deterministic and must not match on empty or generic affiliation names.

Regression tests for two bugs: the people query had LIMIT 2000 without ORDER BY,
so nine broad units (TU Wien, TU Wien Academy, ...) got a truncated,
plan-dependent membership; and the reverse CONTAINS direction let an empty or
very short affiliation name ("", "it", "tu wien") match almost every unit.

The first tests need no services. The rest run against the live Neo4j
(skipped when it is not reachable) but only read from it.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api.config import get_settings
from api.neo4j_client import (
    _AFFILIATION_MATCHES_UNIT,
    _MIN_REVERSE_AFFILIATION_MATCH_LEN,
    Neo4jClient,
)


class _NoDriver:
    def session(self, **_kwargs):
        raise AssertionError("an empty unit name must not query Neo4j")


@pytest.mark.parametrize("unit", ["", "   ", "\t\n"])
def test_empty_unit_name_resolves_to_nobody(unit):
    client = Neo4jClient.__new__(Neo4jClient)
    client._driver = _NoDriver()
    client._database = "neo4j"
    assert client.find_people_by_unit(unit) == set()


def _live_client():
    try:
        client = Neo4jClient(get_settings())
        if client.is_connected():
            return client
        client.close()
    except Exception:
        pass
    return None


_CLIENT = _live_client()
live = pytest.mark.skipif(_CLIENT is None, reason="live Neo4j not reachable")


def _matching(affiliations, names):
    """Evaluate the production match predicate on literal affiliation names."""
    with _CLIENT._driver.session(database=_CLIENT._database) as session:
        rows = session.run(
            "UNWIND $affs AS raw WITH raw, toLower(trim(raw)) AS aff WHERE "
            + _AFFILIATION_MATCHES_UNIT
            + " RETURN raw",
            affs=affiliations,
            names=names,
            min_reverse_len=_MIN_REVERSE_AFFILIATION_MATCH_LEN,
        )
        return {r["raw"] for r in rows}


@live
def test_empty_and_whitespace_affiliation_names_do_not_match():
    names = ["institute of materials science and technology", "tu wien academy"]
    assert _matching(["", " ", "   \t"], names) == set()


@live
def test_short_affiliation_names_do_not_match_in_reverse():
    unit = "institute of materials science and technology"
    generic = ["it", "ur", "tu wien", "research", "technology", "institute"]
    specific = "Institute of Materials Science"  # truncated, 30 chars
    longer = "Institute of Materials Science and Technology, TU Wien"
    assert _matching(generic + [specific, longer], [unit, "tu wien academy"]) == {
        specific,
        longer,
    }


@live
def test_largest_unit_returns_full_stable_membership():
    first = _CLIENT.find_people_by_unit("TU Wien")
    second = _CLIENT.find_people_by_unit("TU Wien")
    assert first == second
    assert len(first) > 2000  # the old LIMIT 2000 truncated it


@live
def test_units_named_like_tu_wien_do_not_inherit_tu_wien_affiliations():
    tu_wien = _CLIENT.find_people_by_unit("TU Wien")
    academy = _CLIENT.find_people_by_unit("TU Wien Academy")
    assert len(academy) < len(tu_wien) // 2


@pytest.fixture(scope="module")
def api_client():
    if _CLIENT is None:
        pytest.skip("live Neo4j not reachable")
    from api import main

    with TestClient(main.app) as c:
        yield c


@pytest.mark.parametrize(
    "payload",
    [
        {"template": "expert_finding", "question": "machine learning", "topic": "machine learning", "unit": "TU Wien"},
        {"template": "expert_finding", "question": "machine learning", "topic": "machine learning", "unit": "Faculty of Informatics"},
        {"template": "tech_transfer", "question": "q", "unit": "TU Wien"},
        {"template": "tech_transfer", "question": "q", "unit": "Faculty of Technical Chemistry"},
    ],
)
def test_unit_filtered_query_is_deterministic(api_client, payload):
    first = api_client.post("/query", json=payload).json()
    second = api_client.post("/query", json=payload).json()
    assert first["answers"] == second["answers"]
    assert first["retrieval"] == second["retrieval"]


def teardown_module(_module):
    if _CLIENT is not None:
        _CLIENT.close()

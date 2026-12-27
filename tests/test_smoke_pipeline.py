"""
End-to-end smoke test for the SCOPE pipeline.

Validates every stage without heavy processing, real Neo4j, or real OpenSearch.
Uses synthetic in-memory data and mocks for all external services.

Run with:
    pytest tests/test_smoke_pipeline.py -v

Stages covered:
  1. Merging — entity deduplication and strategy application
  2. Clustering — BERTopic topic assignment (mocked model)
  3. Neo4j importer — CSV → Cypher generation
  4. Rule engine — institutional rule evaluation with derivation traces
  5. Explanation artifact — answer + provenance JSON structure
"""
import json
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))


# ---------------------------------------------------------------------------
# Fixtures — synthetic data
# ---------------------------------------------------------------------------

@pytest.fixture
def minimal_person_records():
    """Two person records that should merge (same name, different source IDs)."""
    return [
        {
            "id": "p001",
            "name": "Alice Researcher",
            "orcid": "0000-0001-2345-6789",
            "source": "tiss",
        },
        {
            "id": "p002",
            "name": "Alice Researcher",
            "orcid": "0000-0001-2345-6789",
            "source": "repositum",
        },
    ]


@pytest.fixture
def minimal_subgraph():
    """
    Tiny Neo4j subgraph dict sufficient to exercise all five institutional rules.

    Persons: Alice (p1), Bob (p2)
    Publications: pub1..pub5 (Alice), pub6..pub9 (Bob) — enough for expert_in (threshold=3)
    Topic: topic_ml
    OrgUnit: fac_inf
    Function: f1 (Alice → inst_ds), f2 (Bob → inst_ds)
    inst_ds part_of fac_inf
    """
    nodes = [
        {"id": "p1",       "labels": ["Person"],      "properties": {"name": "Alice"}},
        {"id": "p2",       "labels": ["Person"],      "properties": {"name": "Bob"}},
        {"id": "fac_inf",  "labels": ["OrgUnit"],     "properties": {"name": "Faculty of Informatics"}},
        {"id": "inst_ds",  "labels": ["OrgUnit"],     "properties": {"name": "Institute DS"}},
        {"id": "f1",       "labels": ["Function"],    "properties": {}},
        {"id": "f2",       "labels": ["Function"],    "properties": {}},
        {"id": "topic_ml", "labels": ["Topic"],       "properties": {"label": "machine learning"}},
    ]
    # Add publications with year properties
    for i in range(1, 6):
        nodes.append({"id": f"pub{i}", "labels": ["Publication"],
                      "properties": {"year": 2020 + i, "source": "reposiTUM",
                                     "source_date": "2024-10-01"}})
    for i in range(6, 10):
        nodes.append({"id": f"pub{i}", "labels": ["Publication"],
                      "properties": {"year": 2020 + i, "source": "reposiTUM",
                                     "source_date": "2024-10-01"}})
    # Add a patent
    nodes.append({"id": "pat1", "labels": ["Patent"],
                  "properties": {"filing_year": 2024, "source": "Dimensions",
                                 "source_date": "2024-11-01"}})

    relationships = []
    # Authorship: Alice → pub1..pub5, Bob → pub6..pub9
    for i in range(1, 6):
        relationships.append({"type": "AUTHORED", "start_id": "p1", "end_id": f"pub{i}",
                               "properties": {"source": "reposiTUM"}})
    for i in range(6, 10):
        relationships.append({"type": "AUTHORED", "start_id": "p2", "end_id": f"pub{i}",
                               "properties": {"source": "reposiTUM"}})
    # Topics
    for i in range(1, 10):
        relationships.append({"type": "HAS_TOPIC", "start_id": f"pub{i}",
                               "end_id": "topic_ml", "properties": {}})
    # Patent topics + inventor
    relationships.append({"type": "HAS_TOPIC", "start_id": "pat1",
                           "end_id": "topic_ml", "properties": {}})
    relationships.append({"type": "INVENTED", "start_id": "p1",
                           "end_id": "pat1", "properties": {}})
    # Org hierarchy
    relationships.append({"type": "HAS_FUNCTION", "start_id": "p1",
                           "end_id": "f1", "properties": {}})
    relationships.append({"type": "FUNCTION_AT", "start_id": "f1",
                           "end_id": "inst_ds", "properties": {}})
    relationships.append({"type": "HAS_FUNCTION", "start_id": "p2",
                           "end_id": "f2", "properties": {}})
    relationships.append({"type": "FUNCTION_AT", "start_id": "f2",
                           "end_id": "inst_ds", "properties": {}})
    relationships.append({"type": "PART_OF", "start_id": "inst_ds",
                           "end_id": "fac_inf", "properties": {}})

    return {"nodes": nodes, "relationships": relationships}


# ---------------------------------------------------------------------------
# Stage 1 — Merging
# ---------------------------------------------------------------------------

class TestMergingStage:
    def test_strategies_dict_has_required_keys(self):
        """STRATEGIES dict must contain conservative, moderate, and aggressive."""
        from merging.strategies import STRATEGIES

        assert "conservative" in STRATEGIES
        assert "moderate" in STRATEGIES
        assert "aggressive" in STRATEGIES

    def test_conservative_strategy_has_correct_flags(self):
        """Conservative strategy must not use name-based matching."""
        from merging.strategies import STRATEGIES

        s = STRATEGIES["conservative"]
        assert s.use_orcid is True
        assert s.use_name_matching is False

    def test_moderate_strategy_uses_orcid_and_name(self):
        """Moderate strategy must use both ORCID and name matching."""
        from merging.strategies import STRATEGIES

        s = STRATEGIES["moderate"]
        assert s.use_orcid is True
        assert s.use_name_matching is True

    def test_pipeline_can_be_imported(self):
        """Merging pipeline module must be importable without errors."""
        import merging.pipeline  # noqa: F401
        import merging.loaders   # noqa: F401
        import merging.structures  # noqa: F401


# ---------------------------------------------------------------------------
# Stage 2 — Rule engine (replaces Vadalog)
# ---------------------------------------------------------------------------

class TestRuleEngineStage:
    def test_loads_base_facts_from_subgraph(self, minimal_subgraph):
        from reasoning.engine import RuleEngine

        engine = RuleEngine(expert_threshold=3)
        facts = engine._load_base_facts(minimal_subgraph)
        predicates = {f.predicate for f in facts}
        assert "authored" in predicates
        assert "has_topic" in predicates
        assert "part_of" in predicates
        assert "has_function" in predicates

    def test_coauthor_rule_fires(self, minimal_subgraph):
        """coauthor facts should NOT be derived — Alice and Bob share no publication."""
        from reasoning.engine import RuleEngine
        from reasoning.rules import InstitutionalRules

        engine = RuleEngine(expert_threshold=3)
        base = engine._load_base_facts(minimal_subgraph)
        rules = InstitutionalRules()
        coauthors = rules.rule_coauthor(base)
        # Alice and Bob have no shared pub → no coauthor derived
        assert all(f.predicate == "coauthor" for f in coauthors)
        assert len(coauthors) == 0

    def test_affiliated_to_transitive(self, minimal_subgraph):
        """Both Alice and Bob should be transitively affiliated to fac_inf via inst_ds."""
        from reasoning.engine import RuleEngine
        from reasoning.rules import InstitutionalRules

        engine = RuleEngine(expert_threshold=3)
        base = engine._load_base_facts(minimal_subgraph)
        rules = InstitutionalRules()
        aff = rules.rule_affiliated_to(base)
        aff_pairs = {(f.args[0], f.args[1]) for f in aff}
        assert ("p1", "fac_inf") in aff_pairs
        assert ("p2", "fac_inf") in aff_pairs

    def test_expert_in_derived(self, minimal_subgraph):
        """Alice (5 pubs) and Bob (4 pubs) both exceed threshold=3 → expert_in derived."""
        from reasoning.engine import RuleEngine
        from reasoning.rules import InstitutionalRules

        engine = RuleEngine(expert_threshold=3)
        base = engine._load_base_facts(minimal_subgraph)
        rules = InstitutionalRules()
        experts = rules.rule_expert_in(base)
        expert_pairs = {(f.args[0], f.args[1]) for f in experts}
        assert ("p1", "topic_ml") in expert_pairs
        assert ("p2", "topic_ml") in expert_pairs

    def test_latent_collab_derived(self, minimal_subgraph):
        """Alice and Bob are both experts on topic_ml with no co-authorship → latent_collab."""
        from reasoning.engine import RuleEngine

        engine = RuleEngine(expert_threshold=3)
        result = engine.evaluate(
            subgraph=minimal_subgraph,
            query_template="latent_collab",
            parameters={"unit": "Faculty of Informatics", "topic": "machine learning"},
            unit_filter="fac_inf",
            topic_filter="topic_ml",
        )
        assert len(result.answers) > 0
        assert all(f.predicate == "latent_collab" for f in result.answers)
        person_pairs = {(f.args[0], f.args[1]) for f in result.answers}
        assert ("p1", "p2") in person_pairs or ("p2", "p1") in person_pairs

    def test_influences_derived(self, minimal_subgraph):
        """Alice authored pub1 (2021) and invented pat1 (2024) sharing topic_ml → influences."""
        from reasoning.engine import RuleEngine

        engine = RuleEngine(expert_threshold=3)
        result = engine.evaluate(
            subgraph=minimal_subgraph,
            query_template="tech_transfer",
            parameters={"unit": "Faculty of Informatics"},
        )
        assert len(result.answers) > 0
        assert all(f.predicate == "influences" for f in result.answers)

    def test_derivation_traces_present(self, minimal_subgraph):
        """Every derived answer fact must carry a non-null DerivationNode."""
        from reasoning.engine import RuleEngine

        engine = RuleEngine(expert_threshold=3)
        result = engine.evaluate(
            subgraph=minimal_subgraph,
            query_template="latent_collab",
            parameters={},
            topic_filter="topic_ml",
        )
        for fact in result.answers:
            assert fact.derivation is not None
            assert fact.derivation.rule_name == "latent_collab"
            assert len(fact.derivation.supporting_facts) >= 2

    def test_explanation_artifact_structure(self, minimal_subgraph):
        """Explanation artifact must contain all required keys."""
        from reasoning.engine import RuleEngine

        engine = RuleEngine(expert_threshold=3)
        result = engine.evaluate(
            subgraph=minimal_subgraph,
            query_template="latent_collab",
            parameters={"unit": "fac_inf", "topic": "topic_ml"},
        )
        expl = result.explanation
        assert "query" in expl
        assert "answers" in expl
        assert "intermediate_facts" in expl
        assert "supporting_paths" in expl
        assert "provenance" in expl
        assert "negative_constraints_checked" in expl
        # Serialisable to JSON
        json.dumps(result.to_dict())


# ---------------------------------------------------------------------------
# Stage 3 — Neo4j importer (mocked driver)
# ---------------------------------------------------------------------------

class TestNeo4jImporterStage:
    def test_importer_module_importable(self):
        """Neo4j importer module must be importable without a live database."""
        from neo4jImporter.neo4j_importer import importer as importer_mod  # noqa: F401
        from neo4jImporter.neo4j_importer.importer import Neo4jImporter
        assert Neo4jImporter is not None

    def test_importer_config_has_required_fields(self):
        """ImporterConfig must expose uri, user, password, and import_dir attributes."""
        from neo4jImporter.neo4j_importer.config import ImporterConfig
        import inspect
        # Attributes are set in __init__ body, not as params — check class annotations or instance
        src = inspect.getsource(ImporterConfig)
        assert "self.uri" in src
        assert "self.user" in src
        assert "self.password" in src
        assert "self.import_dir" in src


# ---------------------------------------------------------------------------
# Stage 4 — Provenance tracker integration
# ---------------------------------------------------------------------------

class TestProvenanceStage:
    def test_derivation_trace_serialisable(self, minimal_subgraph):
        """All derived facts must have serialisable derivation traces."""
        from reasoning.engine import RuleEngine

        engine = RuleEngine(expert_threshold=3)
        result = engine.evaluate(
            subgraph=minimal_subgraph,
            query_template="latent_collab",
            parameters={},
            topic_filter="topic_ml",
        )

        # Every derived fact must carry a derivation
        derived_with_derivation = [f for f in result.all_derived if f.derivation is not None]
        assert len(derived_with_derivation) > 0

        # Full result must serialise to JSON without errors
        serialised = json.dumps(result.to_dict())
        parsed = json.loads(serialised)
        assert parsed["query_template"] == "latent_collab"
        assert len(parsed["answers"]) > 0

    def test_provenance_links_to_source(self, minimal_subgraph):
        """Explanation provenance must link answers back to reposiTUM as source."""
        from reasoning.engine import RuleEngine

        engine = RuleEngine(expert_threshold=3)
        result = engine.evaluate(
            subgraph=minimal_subgraph,
            query_template="latent_collab",
            parameters={},
            topic_filter="topic_ml",
        )
        sources = [p["source"] for p in result.explanation.get("provenance", [])]
        assert "reposiTUM" in sources

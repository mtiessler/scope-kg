from __future__ import annotations
from collections import defaultdict
import difflib
import logging
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from .config import Settings
from .models import (
    AnswerRanking,
    EntityHit,
    EvidenceDocument,
    KeywordSuggestion,
    MatchedKeyword,
    PersonEvidence,
    QueryResponse,
    RankingInfo,
    RetrievalInfo,
    RetrievalNotice,
    SubgraphStats,
)
from .opensearch_client import OpenSearchClient
from .neo4j_client import Neo4jClient
from .person_names import person_display_name

import sys
from pathlib import Path

# Ensure project root is on path so `reasoning` imports cleanly
sys.path.insert(0, str(Path(__file__).parent.parent))
from reasoning.engine import RuleEngine
from reasoning.derivation import DerivationNode, Fact

logger = logging.getLogger(__name__)

_FALLBACK_TOPIC_TOP_K = 75
_FALLBACK_MAX_ANSWERS = 10
_TECH_TRANSFER_MAX_ANSWERS = 10
_UNIT_COUNT_WORKERS = 8
_DEFAULT_TOPIC_THRESHOLD = 2
_MATCHED_KEYWORDS_REPORTED = 30
_SUGGESTION_MIN_DOCS = 2
_SUGGESTION_LIMIT = 6
_MATCH_ORDER = {"exact": 0, "narrower": 1, "partial": 2}

_FALLBACK_REASON_TEXT = {
    "no_topic": "No topic was given, so there was nothing to match against graph keywords.",
    "no_keyword_match": "No knowledge-graph keyword matches the topic.",
    "no_people_for_keywords": "Graph keywords match the topic, but no person in scope is linked to documents carrying them.",
    "no_uncoauthored_pairs": "Graph keywords match the topic, but every pair of matching experts has already co-authored.",
    "reference_rule_engine": "Neither keyword grounding nor the fallback retrieval produced answers; the reference rule engine was used.",
}

# "name, alphabetically" in these criteria means the stored person label
# (PersonEvidence.name), not the display name: see api/person_names.py.
KG_EXPERT_CRITERIA = [
    "Number of matching documents (publications and projects) the person authored or took part in",
    "Tie-break: total keyword matches across those documents",
    "Tie-break: name, alphabetically",
]
FALLBACK_EXPERT_CRITERIA = [
    "Number of retrieved documents linked to the person",
    "Tie-break: name, alphabetically",
]
PAIR_CRITERIA = [
    "Combined matching documents of both people",
    "Tie-break: matching documents of the less-evidenced person",
    "Tie-break: names, alphabetically",
]
TECH_TRANSFER_CRITERIA = [
    "Most recent patent year first",
    "Then most recent publication year",
    "At most 2 publications per inventor and patent",
]


def keyword_doc_sort_key(
    doc_keywords: Dict[str, Set[str]], doc_labels: Dict[str, str]
) -> Callable[[str], Tuple[int, str, str]]:
    """Order for evidence documents in the keyword path: most matched keywords
    first, then title, then document id. The id makes the order total, so it no
    longer depends on set iteration order (and PYTHONHASHSEED) when titles tie."""

    def key(doc_id: str) -> Tuple[int, str, str]:
        return (-len(doc_keywords.get(doc_id, set())), doc_labels.get(doc_id, doc_id), doc_id)

    return key


def retrieval_doc_sort_key(seed_rank: Dict[str, int]) -> Callable[[str], Tuple[int, str]]:
    """Order for evidence documents in the retrieval path: OpenSearch rank, then id."""

    def key(doc_id: str) -> Tuple[int, str]:
        return (seed_rank.get(doc_id, 10**9), doc_id)

    return key


def _to_year(value: Any) -> Optional[int]:
    """Parses '2021', 2021 or '2021.0'; returns None for empty or malformed values."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        year = int(float(text))
    except ValueError:
        return None
    return year if 1000 <= year <= 2999 else None


def _clean(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


class QueryPipeline:
    """
    Neuro-symbolic query pipeline.

    Stages:
      1. Entity retrieval — OpenSearch keyword/vector search → seed entity IDs
      2. Subgraph extraction — Neo4j 2-hop BFS → subgraph dict
      3. Rule evaluation — RuleEngine.evaluate() → EvaluationResult
      4. Response assembly — EvaluationResult → QueryResponse
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._os = OpenSearchClient(settings)
        self._neo4j = Neo4jClient(settings)
        self._engine = RuleEngine(expert_threshold=settings.expert_threshold)
        self._embed_model = None  # lazy-loaded

    # ------------------------------------------------------------------
    # Public
    # ------------------------------------------------------------------

    def run(
        self,
        template: str,
        question: str,
        topic: Optional[str] = None,
        unit: Optional[str] = None,
        expert_threshold: Optional[int] = None,
    ) -> QueryResponse:
        if template == "tech_transfer":
            fallback = self._fallback_tech_transfer_query(
                template=template,
                question=question,
                unit=unit,
            )
            if fallback is not None:
                return fallback

        if template == "collaboration_network":
            result = self._collaboration_network_query(
                template=template,
                question=question,
                topic=topic,
                unit=unit,
                expert_threshold=expert_threshold or self._settings.expert_threshold,
            )
            if result is not None:
                return result

        diag: Dict[str, Any] = {}
        if template in {"latent_collab", "expert_finding"}:
            fallback = self._fallback_topic_query(
                template=template,
                question=question,
                topic=topic,
                unit=unit,
                expert_threshold=expert_threshold,
                diag=diag,
            )
            if fallback is not None:
                return fallback

        if expert_threshold is not None:
            engine = RuleEngine(expert_threshold=expert_threshold)
        else:
            engine = self._engine

        # Stage 1 — entity retrieval
        seed_entities = self._retrieve_entities(question, topic, unit)
        seed_ids = [e.id for e in seed_entities]

        # Augment: if topic/unit names given, also look up by name in Neo4j
        if topic:
            topic_ids = self._neo4j.find_nodes_by_name(topic, label="Keyword")
            if not topic_ids:
                topic_ids = self._neo4j.find_nodes_by_name(topic, label="Topic")
            seed_ids = list(dict.fromkeys(seed_ids + topic_ids))  # dedup, preserve order
        if unit:
            unit_ids = self._neo4j.find_nodes_by_name(unit, label="Faculty")
            unit_ids += self._neo4j.find_nodes_by_name(unit, label="Affiliation")
            seed_ids = list(dict.fromkeys(seed_ids + unit_ids))

        # Stage 2 — subgraph extraction
        if not seed_ids:
            empty = self._empty_response(template, question, seed_entities, "No seed entities found")
            empty.retrieval = self._reference_retrieval(diag, topic, unit, answered=False)
            return empty

        subgraph = self._neo4j.extract_subgraph(seed_ids)
        if not subgraph["nodes"]:
            empty = self._empty_response(template, question, seed_entities, "Subgraph is empty")
            empty.retrieval = self._reference_retrieval(diag, topic, unit, answered=False)
            return empty

        # Stage 3 — rule evaluation
        unit_filter = self._resolve_filter(subgraph, unit, ("Faculty", "Affiliation"))
        topic_filter = self._resolve_filter(subgraph, topic, ("Keyword", "Topic"))

        result = engine.evaluate(
            subgraph=subgraph,
            query_template=template,
            parameters={"unit": unit, "topic": topic},
            unit_filter=unit_filter,
            topic_filter=topic_filter,
        )

        # Stage 4 — assemble response
        response = QueryResponse(
            template=template,
            question=question,
            seed_entities=seed_entities,
            subgraph=SubgraphStats(
                node_count=len(subgraph["nodes"]),
                relationship_count=len(subgraph["relationships"]),
                seed_entity_count=len(seed_ids),
            ),
            answers=[f.to_dict() for f in result.answers],
            intermediate_facts=[
                f.to_dict() for f in result.all_derived if f not in result.answers
            ],
            supporting_paths=[str(p) for p in result.supporting_paths],
            provenance=result.explanation.get("provenance", []),
            negative_constraints_checked=result.explanation.get(
                "negative_constraints_checked", []
            ),
            answer_count=len(result.answers),
        )
        response.retrieval = self._reference_retrieval(
            diag, topic, unit, answered=bool(result.answers)
        )
        return response

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _retrieve_entities(
        self,
        question: str,
        topic: Optional[str],
        unit: Optional[str],
        top_k: Optional[int] = None,
        entity_types: Optional[List[str]] = None,
    ) -> List[EntityHit]:
        """Retrieve seed entities from OpenSearch using keyword search."""
        # Build a focused query that includes topic/unit hints
        search_text = question
        if topic:
            search_text += f" {topic}"
        if unit:
            search_text += f" {unit}"

        query_vector: Optional[List[float]] = None
        try:
            query_vector = self._encode(search_text)
        except Exception as exc:
            logger.debug("Could not encode query vector: %s", exc)

        return self._os.search_entities(
            query_text=search_text,
            top_k=top_k or self._settings.entity_search_top_k,
            entity_types=entity_types,
            query_vector=query_vector,
        )

    def _encode(self, text: str) -> List[float]:
        if self._embed_model is None:
            from sentence_transformers import SentenceTransformer
            self._embed_model = SentenceTransformer(self._settings.embed_model)
        return self._embed_model.encode(text, convert_to_numpy=True).tolist()

    @staticmethod
    def _resolve_filter(
        subgraph: Dict[str, Any],
        name: Optional[str],
        labels: Sequence[str],
    ) -> Optional[str]:
        """Find the node ID in the subgraph that matches name + label."""
        if name is None:
            return None
        name_lower = name.lower()
        for node in subgraph["nodes"]:
            if any(label in node.get("labels", []) for label in labels):
                node_name = (
                    node["properties"].get("name")
                    or node["properties"].get("label")
                    or node["properties"].get("keyword")
                    or node["properties"].get("source_id")
                    or node["properties"].get("title")
                    or ""
                ).lower()
                if name_lower in node_name or node_name in name_lower:
                    return node["id"]
        return None

    def _fallback_topic_query(
        self,
        template: str,
        question: str,
        topic: Optional[str],
        unit: Optional[str],
        expert_threshold: Optional[int],
        diag: Optional[Dict[str, Any]] = None,
    ) -> Optional[QueryResponse]:
        diag = diag if diag is not None else {}
        keyword_grounded = self._keyword_grounded_topic_query(
            template=template,
            question=question,
            topic=topic,
            unit=unit,
            expert_threshold=expert_threshold,
            diag=diag,
        )
        if keyword_grounded is not None:
            return keyword_grounded

        fallback_entities = self._retrieve_entities(
            question=question,
            topic=topic,
            unit=unit,
            top_k=_FALLBACK_TOPIC_TOP_K,
            entity_types=["publication", "project"],
        )
        if not fallback_entities:
            return None

        seed_entities = fallback_entities[:25]
        seed_doc_ids = [e.id for e in fallback_entities]
        seed_rank = {entity.id: idx for idx, entity in enumerate(fallback_entities)}
        person_docs: Dict[str, Set[str]] = defaultdict(set)
        doc_people: Dict[str, Set[str]] = defaultdict(set)
        doc_sources: Dict[str, str] = {}
        # person_names: ranking key (stored label, sort and tie-break only);
        # display_names: what every human-readable string shows.
        person_names: Dict[str, str] = {}
        display_names: Dict[str, str] = {}
        doc_labels = {entity.id: entity.label for entity in fallback_entities}
        doc_types = {entity.id: entity.entity_type for entity in fallback_entities}
        doc_years: Dict[str, Optional[int]] = {}
        doc_dois: Dict[str, Optional[str]] = {}

        with self._neo4j._driver.session(database=self._neo4j._database) as session:
            rows = session.run(
                """
                MATCH (p:Person)-[r:AUTHORED|PARTICIPATED_IN]->(d)
                WHERE d.id IN $doc_ids
                RETURN
                    p.id AS pid,
                    coalesce(
                        p.name,
                        trim(coalesce(p.first_name, '') + ' ' + coalesce(p.last_name, '')),
                        p.id
                    ) AS person_label,
                    p.name AS person_name,
                    p.first_name AS person_first_name,
                    p.last_name AS person_last_name,
                    d.id AS doc_id,
                    coalesce(d.title, d.title_en, d.name, d.label, d.id) AS doc_label,
                    coalesce(d.source, r.source, 'neo4j') AS source,
                    coalesce(d.year, d.start_year) AS doc_year,
                    CASE WHEN d:Publication THEN d.doi END AS doc_doi
                """,
                doc_ids=seed_doc_ids,
            )
            for row in rows:
                pid = str(row["pid"])
                doc_id = str(row["doc_id"])
                person_names[pid] = str(row["person_label"] or pid)
                display_names[pid] = self._display_name_from_row(row, person_names[pid])
                person_docs[pid].add(doc_id)
                doc_people[doc_id].add(pid)
                if doc_id not in doc_labels and row["doc_label"]:
                    doc_labels[doc_id] = str(row["doc_label"])
                if row["source"]:
                    doc_sources[doc_id] = str(row["source"])
                doc_years[doc_id] = _to_year(row.get("doc_year"))
                doc_dois[doc_id] = _clean(row.get("doc_doi"))

        requested_threshold = expert_threshold if expert_threshold is not None else _DEFAULT_TOPIC_THRESHOLD
        threshold = requested_threshold
        candidates = [pid for pid, docs in person_docs.items() if len(docs) >= threshold]
        if not candidates and threshold > 1:
            threshold = 1
            candidates = [pid for pid, docs in person_docs.items() if len(docs) >= threshold]
        if not candidates:
            return None

        unit_people = self._neo4j.find_people_by_unit(unit) if unit else set()
        unit_filter_applied = False
        if unit_people:
            filtered = [pid for pid in candidates if pid in unit_people]
            if (template == "latent_collab" and len(filtered) >= 2) or (
                template == "expert_finding" and len(filtered) >= 1
            ):
                candidates = filtered
                unit_filter_applied = True

        # "Tie-break: name, alphabetically" sorts on the stored ranking key
        # (person_names), never on the display name, so the order is
        # independent of how names are shown.
        candidates = sorted(
            candidates,
            key=lambda pid: (-len(person_docs[pid]), person_names.get(pid, pid), pid),
        )

        expert_facts: Dict[str, Fact] = {}
        topic_label = topic or question
        for pid in candidates:
            supporting = self._topic_supporting_facts(
                pid=pid,
                docs=person_docs[pid],
                doc_labels=doc_labels,
                doc_sources=doc_sources,
                person_labels=display_names,
                seed_rank=seed_rank,
            )
            expert_facts[pid] = Fact(
                predicate="expert_in",
                args=(display_names.get(pid, pid), topic_label),
                is_base=False,
                derivation=DerivationNode(
                    rule_name="retrieval_expert",
                    rule_text=f"expert_in(P,Q) :- retrieved_relevant_doc(P,D,Q), count(D) >= {threshold}",
                    supporting_facts=supporting,
                ),
            )

        def person_evidence(pid: str) -> PersonEvidence:
            docs = person_docs[pid]
            shown = sorted(docs, key=retrieval_doc_sort_key(seed_rank))[:5]
            return self._person_evidence(
                name=person_names.get(pid, pid),
                display_name=display_names.get(pid, pid),
                docs=docs,
                shown=shown,
                doc_labels=doc_labels,
                doc_types=doc_types,
                doc_years=doc_years,
                doc_dois=doc_dois,
                doc_sources=doc_sources,
                seed_rank=seed_rank,
            )

        def retrieval_info(answered: bool) -> RetrievalInfo:
            return self._fallback_retrieval_info(
                template=template,
                topic=topic,
                unit=unit,
                diag=diag,
                requested_threshold=requested_threshold,
                applied_threshold=threshold,
                unit_filter_applied=unit_filter_applied if unit else None,
                answered=answered,
            )

        if template == "expert_finding":
            answers = [expert_facts[pid] for pid in candidates[:_FALLBACK_MAX_ANSWERS]]
            response = QueryResponse(
                template=template,
                question=question,
                seed_entities=seed_entities,
                subgraph=SubgraphStats(
                    node_count=len(seed_doc_ids) + len(person_docs),
                    relationship_count=sum(len(docs) for docs in person_docs.values()),
                    seed_entity_count=len(seed_doc_ids),
                ),
                answers=[fact.to_dict() for fact in answers],
                intermediate_facts=[],
                supporting_paths=self._supporting_paths_for_people(
                    people=[pid for pid in candidates[:_FALLBACK_MAX_ANSWERS]],
                    person_docs=person_docs,
                    doc_labels=doc_labels,
                    person_labels=display_names,
                    seed_rank=seed_rank,
                ),
                provenance=self._provenance_entries(doc_sources, person_docs, candidates[:_FALLBACK_MAX_ANSWERS]),
                negative_constraints_checked=[],
                answer_count=len(answers),
            )
            response.retrieval = retrieval_info(bool(answers))
            response.ranking = RankingInfo(
                criteria=FALLBACK_EXPERT_CRITERIA,
                answers=[
                    AnswerRanking(position=i + 1, people=[person_evidence(pid)])
                    for i, pid in enumerate(candidates[:_FALLBACK_MAX_ANSWERS])
                ],
            )
            return response

        coauthors = self._coauthor_pairs(doc_people)
        pair_answers: List[Tuple[str, str]] = []
        for i, p1 in enumerate(candidates):
            for p2 in candidates[i + 1:]:
                if tuple(sorted((p1, p2))) in coauthors:
                    continue
                pair_answers.append((p1, p2))
        if not pair_answers:
            return None

        # "Tie-break: names, alphabetically" uses the stored ranking key
        # (person_names), never the display name.
        ranked_pairs = sorted(
            pair_answers,
            key=lambda pair: (
                -(len(person_docs[pair[0]]) + len(person_docs[pair[1]])),
                -min(len(person_docs[pair[0]]), len(person_docs[pair[1]])),
                person_names.get(pair[0], pair[0]),
                person_names.get(pair[1], pair[1]),
                pair[0],
                pair[1],
            ),
        )[:_FALLBACK_MAX_ANSWERS]

        answers = [
            Fact(
                predicate="latent_collab",
                args=(display_names.get(p1, p1), display_names.get(p2, p2), topic_label),
                is_base=False,
                derivation=DerivationNode(
                    rule_name="retrieval_latent_collab",
                    rule_text="latent_collab(P1,P2,Q) :- retrieval_expert(P1,Q), retrieval_expert(P2,Q), NOT coauthor(P1,P2)",
                    supporting_facts=[expert_facts[p1], expert_facts[p2]],
                ),
            )
            for p1, p2 in ranked_pairs
        ]
        ranked_people = list(dict.fromkeys([pid for pair in ranked_pairs for pid in pair]))
        response = QueryResponse(
            template=template,
            question=question,
            seed_entities=seed_entities,
            subgraph=SubgraphStats(
                node_count=len(seed_doc_ids) + len(person_docs),
                relationship_count=sum(len(docs) for docs in person_docs.values()),
                seed_entity_count=len(seed_doc_ids),
            ),
            answers=[fact.to_dict() for fact in answers],
            intermediate_facts=[expert_facts[pid].to_dict() for pid in ranked_people],
            supporting_paths=self._supporting_paths_for_people(
                people=ranked_people,
                person_docs=person_docs,
                doc_labels=doc_labels,
                person_labels=display_names,
                seed_rank=seed_rank,
            ),
            provenance=self._provenance_entries(doc_sources, person_docs, ranked_people),
            negative_constraints_checked=[
                f"NOT coauthor({display_names.get(p1, p1)}, {display_names.get(p2, p2)})"
                for p1, p2 in ranked_pairs
            ],
            answer_count=len(answers),
        )
        response.retrieval = retrieval_info(bool(answers))
        response.retrieval.coauthorship_check = "retrieved_documents"
        response.retrieval.warnings.append(
            RetrievalNotice(
                code="coauthorship_checked_locally",
                message="Co-authorship was checked only within the retrieved documents, not across the whole graph. A pair may still have published together elsewhere.",
            )
        )
        response.ranking = RankingInfo(
            criteria=PAIR_CRITERIA,
            answers=[
                self._pair_ranking(i, person_evidence(p1), person_evidence(p2))
                for i, (p1, p2) in enumerate(ranked_pairs)
            ],
        )
        return response

    def _keyword_grounded_topic_query(
        self,
        template: str,
        question: str,
        topic: Optional[str],
        unit: Optional[str],
        expert_threshold: Optional[int],
        diag: Optional[Dict[str, Any]] = None,
    ) -> Optional[QueryResponse]:
        diag = diag if diag is not None else {}
        if topic is None or not topic.strip():
            diag["reason"] = "no_topic"
            return None

        unit_people = self._neo4j.find_people_by_unit(unit) if unit else set()
        person_docs: Dict[str, Set[str]] = defaultdict(set)
        doc_people: Dict[str, Set[str]] = defaultdict(set)
        doc_sources: Dict[str, str] = {}
        # person_names: ranking key (stored label, sort and tie-break only);
        # display_names: what every human-readable string shows.
        person_names: Dict[str, str] = {}
        display_names: Dict[str, str] = {}
        doc_labels: Dict[str, str] = {}
        doc_keywords: Dict[str, Set[str]] = defaultdict(set)
        doc_types: Dict[str, str] = {}
        doc_years: Dict[str, Optional[int]] = {}
        doc_dois: Dict[str, Optional[str]] = {}
        keyword_docs: Dict[str, Set[str]] = defaultdict(set)
        matched_keywords: Set[str] = set()

        with self._neo4j._driver.session(database=self._neo4j._database) as session:
            rows = session.run(
                """
                MATCH (k:Keyword)
                WHERE trim(coalesce(k.keyword, k.name, k.label, '')) <> ''
                  AND (
                      toLower(coalesce(k.keyword, k.name, k.label, '')) CONTAINS toLower($topic)
                      OR toLower($topic) CONTAINS toLower(coalesce(k.keyword, k.name, k.label, ''))
                  )
                WITH collect(DISTINCT k) AS matched_keywords
                UNWIND matched_keywords AS mk
                MATCH (d)-[kr:PUBLICATION_HAS_KEYWORD|PROJECT_HAS_KEYWORD]->(mk)
                OPTIONAL MATCH (p:Person)-[r:AUTHORED|PARTICIPATED_IN]->(d)
                RETURN
                    d.id AS doc_id,
                    labels(d)[0] AS doc_type,
                    coalesce(d.title, d.title_en, d.name, d.label, d.id) AS doc_label,
                    coalesce(d.source, kr.source, 'neo4j') AS source,
                    coalesce(mk.keyword, mk.name, mk.label) AS keyword_label,
                    p.id AS pid,
                    coalesce(
                        p.name,
                        trim(coalesce(p.first_name, '') + ' ' + coalesce(p.last_name, '')),
                        p.id
                    ) AS person_label,
                    p.name AS person_name,
                    p.first_name AS person_first_name,
                    p.last_name AS person_last_name,
                    coalesce(d.year, d.start_year) AS doc_year,
                    CASE WHEN d:Publication THEN d.doi END AS doc_doi
                """,
                topic=topic,
            )
            for row in rows:
                doc_id_raw = row["doc_id"]
                keyword_label = row["keyword_label"]
                if doc_id_raw is None or not keyword_label:
                    continue
                keyword_text = str(keyword_label)
                if not self._keyword_matches_topic(keyword_text, topic):
                    continue

                doc_id = str(doc_id_raw)
                matched_keywords.add(keyword_text)
                keyword_docs[keyword_text].add(doc_id)
                doc_labels[doc_id] = str(row["doc_label"] or doc_id)
                doc_sources[doc_id] = str(row["source"] or "neo4j")
                doc_types[doc_id] = str(row["doc_type"] or "unknown").lower()
                doc_keywords[doc_id].add(keyword_text)
                doc_years[doc_id] = _to_year(row.get("doc_year"))
                doc_dois[doc_id] = _clean(row.get("doc_doi"))

                pid_raw = row["pid"]
                if pid_raw is None:
                    continue
                pid = str(pid_raw)
                if unit_people and pid not in unit_people:
                    continue
                person_names[pid] = str(row["person_label"] or pid)
                display_names[pid] = self._display_name_from_row(row, person_names[pid])
                person_docs[pid].add(doc_id)
                doc_people[doc_id].add(pid)

        diag["matched_keywords"] = {kw: len(docs) for kw, docs in keyword_docs.items()}
        diag["unit_filter_applied"] = bool(unit_people) if unit else None
        if not matched_keywords:
            diag["reason"] = "no_keyword_match"
            return None
        if not person_docs:
            diag["reason"] = "no_people_for_keywords"
            return None

        requested_threshold = expert_threshold if expert_threshold is not None else _DEFAULT_TOPIC_THRESHOLD
        threshold = requested_threshold
        candidates = [pid for pid, docs in person_docs.items() if len(docs) >= threshold]
        if not candidates and threshold > 1:
            threshold = 1
            candidates = [pid for pid, docs in person_docs.items() if len(docs) >= threshold]
        if not candidates:
            diag["reason"] = "no_people_for_keywords"
            return None

        # "Tie-break: name, alphabetically" sorts on the stored ranking key
        # (person_names), never on the display name.
        candidates = sorted(
            candidates,
            key=lambda pid: (
                -len(person_docs[pid]),
                -sum(len(doc_keywords[doc_id]) for doc_id in person_docs[pid]),
                person_names.get(pid, pid),
                pid,
            ),
        )
        seed_doc_ids = sorted(
            {doc_id for pid in candidates for doc_id in person_docs[pid]},
            key=lambda doc_id: (
                -len(doc_people.get(doc_id, set())),
                -len(doc_keywords.get(doc_id, set())),
                doc_labels.get(doc_id, doc_id),
                doc_id,
            ),
        )
        seed_entities = [
            EntityHit(
                id=doc_id,
                label=doc_labels.get(doc_id, doc_id),
                entity_type=doc_types.get(doc_id, "unknown"),
                score=float(len(doc_keywords.get(doc_id, set()))),
            )
            for doc_id in seed_doc_ids[:25]
        ]

        topic_label = topic
        keyword_summary = ", ".join(sorted(matched_keywords)[:8])
        expert_facts: Dict[str, Fact] = {}
        for pid in candidates:
            supporting = self._keyword_supporting_facts(
                pid=pid,
                docs=person_docs[pid],
                doc_labels=doc_labels,
                doc_sources=doc_sources,
                person_labels=display_names,
                doc_keywords=doc_keywords,
            )
            expert_facts[pid] = Fact(
                predicate="expert_in",
                args=(display_names.get(pid, pid), topic_label),
                is_base=False,
                derivation=DerivationNode(
                    rule_name="kg_keyword_expert",
                    rule_text=f"expert_in(P,Q) :- authored_or_participated(P,D), keyword_match(D,Q), count(D) >= {threshold}",
                    supporting_facts=supporting,
                ),
            )

        def person_evidence(pid: str) -> PersonEvidence:
            docs = person_docs[pid]
            # Same order and cap as _keyword_supporting_facts, so the UI can align them.
            shown = sorted(
                docs,
                key=keyword_doc_sort_key(doc_keywords, doc_labels),
            )[:5]
            evidence = self._person_evidence(
                name=person_names.get(pid, pid),
                display_name=display_names.get(pid, pid),
                docs=docs,
                shown=shown,
                doc_labels=doc_labels,
                doc_types=doc_types,
                doc_years=doc_years,
                doc_dois=doc_dois,
                doc_sources=doc_sources,
                doc_keywords=doc_keywords,
            )
            evidence.keyword_hits = sum(len(doc_keywords[doc_id]) for doc_id in docs)
            return evidence

        def retrieval_info() -> RetrievalInfo:
            return self._kg_retrieval_info(
                topic=topic,
                unit=unit,
                keyword_docs=keyword_docs,
                requested_threshold=requested_threshold,
                applied_threshold=threshold,
                unit_filter_applied=bool(unit_people) if unit else None,
            )

        if template == "expert_finding":
            selected_people = candidates[:_FALLBACK_MAX_ANSWERS]
            answers = [expert_facts[pid] for pid in selected_people]
            response = QueryResponse(
                template=template,
                question=question,
                seed_entities=seed_entities,
                subgraph=SubgraphStats(
                    node_count=len(seed_doc_ids) + len(person_docs) + len(matched_keywords),
                    relationship_count=sum(len(docs) for docs in person_docs.values()) + sum(
                        len(keywords) for keywords in doc_keywords.values()
                    ),
                    seed_entity_count=len(seed_entities),
                ),
                answers=[fact.to_dict() for fact in answers],
                intermediate_facts=[],
                supporting_paths=self._supporting_paths_for_topic_people(
                    people=selected_people,
                    person_docs=person_docs,
                    doc_labels=doc_labels,
                    person_labels=display_names,
                    doc_keywords=doc_keywords,
                ),
                provenance=self._provenance_entries(
                    doc_sources,
                    person_docs,
                    selected_people,
                    include_default_opensearch=False,
                ),
                negative_constraints_checked=[
                    f"Matched KG keywords: {keyword_summary}"
                ],
                answer_count=len(answers),
            )
            response.retrieval = retrieval_info()
            response.ranking = RankingInfo(
                criteria=KG_EXPERT_CRITERIA,
                answers=[
                    AnswerRanking(position=i + 1, people=[person_evidence(pid)])
                    for i, pid in enumerate(selected_people)
                ],
            )
            return response

        coauthors = self._global_coauthor_pairs(candidates)
        pair_answers: List[Tuple[str, str]] = []
        for i, p1 in enumerate(candidates):
            for p2 in candidates[i + 1:]:
                if tuple(sorted((p1, p2))) in coauthors:
                    continue
                pair_answers.append((p1, p2))
        if not pair_answers:
            diag["reason"] = "no_uncoauthored_pairs"
            return None

        # "Tie-break: names, alphabetically" uses the stored ranking key
        # (person_names), never the display name.
        ranked_pairs = sorted(
            pair_answers,
            key=lambda pair: (
                -(len(person_docs[pair[0]]) + len(person_docs[pair[1]])),
                -min(len(person_docs[pair[0]]), len(person_docs[pair[1]])),
                person_names.get(pair[0], pair[0]),
                person_names.get(pair[1], pair[1]),
                pair[0],
                pair[1],
            ),
        )[:_FALLBACK_MAX_ANSWERS]
        answers = [
            Fact(
                predicate="latent_collab",
                args=(display_names.get(p1, p1), display_names.get(p2, p2), topic_label),
                is_base=False,
                derivation=DerivationNode(
                    rule_name="kg_keyword_latent_collab",
                    rule_text="latent_collab(P1,P2,Q) :- expert_in(P1,Q), expert_in(P2,Q), NOT coauthor(P1,P2)",
                    supporting_facts=[expert_facts[p1], expert_facts[p2]],
                ),
            )
            for p1, p2 in ranked_pairs
        ]
        ranked_people = list(dict.fromkeys([pid for pair in ranked_pairs for pid in pair]))
        response = QueryResponse(
            template=template,
            question=question,
            seed_entities=seed_entities,
            subgraph=SubgraphStats(
                node_count=len(seed_doc_ids) + len(person_docs) + len(matched_keywords),
                relationship_count=sum(len(docs) for docs in person_docs.values()) + sum(
                    len(keywords) for keywords in doc_keywords.values()
                ),
                seed_entity_count=len(seed_entities),
            ),
            answers=[fact.to_dict() for fact in answers],
            intermediate_facts=[expert_facts[pid].to_dict() for pid in ranked_people],
            supporting_paths=self._supporting_paths_for_topic_people(
                people=ranked_people,
                person_docs=person_docs,
                doc_labels=doc_labels,
                person_labels=display_names,
                doc_keywords=doc_keywords,
            ),
            provenance=self._provenance_entries(
                doc_sources,
                person_docs,
                ranked_people,
                include_default_opensearch=False,
            ),
            negative_constraints_checked=[
                f"Matched KG keywords: {keyword_summary}"
            ] + [
                f"NOT coauthor({display_names.get(p1, p1)}, {display_names.get(p2, p2)})"
                for p1, p2 in ranked_pairs
            ],
            answer_count=len(answers),
        )
        response.retrieval = retrieval_info()
        response.retrieval.coauthorship_check = "whole_graph"
        response.ranking = RankingInfo(
            criteria=PAIR_CRITERIA,
            answers=[
                self._pair_ranking(i, person_evidence(p1), person_evidence(p2))
                for i, (p1, p2) in enumerate(ranked_pairs)
            ],
        )
        return response

    # ------------------------------------------------------------------
    # Retrieval transparency and ranking inputs
    # ------------------------------------------------------------------

    @staticmethod
    def _display_name_from_row(row: Any, ranking_key: str) -> str:
        """Display name from a row carrying person_name/person_first_name/person_last_name."""
        return person_display_name(
            row.get("person_name"),
            row.get("person_first_name"),
            row.get("person_last_name"),
            ranking_key,
        )

    @staticmethod
    def _person_evidence(
        name: str,
        docs: Set[str],
        shown: List[str],
        doc_labels: Dict[str, str],
        doc_types: Dict[str, str],
        doc_years: Dict[str, Optional[int]],
        doc_dois: Dict[str, Optional[str]],
        doc_sources: Dict[str, str],
        doc_keywords: Optional[Dict[str, Set[str]]] = None,
        seed_rank: Optional[Dict[str, int]] = None,
        display_name: Optional[str] = None,
    ) -> PersonEvidence:
        years = [y for y in (doc_years.get(d) for d in docs) if y is not None]
        ranks = [seed_rank[d] + 1 for d in docs if seed_rank is not None and d in seed_rank]
        return PersonEvidence(
            name=name,
            display_name=display_name or name,
            document_count=len(docs),
            best_retrieval_rank=min(ranks) if ranks else None,
            first_year=min(years) if years else None,
            last_year=max(years) if years else None,
            documents=[
                EvidenceDocument(
                    id=doc_id,
                    type=doc_types.get(doc_id, "unknown"),
                    title=doc_labels.get(doc_id, doc_id),
                    year=doc_years.get(doc_id),
                    doi=doc_dois.get(doc_id),
                    source=doc_sources.get(doc_id),
                    matched_keywords=sorted(doc_keywords.get(doc_id, set()))[:3] if doc_keywords else [],
                    retrieval_rank=(seed_rank[doc_id] + 1) if seed_rank and doc_id in seed_rank else None,
                )
                for doc_id in shown
            ],
        )

    @staticmethod
    def _pair_ranking(index: int, a: PersonEvidence, b: PersonEvidence) -> AnswerRanking:
        return AnswerRanking(
            position=index + 1,
            people=[a, b],
            combined_document_count=a.document_count + b.document_count,
            min_document_count=min(a.document_count, b.document_count),
        )

    @staticmethod
    def _coauthor_pairs(doc_people: Dict[str, Set[str]]) -> Set[Tuple[str, str]]:
        pairs: Set[Tuple[str, str]] = set()
        for people in doc_people.values():
            author_ids = sorted(people)
            for idx, p1 in enumerate(author_ids):
                for p2 in author_ids[idx + 1:]:
                    pairs.add((p1, p2))
        return pairs

    @staticmethod
    def _topic_supporting_facts(
        pid: str,
        docs: Set[str],
        doc_labels: Dict[str, str],
        doc_sources: Dict[str, str],
        person_labels: Dict[str, str],
        seed_rank: Dict[str, int],
    ) -> List[Fact]:
        sorted_docs = sorted(docs, key=retrieval_doc_sort_key(seed_rank))[:5]
        person_label = person_labels.get(pid, pid)
        return [
            Fact(
                predicate="retrieved_relevant_doc",
                args=(person_label, doc_labels.get(doc_id, doc_id)),
                is_base=True,
                source=doc_sources.get(doc_id, "opensearch"),
            )
            for doc_id in sorted_docs
        ]

    @staticmethod
    def _keyword_supporting_facts(
        pid: str,
        docs: Set[str],
        doc_labels: Dict[str, str],
        doc_sources: Dict[str, str],
        person_labels: Dict[str, str],
        doc_keywords: Dict[str, Set[str]],
    ) -> List[Fact]:
        person_label = person_labels.get(pid, pid)
        sorted_docs = sorted(
            docs,
            key=keyword_doc_sort_key(doc_keywords, doc_labels),
        )[:5]
        return [
            Fact(
                predicate="kg_topic_evidence",
                args=(
                    person_label,
                    doc_labels.get(doc_id, doc_id),
                    ", ".join(sorted(doc_keywords.get(doc_id, set()))[:3]),
                ),
                is_base=True,
                source=doc_sources.get(doc_id, "neo4j"),
            )
            for doc_id in sorted_docs
        ]

    @staticmethod
    def _supporting_paths_for_people(
        people: List[str],
        person_docs: Dict[str, Set[str]],
        doc_labels: Dict[str, str],
        person_labels: Dict[str, str],
        seed_rank: Dict[str, int],
    ) -> List[str]:
        paths: List[str] = []
        for pid in people:
            docs = sorted(person_docs.get(pid, set()), key=retrieval_doc_sort_key(seed_rank))[:2]
            for doc_id in docs:
                paths.append(
                    f"{person_labels.get(pid, pid)} -[relevant_doc]-> {doc_labels.get(doc_id, doc_id)}"
                )
        return paths

    @staticmethod
    def _supporting_paths_for_topic_people(
        people: List[str],
        person_docs: Dict[str, Set[str]],
        doc_labels: Dict[str, str],
        person_labels: Dict[str, str],
        doc_keywords: Dict[str, Set[str]],
    ) -> List[str]:
        paths: List[str] = []
        for pid in people:
            docs = sorted(
                person_docs.get(pid, set()),
                key=keyword_doc_sort_key(doc_keywords, doc_labels),
            )[:2]
            for doc_id in docs:
                keyword_text = ", ".join(sorted(doc_keywords.get(doc_id, set()))[:3])
                paths.append(
                    f"{person_labels.get(pid, pid)} -[topic_doc]-> {doc_labels.get(doc_id, doc_id)} -[keyword]-> {keyword_text}"
                )
        return paths

    def _global_coauthor_pairs(self, candidate_ids: List[str]) -> Set[Tuple[str, str]]:
        if not candidate_ids:
            return set()
        with self._neo4j._driver.session(database=self._neo4j._database) as session:
            rows = session.run(
                """
                MATCH (p1:Person)-[:AUTHORED]->(d)<-[:AUTHORED]-(p2:Person)
                WHERE p1.id IN $candidate_ids
                  AND p2.id IN $candidate_ids
                  AND p1.id < p2.id
                RETURN DISTINCT p1.id AS p1, p2.id AS p2
                """,
                candidate_ids=candidate_ids,
            )
            return {
                (str(row["p1"]), str(row["p2"]))
                for row in rows
                if row["p1"] is not None and row["p2"] is not None
            }

    @staticmethod
    def _normalize_phrase(text: str) -> List[str]:
        raw_tokens = re.findall(r"[a-z0-9]+", text.lower())
        tokens: List[str] = []
        for token in raw_tokens:
            if len(token) > 4 and token.endswith("ies"):
                token = token[:-3] + "y"
            elif len(token) > 4 and token.endswith("es"):
                token = token[:-2]
            elif len(token) > 3 and token.endswith("s"):
                token = token[:-1]
            tokens.append(token)
        return tokens

    @classmethod
    def _classify_keyword_match(cls, keyword: str, topic: str) -> Optional[str]:
        """
        How a graph keyword relates to the topic, after token normalisation:

        - ``exact``: the keyword is the topic ("machine learning")
        - ``narrower``: the keyword contains the whole topic ("adversarial machine learning")
        - ``partial``: the keyword is only part of the topic ("bread" for "banana bread")

        Returns None when the keyword does not match. These are exactly the
        three branches that `_keyword_matches_topic` has always accepted.
        """
        keyword_tokens = cls._normalize_phrase(keyword)
        topic_tokens = cls._normalize_phrase(topic)
        if not keyword_tokens or not topic_tokens:
            return None
        keyword_phrase = " ".join(keyword_tokens)
        topic_phrase = " ".join(topic_tokens)
        if topic_phrase == keyword_phrase:
            return "exact"
        if f" {topic_phrase} " in f" {keyword_phrase} ":
            return "narrower"
        if len(keyword_tokens) <= len(topic_tokens) and f" {keyword_phrase} " in f" {topic_phrase} ":
            return "partial"
        return None

    @classmethod
    def _keyword_matches_topic(cls, keyword: str, topic: str) -> bool:
        return cls._classify_keyword_match(keyword, topic) is not None

    # ------------------------------------------------------------------
    # Retrieval report
    # ------------------------------------------------------------------

    @staticmethod
    def _evidence_strength(
        strategy: str,
        match_quality: Optional[str],
        threshold_relaxed: bool,
        answered: bool,
        very_short_topic: bool = False,
    ) -> Tuple[str, str]:
        """
        Categorical evidence strength. Fixed rule, no score:

        - none: no answers
        - weak: fallback text retrieval, a partial keyword match, a topic of
          at most 2 letters/digits, or a minimum document count that had to
          be lowered to 1
        - moderate: graph keywords contain the whole topic but none equals it;
          or a tech-transfer chain (rule satisfied, influence only inferred)
        - strong: a graph keyword equals the topic and the minimum held
        """
        if not answered:
            return "none", "No answer was derived."
        if strategy == "graph_pattern":
            return (
                "moderate",
                "Every pair satisfies the rule exactly (a shared author and inventor, publication first), "
                "but the graph records no citation between them, so influence is inferred, not documented.",
            )
        if strategy != "exact_kg_match":
            return (
                "weak",
                "No knowledge-graph keyword matched the topic. Answers come from full-text retrieval "
                "and are not grounded in graph keywords.",
            )
        if match_quality == "partial":
            return (
                "weak",
                "Graph keywords cover only part of the topic, so answers may concern a different subject.",
            )
        if very_short_topic:
            return (
                "weak",
                "The topic is so short that it matches many unrelated keywords.",
            )
        if threshold_relaxed:
            return (
                "weak",
                "Keywords matched, but no person reached the minimum number of documents, so it was lowered to 1.",
            )
        if match_quality == "exact":
            return "strong", "A knowledge-graph keyword equals the topic, and every answer meets the minimum document count."
        return (
            "moderate",
            "Knowledge-graph keywords contain the topic, but none equals it exactly.",
        )

    def _kg_retrieval_info(
        self,
        topic: str,
        unit: Optional[str],
        keyword_docs: Dict[str, Set[str]],
        requested_threshold: int,
        applied_threshold: int,
        unit_filter_applied: Optional[bool],
    ) -> RetrievalInfo:
        matched = self._matched_keyword_report(topic, {k: len(v) for k, v in keyword_docs.items()})
        quality = min((m.match for m in matched), key=_MATCH_ORDER.get, default=None) if matched else None
        unmatched = self._unmatched_terms(topic, [m.keyword for m in matched])
        relaxed = applied_threshold < requested_threshold
        strength, basis = self._evidence_strength(
            "exact_kg_match", quality, relaxed, True, very_short_topic=self._is_very_short(topic)
        )
        warnings: List[RetrievalNotice] = []
        if quality == "partial":
            warnings.append(
                RetrievalNotice(
                    code="partial_topic_match",
                    message="Only part of the topic matched graph keywords"
                    + (f"; not matched: {', '.join(unmatched)}." if unmatched else "."),
                )
            )
        warnings += self._common_warnings(topic, unit, unit_filter_applied, requested_threshold, applied_threshold)
        return RetrievalInfo(
            strategy="exact_kg_match",
            topic=topic,
            match_quality=quality,
            matched_keywords=matched[:_MATCHED_KEYWORDS_REPORTED],
            matched_keyword_total=len(matched),
            unmatched_topic_terms=unmatched,
            suggestions=self._keyword_suggestions(topic, unmatched) if quality == "partial" else [],
            evidence_strength=strength,
            evidence_strength_basis=basis,
            warnings=warnings,
            expert_threshold_requested=requested_threshold,
            expert_threshold_applied=applied_threshold,
            unit_requested=unit,
            unit_filter_applied=unit_filter_applied,
        )

    def _fallback_retrieval_info(
        self,
        template: str,
        topic: Optional[str],
        unit: Optional[str],
        diag: Dict[str, Any],
        requested_threshold: Optional[int],
        applied_threshold: Optional[int],
        unit_filter_applied: Optional[bool],
        answered: bool,
        strategy: str = "fallback_retrieval",
    ) -> RetrievalInfo:
        reason = diag.get("reason") or "no_keyword_match"
        matched = self._matched_keyword_report(topic or "", diag.get("matched_keywords") or {}) if topic else []
        unmatched = self._unmatched_terms(topic, [m.keyword for m in matched]) if topic else []
        # Suggest alternatives only when the topic itself has no exact or narrower keyword.
        wants_suggestions = bool(topic) and not any(m.match in ("exact", "narrower") for m in matched)
        relaxed = (
            requested_threshold is not None
            and applied_threshold is not None
            and applied_threshold < requested_threshold
        )
        strength, basis = self._evidence_strength(strategy if answered else "none", None, relaxed, answered)
        warnings: List[RetrievalNotice] = []
        if answered:
            warnings.append(
                RetrievalNotice(
                    code="fallback_retrieval",
                    message=(
                        f"No graph-keyword evidence was used for “{topic}”. " if topic else "No graph-keyword evidence was used. "
                    )
                    + "These answers come from full-text search and may be unrelated to the topic.",
                )
            )
        warnings += self._common_warnings(topic, unit, unit_filter_applied, requested_threshold, applied_threshold)
        return RetrievalInfo(
            strategy=strategy if answered else "none",
            topic=topic,
            match_quality=None,
            matched_keywords=matched[:_MATCHED_KEYWORDS_REPORTED],
            matched_keyword_total=len(matched),
            unmatched_topic_terms=unmatched,
            fallback_reason=reason,
            fallback_detail=_FALLBACK_REASON_TEXT.get(reason),
            suggestions=self._keyword_suggestions(topic, unmatched) if wants_suggestions else [],
            evidence_strength=strength,
            evidence_strength_basis=basis,
            warnings=warnings,
            expert_threshold_requested=requested_threshold,
            expert_threshold_applied=applied_threshold,
            unit_requested=unit,
            unit_filter_applied=unit_filter_applied,
        )

    def _reference_retrieval(
        self,
        diag: Dict[str, Any],
        topic: Optional[str],
        unit: Optional[str],
        answered: bool,
    ) -> RetrievalInfo:
        """Report for the reference RuleEngine path, reached only when every other branch failed."""
        info = self._fallback_retrieval_info(
            template="",
            topic=topic,
            unit=unit,
            diag=diag,
            requested_threshold=None,
            applied_threshold=None,
            unit_filter_applied=None,
            answered=answered,
        )
        if answered:
            info.fallback_reason = "reference_rule_engine"
            info.fallback_detail = _FALLBACK_REASON_TEXT["reference_rule_engine"]
        return info

    @staticmethod
    def _is_very_short(topic: Optional[str]) -> bool:
        return topic is not None and 0 < len(re.sub(r"[^a-z0-9]", "", topic.lower())) <= 2

    @staticmethod
    def _common_warnings(
        topic: Optional[str],
        unit: Optional[str],
        unit_filter_applied: Optional[bool],
        requested_threshold: Optional[int],
        applied_threshold: Optional[int],
    ) -> List[RetrievalNotice]:
        warnings: List[RetrievalNotice] = []
        if QueryPipeline._is_very_short(topic):
            warnings.append(
                RetrievalNotice(
                    code="very_short_topic",
                    message="Very short topics match many unrelated keywords. Use a more specific phrase.",
                )
            )
        if (
            requested_threshold is not None
            and applied_threshold is not None
            and applied_threshold < requested_threshold
        ):
            warnings.append(
                RetrievalNotice(
                    code="threshold_relaxed",
                    message=f"No person reached {requested_threshold} matching documents, so the minimum was lowered to {applied_threshold}.",
                )
            )
        if unit and unit_filter_applied is False:
            warnings.append(
                RetrievalNotice(
                    code="unit_filter_not_applied",
                    message=f"The unit filter “{unit}” was not applied (no matching people in that unit), so answers cover all of TU Wien.",
                )
            )
        return warnings

    @classmethod
    def _matched_keyword_report(cls, topic: str, keyword_counts: Dict[str, int]) -> List[MatchedKeyword]:
        report = []
        for keyword, count in keyword_counts.items():
            match = cls._classify_keyword_match(keyword, topic)
            if match is not None:
                report.append(MatchedKeyword(keyword=keyword, match=match, document_count=count))
        report.sort(key=lambda m: (_MATCH_ORDER[m.match], -m.document_count, m.keyword))
        return report

    @classmethod
    def _unmatched_terms(cls, topic: Optional[str], keywords: List[str]) -> List[str]:
        """Topic terms (normalised) that appear in none of the matched keywords."""
        if not topic:
            return []
        covered: Set[str] = set()
        for keyword in keywords:
            covered.update(cls._normalize_phrase(keyword))
        return [t for t in dict.fromkeys(cls._normalize_phrase(topic)) if t not in covered]

    def _keyword_vocabulary(self) -> List[Tuple[str, str, int]]:
        """(keyword, normalised phrase, document count) for keywords on >= 2 documents. Cached."""
        cached = getattr(self, "_vocab_cache", None)
        if cached is not None:
            return cached
        by_phrase: Dict[str, Tuple[str, int]] = {}
        with self._neo4j._driver.session(database=self._neo4j._database) as session:
            rows = session.run(
                """
                MATCH (k:Keyword)<-[:PUBLICATION_HAS_KEYWORD|PROJECT_HAS_KEYWORD]-(d)
                WITH coalesce(k.keyword, k.name, k.label) AS kw, count(DISTINCT d) AS docs
                WHERE kw IS NOT NULL AND docs >= $min_docs
                RETURN kw, docs
                """,
                min_docs=_SUGGESTION_MIN_DOCS,
            )
            for row in rows:
                keyword = str(row["kw"]).strip()
                phrase = " ".join(self._normalize_phrase(keyword))
                if not phrase:
                    continue
                docs = int(row["docs"])
                if phrase not in by_phrase or by_phrase[phrase][1] < docs:
                    by_phrase[phrase] = (keyword, docs)
        vocab = [(kw, phrase, docs) for phrase, (kw, docs) in by_phrase.items()]
        self._vocab_cache = vocab
        return vocab

    def _keyword_suggestions(self, topic: Optional[str], unmatched_terms: List[str]) -> List[KeywordSuggestion]:
        """
        Graph keywords to try instead, never invented:

        - similar_spelling: keywords whose normalised phrase is within a
          difflib similarity ratio of 0.8 of the topic (catches typos)
        - shares_term: the most-used keywords containing a topic term that
          no matched keyword covered (only terms of 3+ characters)

        Only keywords attached to at least 2 documents are considered, so a
        suggestion can satisfy the default minimum of 2 documents per expert.
        """
        if not topic or not topic.strip():
            return []
        try:
            vocab = self._keyword_vocabulary()
        except Exception as exc:  # suggestions are optional; never fail the query
            logger.warning("Keyword vocabulary unavailable: %s", exc)
            return []
        topic_phrase = " ".join(self._normalize_phrase(topic))
        if not topic_phrase:
            return []
        by_phrase = {phrase: (kw, docs) for kw, phrase, docs in vocab}
        out: List[KeywordSuggestion] = []
        seen: Set[str] = {topic_phrase}

        close = difflib.get_close_matches(topic_phrase, list(by_phrase), n=_SUGGESTION_LIMIT, cutoff=0.8)
        for phrase in close:
            if phrase in seen:
                continue
            seen.add(phrase)
            kw, docs = by_phrase[phrase]
            out.append(KeywordSuggestion(keyword=kw, document_count=docs, reason="similar_spelling"))

        terms = [t for t in unmatched_terms if len(t) >= 3]
        if terms:
            sharing = sorted(
                (
                    (kw, phrase, docs)
                    for kw, phrase, docs in vocab
                    if phrase not in seen and any(t in phrase.split() for t in terms)
                ),
                key=lambda item: (-item[2], item[0], item[1]),
            )
            for kw, phrase, docs in sharing[: max(0, _SUGGESTION_LIMIT - len(out))]:
                seen.add(phrase)
                out.append(KeywordSuggestion(keyword=kw, document_count=docs, reason="shares_term"))
        return out[:_SUGGESTION_LIMIT]

    @staticmethod
    def _provenance_entries(
        doc_sources: Dict[str, str],
        person_docs: Dict[str, Set[str]],
        people: List[str],
        include_default_opensearch: bool = True,
    ) -> List[Dict[str, str]]:
        # A set of source names, emitted in a fixed order: "opensearch" first
        # (when it is the default retrieval source), then the rest
        # alphabetically. Never the iteration order of a set of documents.
        sources: Set[str] = set()
        for pid in people:
            for doc_id in person_docs.get(pid, set()):
                source = doc_sources.get(doc_id)
                if source:
                    sources.add(source)
        ordered = sorted(sources - {"opensearch"})
        if include_default_opensearch or "opensearch" in sources:
            ordered.insert(0, "opensearch")
        return [{"source": source} for source in ordered[:10]]

    @staticmethod
    def _empty_response(
        template: str,
        question: str,
        seed_entities: List[EntityHit],
        error: str,
    ) -> QueryResponse:
        return QueryResponse(
            template=template,
            question=question,
            seed_entities=seed_entities,
            subgraph=SubgraphStats(node_count=0, relationship_count=0, seed_entity_count=0),
            answers=[],
            intermediate_facts=[],
            supporting_paths=[],
            provenance=[],
            negative_constraints_checked=[],
            answer_count=0,
            error=error,
        )

    def _tech_transfer_chain_rows(self) -> List[Dict[str, Any]]:
        """Every (person, publication, patent) row where the person authored the
        publication and invented the patent, and the publication year is strictly
        before the patent year (application year, else grant year)."""
        with self._neo4j._driver.session(database=self._neo4j._database) as session:
            rows = session.run(
                """
                MATCH (p:Person)-[:AUTHORED]->(pub:Publication),
                      (p)-[:INVENTED]->(pat:Patent)
                WHERE pub.year IS NOT NULL
                  AND trim(toString(pub.year)) <> ''
                  AND (
                      (pat.year_application IS NOT NULL AND trim(toString(pat.year_application)) <> '')
                      OR (pat.year_patented IS NOT NULL AND trim(toString(pat.year_patented)) <> '')
                  )
                WITH
                    p,
                    pub,
                    pat,
                    toInteger(pub.year) AS pub_year,
                    toInteger(coalesce(
                        nullIf(trim(toString(pat.year_application)), ''),
                        nullIf(trim(toString(pat.year_patented)), '')
                    )) AS patent_year
                WHERE patent_year IS NOT NULL
                  AND pub_year < patent_year
                RETURN
                    p.id AS pid,
                    trim(coalesce(p.first_name, '') + ' ' + coalesce(p.last_name, '')) AS person_label,
                    p.name AS person_name,
                    p.first_name AS person_first_name,
                    p.last_name AS person_last_name,
                    pub.id AS pub_id,
                    coalesce(pub.title, pub.title_en, pub.id) AS pub_label,
                    toString(pub_year) AS pub_year,
                    coalesce(pub.source, 'neo4j') AS pub_source,
                    pat.id AS patent_id,
                    coalesce(pat.title, pat.id) AS patent_label,
                    toString(patent_year) AS patent_year,
                    coalesce(pat.source, 'neo4j') AS patent_source,
                    pub.doi AS pub_doi,
                    pat.source_id AS patent_number
                ORDER BY patent_year DESC, pub_year DESC, pub_label
                """
            )
            return [row.data() for row in rows]

    @staticmethod
    def _select_tech_transfer_rows(raw_rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Up to two most recent publications per (person, patent), ordered by
        patent year, publication year and patent title. Uncapped: the caller
        truncates to _TECH_TRANSFER_MAX_ANSWERS."""
        by_patent: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
        for row in raw_rows:
            by_patent[(str(row["pid"]), str(row["patent_id"]))].append(row)

        selected_rows: List[Dict[str, Any]] = []
        for _, patent_rows in by_patent.items():
            patent_rows = sorted(
                patent_rows,
                key=lambda row: (-int(row["pub_year"]), row["pub_label"], str(row["pub_id"])),
            )
            selected_rows.extend(patent_rows[:2])

        return sorted(
            selected_rows,
            key=lambda row: (
                -int(row["patent_year"]),
                -int(row["pub_year"]),
                row["patent_label"],
                str(row["patent_id"]),
                row["pub_label"],
                str(row["pub_id"]),
                str(row["pid"]),
            ),
        )

    def tech_transfer_unit_counts(self, unit_labels: Sequence[str]) -> Dict[str, int]:
        """Uncapped tech-transfer answer count for each unit label.

        Uses exactly what POST /query tech_transfer does for a unit: the same
        unit-to-people resolution (find_people_by_unit, including sub-units),
        the same chain rows and year rule, and the same selection (at most two
        publications per person and patent), but before the
        _TECH_TRANSFER_MAX_ANSWERS cap. A unit that resolves to nobody counts
        0: POST would ignore that unit filter (unit_filter_applied=False) and
        answer for all of TU Wien instead.

        The graph is static at runtime, so results are cached in memory.
        """
        lock = self.__dict__.setdefault("_tt_counts_lock", threading.Lock())
        with lock:
            cache: Dict[str, int] = self.__dict__.setdefault("_tt_counts_cache", {})
            missing = sorted({lbl for lbl in unit_labels if lbl and lbl not in cache})
            if missing:
                rows = self._tech_transfer_chain_rows()
                with ThreadPoolExecutor(max_workers=_UNIT_COUNT_WORKERS) as pool:
                    people_sets = list(pool.map(self._neo4j.find_people_by_unit, missing))
                for label, people in zip(missing, people_sets):
                    if not people:
                        cache[label] = 0
                        continue
                    unit_rows = [row for row in rows if str(row["pid"]) in people]
                    cache[label] = len(self._select_tech_transfer_rows(unit_rows))
            return {lbl: cache.get(lbl, 0) for lbl in unit_labels if lbl}

    def _fallback_tech_transfer_query(
        self,
        template: str,
        question: str,
        unit: Optional[str],
    ) -> Optional[QueryResponse]:
        unit_people = self._neo4j.find_people_by_unit(unit) if unit else set()

        raw_rows = self._tech_transfer_chain_rows()

        if unit_people:
            raw_rows = [row for row in raw_rows if str(row["pid"]) in unit_people]

        unit_filter_applied = bool(unit_people) if unit else None
        tt_warnings = self._common_warnings(None, unit, unit_filter_applied, None, None)

        if not raw_rows:
            empty = self._empty_response(template, question, [], "No publication-to-patent chains found")
            strength, basis = self._evidence_strength("graph_pattern", None, False, False)
            empty.retrieval = RetrievalInfo(
                strategy="none",
                evidence_strength=strength,
                evidence_strength_basis=basis,
                fallback_detail="No publication by a TU Wien author precedes a patent by the same person"
                + (f" within {unit}." if unit else "."),
                warnings=tt_warnings,
                unit_requested=unit,
                unit_filter_applied=unit_filter_applied,
            )
            return empty

        selected_rows = self._select_tech_transfer_rows(raw_rows)[:_TECH_TRANSFER_MAX_ANSWERS]

        answers: List[Fact] = []
        supporting_paths: List[str] = []
        provenance: List[Dict[str, str]] = []
        seen_sources: Set[str] = set()
        seed_entities_map: Dict[Tuple[str, str], EntityHit] = {}

        for row in selected_rows:
            # Fact args and paths are read by people: use the display name.
            # PersonEvidence.name keeps the stored label (see person_names.py).
            person_label = self._display_name_from_row(row, row["person_label"] or row["pid"])
            pub_label = row["pub_label"]
            patent_label = row["patent_label"]
            pub_year = row["pub_year"]
            patent_year = row["patent_year"]
            pub_source = row["pub_source"]
            patent_source = row["patent_source"]

            authored_fact = Fact(
                predicate="authored",
                args=(person_label, pub_label),
                is_base=True,
                source=pub_source,
            )
            invented_fact = Fact(
                predicate="invented",
                args=(person_label, patent_label),
                is_base=True,
                source=patent_source,
            )
            temporal_fact = Fact(
                predicate="publication_before_patent",
                args=(pub_label, patent_label, pub_year, patent_year),
                is_base=True,
            )
            answers.append(
                Fact(
                    predicate="influences",
                    args=(pub_label, patent_label),
                    is_base=False,
                    derivation=DerivationNode(
                        rule_name="retrieval_influences",
                        rule_text="influences(Pub,Patent) :- authored(Person,Pub), invented(Person,Patent), pub_year < patent_year",
                        supporting_facts=[authored_fact, invented_fact, temporal_fact],
                    ),
                )
            )
            supporting_paths.append(f"{person_label} -[authored]-> {pub_label}")
            supporting_paths.append(f"{person_label} -[invented]-> {patent_label}")

            for source in [pub_source, patent_source]:
                if source and source not in seen_sources:
                    seen_sources.add(source)
                    provenance.append({"source": source})

            seed_entities_map[(row["pub_id"], "publication")] = EntityHit(
                id=str(row["pub_id"]),
                label=pub_label,
                entity_type="publication",
                score=1.0,
            )
            seed_entities_map[(row["patent_id"], "patent")] = EntityHit(
                id=str(row["patent_id"]),
                label=patent_label,
                entity_type="patent",
                score=1.0,
            )

        strength, basis = self._evidence_strength("graph_pattern", None, False, bool(answers))
        rankings = [
            AnswerRanking(
                position=i + 1,
                people=[
                    PersonEvidence(
                        name=row["person_label"] or row["pid"],
                        display_name=self._display_name_from_row(row, row["person_label"] or row["pid"]),
                    )
                ],
                publication=EvidenceDocument(
                    id=str(row["pub_id"]),
                    type="publication",
                    title=row["pub_label"],
                    year=_to_year(row["pub_year"]),
                    doi=_clean(row.get("pub_doi")),
                    source=row["pub_source"],
                ),
                patent=EvidenceDocument(
                    id=str(row["patent_id"]),
                    type="patent",
                    title=row["patent_label"],
                    year=_to_year(row["patent_year"]),
                    patent_number=_clean(row.get("patent_number")),
                    source=row["patent_source"],
                ),
                years_between=(
                    _to_year(row["patent_year"]) - _to_year(row["pub_year"])
                    if _to_year(row["patent_year"]) is not None and _to_year(row["pub_year"]) is not None
                    else None
                ),
            )
            for i, row in enumerate(selected_rows)
        ]
        return QueryResponse(
            retrieval=RetrievalInfo(
                strategy="graph_pattern",
                evidence_strength=strength,
                evidence_strength_basis=basis,
                warnings=tt_warnings,
                unit_requested=unit,
                unit_filter_applied=unit_filter_applied,
            ),
            ranking=RankingInfo(criteria=TECH_TRANSFER_CRITERIA, answers=rankings),
            template=template,
            question=question,
            seed_entities=list(seed_entities_map.values())[: 2 * _TECH_TRANSFER_MAX_ANSWERS],
            subgraph=SubgraphStats(
                node_count=len({row["pid"] for row in selected_rows}) + len(seed_entities_map),
                relationship_count=2 * len(selected_rows),
                seed_entity_count=len(seed_entities_map),
            ),
            answers=[fact.to_dict() for fact in answers],
            intermediate_facts=[],
            supporting_paths=supporting_paths,
            provenance=provenance,
            negative_constraints_checked=[],
            answer_count=len(answers),
        )

    def _collaboration_network_query(
        self,
        template: str,
        question: str,
        topic: Optional[str],
        unit: Optional[str],
        expert_threshold: int,
    ) -> Optional[QueryResponse]:
        """
        Find collaborators of topic experts: people who have co-authored papers
        with experts in the specified topic and optional organizational unit.

        Returns pairs: (expert, collaborator, shared_publication_count)
        """
        if not topic:
            logger.warning("collaboration_network requires topic parameter")
            return None

        # Tokenize topic for keyword matching
        topic_tokens = re.split(r'\s+', topic.strip())

        # Resolve unit names if provided
        unit_names: Set[str] | None = None
        if unit:
            unit_names = self._neo4j.find_people_by_unit(unit)
            if not unit_names:
                # Try using unit name directly for affiliation matching
                unit_names = {unit.lower()}

        # Query Neo4j for collaborators
        try:
            collabs = self._neo4j.find_collaborators_by_topic_and_unit(
                topic_tokens=topic_tokens,
                unit_names=unit_names,
                expert_threshold=expert_threshold,
                limit=_FALLBACK_MAX_ANSWERS * 3,
            )
        except Exception as e:
            logger.error("Error querying collaborators: %s", e)
            return None

        if not collabs:
            logger.info("No collaborators found for topic=%s, unit=%s", topic, unit)
            return None

        # Build Fact objects for answers
        answers: List[Fact] = []
        supporting_paths: List[str] = []
        provenance: List[Dict[str, str]] = []
        seen_sources: Set[str] = set()
        seed_entities_map: Dict[Tuple[str, str], EntityHit] = {}

        for collab in collabs[:_FALLBACK_MAX_ANSWERS]:
            # Stored names stay the identity key of seed_entities_map; every
            # string a reader sees uses the display names.
            expert_key = collab["expert_name"]
            collab_key = collab["collab_name"]
            expert_name = collab.get("expert_display_name", expert_key)
            collab_name = collab.get("collab_display_name", collab_key)
            shared_count = collab["shared_pub_count"]
            titles = collab["sample_titles"]

            # Create supporting facts for the derivation
            shared_pub_facts = [
                Fact(
                    predicate="co_authored",
                    args=(expert_name, collab_name, title[:50] if title else ""),
                    is_base=True,
                    source="reposiTUM",
                )
                for title in titles
            ]

            answers.append(
                Fact(
                    predicate="collaborates_with",
                    args=(expert_name, collab_name, topic.lower()),
                    is_base=False,
                    derivation=DerivationNode(
                        rule_name="kg_collaboration",
                        rule_text=f"collaborates_with(Expert, Collaborator, Topic) :- expert_in(Expert, Topic), co_authored(Expert, Collaborator, Pub), count(Pub) >= 1",
                        supporting_facts=shared_pub_facts,
                    ),
                )
            )

            # Add supporting path
            supporting_paths.append(
                f"{expert_name} -[co_authored {shared_count} pubs]-> {collab_name}"
            )

            # Track provenance
            if "reposiTUM" not in seen_sources:
                seen_sources.add("reposiTUM")
                provenance.append({"source": "reposiTUM"})

            # Track seed entities
            seed_entities_map[(expert_key, "person")] = EntityHit(
                id=collab["expert_id"],
                label=expert_name,
                entity_type="person",
                score=float(shared_count),
            )
            seed_entities_map[(collab_key, "person")] = EntityHit(
                id=collab["collab_id"],
                label=collab_name,
                entity_type="person",
                score=float(shared_count),
            )

        return QueryResponse(
            template=template,
            question=question,
            seed_entities=list(seed_entities_map.values()),
            subgraph=SubgraphStats(
                node_count=len(seed_entities_map),
                relationship_count=len(answers),
                seed_entity_count=len(set(c["expert_id"] for c in collabs)),
            ),
            answers=[fact.to_dict() for fact in answers],
            intermediate_facts=[],
            supporting_paths=supporting_paths,
            provenance=provenance,
            negative_constraints_checked=[f"Topic match: {topic}"],
            answer_count=len(answers),
        )

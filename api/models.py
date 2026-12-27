from __future__ import annotations
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Request
# ---------------------------------------------------------------------------

class QueryRequest(BaseModel):
    template: str = Field(
        description="Query template: 'latent_collab' | 'expert_finding' | 'tech_transfer' | 'collaboration_network'",
        examples=["latent_collab"],
    )
    question: str = Field(
        description="Natural language question used for entity retrieval",
        examples=["Who could collaborate on machine learning at the Faculty of Informatics?"],
    )
    topic: Optional[str] = Field(
        default=None,
        description="Topic label to filter on (e.g. 'machine learning')",
    )
    unit: Optional[str] = Field(
        default=None,
        description="Organisational unit name to filter on (e.g. 'Faculty of Informatics')",
    )
    expert_threshold: Optional[int] = Field(
        default=None,
        description="Override minimum publication count for expert_in (default: 3)",
    )


# ---------------------------------------------------------------------------
# Response — mirrors EvaluationResult.to_dict() with extra metadata
# ---------------------------------------------------------------------------

class EntityHit(BaseModel):
    id: str
    label: str
    entity_type: str
    score: float


class SubgraphStats(BaseModel):
    node_count: int
    relationship_count: int
    seed_entity_count: int


# ---------------------------------------------------------------------------
# Retrieval transparency and ranking inputs (additive, all optional)
#
# These fields only report what the pipeline already knows about the branch
# it took and the counts it ranked by. No confidence numbers are invented:
# `evidence_strength` is a category derived from the match strategy and the
# match quality by the fixed rule documented in pipeline._evidence_strength.
# ---------------------------------------------------------------------------

MatchQuality = Literal["exact", "narrower", "partial"]


class MatchedKeyword(BaseModel):
    keyword: str
    match: MatchQuality = Field(
        description="exact: keyword equals the topic; narrower: keyword contains the whole topic; "
        "partial: keyword covers only part of the topic"
    )
    document_count: int = Field(description="Publications and projects in the graph carrying this keyword")


class KeywordSuggestion(BaseModel):
    keyword: str = Field(description="A knowledge-graph keyword (attached to at least 2 documents)")
    document_count: int
    reason: Literal["similar_spelling", "shares_term"]


class RetrievalNotice(BaseModel):
    code: str
    message: str


class RetrievalInfo(BaseModel):
    strategy: Literal["exact_kg_match", "fallback_retrieval", "graph_pattern", "none"]
    topic: Optional[str] = None
    match_quality: Optional[MatchQuality] = Field(
        default=None, description="Best match among the matched keywords (exact > narrower > partial)"
    )
    matched_keywords: List[MatchedKeyword] = Field(default_factory=list)
    matched_keyword_total: int = 0
    unmatched_topic_terms: List[str] = Field(default_factory=list)
    fallback_reason: Optional[str] = None
    fallback_detail: Optional[str] = None
    suggestions: List[KeywordSuggestion] = Field(default_factory=list)
    evidence_strength: Literal["strong", "moderate", "weak", "none"]
    evidence_strength_basis: str
    warnings: List[RetrievalNotice] = Field(default_factory=list)
    expert_threshold_requested: Optional[int] = None
    expert_threshold_applied: Optional[int] = None
    unit_requested: Optional[str] = None
    unit_filter_applied: Optional[bool] = None
    coauthorship_check: Optional[Literal["whole_graph", "retrieved_documents"]] = None


class EvidenceDocument(BaseModel):
    id: str
    type: str
    title: str
    year: Optional[int] = None
    doi: Optional[str] = None
    patent_number: Optional[str] = None
    source: Optional[str] = None
    matched_keywords: List[str] = Field(default_factory=list)
    retrieval_rank: Optional[int] = Field(default=None, description="1-based rank in the fallback text retrieval")


class PersonEvidence(BaseModel):
    name: str = Field(
        description="Stored person label; the alphabetical tie-break sorts on this value. "
        "Some graph records store it surname-first."
    )
    display_name: Optional[str] = Field(
        default=None,
        description="Name for display: first name and last name when both are recorded, else the stored name. "
        "Fact strings, supporting paths and negative constraints use this form.",
    )
    document_count: Optional[int] = Field(
        default=None,
        description="All documents that satisfied the rule (not capped at the 5 listed); None where the rule is not count-based",
    )
    keyword_hits: Optional[int] = None
    best_retrieval_rank: Optional[int] = None
    first_year: Optional[int] = None
    last_year: Optional[int] = None
    documents: List[EvidenceDocument] = Field(
        default_factory=list,
        description="The documents listed in the supporting facts, in the same order",
    )


class AnswerRanking(BaseModel):
    position: int
    people: List[PersonEvidence] = Field(default_factory=list)
    combined_document_count: Optional[int] = None
    min_document_count: Optional[int] = None
    publication: Optional[EvidenceDocument] = None
    patent: Optional[EvidenceDocument] = None
    years_between: Optional[int] = None


class RankingInfo(BaseModel):
    criteria: List[str] = Field(description="The sort keys actually used, in order")
    answers: List[AnswerRanking] = Field(description="Aligned with `answers` by index")


class QueryResponse(BaseModel):
    template: str
    question: str
    seed_entities: List[EntityHit]
    subgraph: SubgraphStats
    answers: List[Dict[str, Any]]
    intermediate_facts: List[Dict[str, Any]]
    supporting_paths: List[str]
    provenance: List[Dict[str, Any]]
    negative_constraints_checked: List[str]
    answer_count: int
    error: Optional[str] = None
    retrieval: Optional[RetrievalInfo] = None
    ranking: Optional[RankingInfo] = None


class HealthResponse(BaseModel):
    status: str
    neo4j: bool
    opensearch: bool

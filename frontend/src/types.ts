/* ------------------------------------------------------------------ */
/* API contract (mirrors api/models.py and api/main.py)                */
/* ------------------------------------------------------------------ */

/** Templates exposed in the UI. `collaboration_network` exists in the API but is not evaluated. */
export type Template = "expert_finding" | "latent_collab" | "tech_transfer";

export type TemplateParameter = "topic" | "unit";

export interface EntityHit {
  id: string;
  label: string;
  entity_type: string;
  score: number;
}

export interface SubgraphStats {
  node_count: number;
  relationship_count: number;
  seed_entity_count: number;
}

export interface DerivationNode {
  rule_name: string;
  rule_text: string;
  supporting_facts: FactDict[];
}

export interface FactDict {
  fact: string;
  predicate: string;
  args: (string | number)[];
  is_base: boolean;
  source?: string;
  source_date?: string;
  derivation?: DerivationNode;
}

export interface ProvenanceEntry {
  source: string;
  date?: string;
}

/* Retrieval transparency and ranking inputs (optional; added to /query in v2). */

export type RetrievalStrategy = "exact_kg_match" | "fallback_retrieval" | "graph_pattern" | "none";
export type MatchQuality = "exact" | "narrower" | "partial";
export type EvidenceStrength = "strong" | "moderate" | "weak" | "none";

export interface MatchedKeyword {
  keyword: string;
  match: MatchQuality;
  document_count: number;
}

export interface KeywordSuggestion {
  keyword: string;
  document_count: number;
  reason: "similar_spelling" | "shares_term";
}

export interface RetrievalNotice {
  code: string;
  message: string;
}

export interface RetrievalInfo {
  strategy: RetrievalStrategy;
  topic?: string | null;
  match_quality?: MatchQuality | null;
  matched_keywords: MatchedKeyword[];
  matched_keyword_total: number;
  unmatched_topic_terms: string[];
  fallback_reason?: string | null;
  fallback_detail?: string | null;
  suggestions: KeywordSuggestion[];
  evidence_strength: EvidenceStrength;
  evidence_strength_basis: string;
  warnings: RetrievalNotice[];
  expert_threshold_requested?: number | null;
  expert_threshold_applied?: number | null;
  unit_requested?: string | null;
  unit_filter_applied?: boolean | null;
  coauthorship_check?: "whole_graph" | "retrieved_documents" | null;
}

export interface EvidenceDocument {
  id: string;
  type: string;
  title: string;
  year?: number | null;
  doi?: string | null;
  patent_number?: string | null;
  source?: string | null;
  matched_keywords: string[];
  retrieval_rank?: number | null;
}

export interface PersonEvidence {
  /** Stored label; the API's alphabetical tie-break sorts on it. Some records are surname-first. */
  name: string;
  /** First and last name when both are recorded (API 1.0.4+). Show this, not `name`. */
  display_name?: string | null;
  document_count?: number | null;
  keyword_hits?: number | null;
  best_retrieval_rank?: number | null;
  first_year?: number | null;
  last_year?: number | null;
  documents: EvidenceDocument[];
}

export interface AnswerRanking {
  position: number;
  people: PersonEvidence[];
  combined_document_count?: number | null;
  min_document_count?: number | null;
  publication?: EvidenceDocument | null;
  patent?: EvidenceDocument | null;
  years_between?: number | null;
}

export interface RankingInfo {
  criteria: string[];
  answers: AnswerRanking[];
}

export interface QueryResponse {
  template: string;
  question: string;
  seed_entities: EntityHit[];
  subgraph: SubgraphStats;
  answers: FactDict[];
  intermediate_facts: FactDict[];
  supporting_paths: string[];
  provenance: ProvenanceEntry[];
  negative_constraints_checked: string[];
  answer_count: number;
  error?: string | null;
  retrieval?: RetrievalInfo | null;
  ranking?: RankingInfo | null;
}

export interface QueryRequest {
  template: Template;
  question: string;
  topic?: string;
  unit?: string;
  expert_threshold?: number;
}

export interface TemplateInfo {
  id: string;
  label: string;
  description: string;
  parameters: string[];
}

export interface UnitOption {
  id: string;
  label: string;
  kind: string;
  parent_id?: string | null;
  /** Only from GET /units?template=tech_transfer: answers before the 10-answer cap. */
  tech_transfer_count?: number;
}

/** GET /units?template=tech_transfer: units with at least one publication-to-patent answer. */
export interface TechTransferUnits {
  units: UnitOption[];
  total: number;
  maxAnswers: number;
}

export interface HealthStatus {
  status: string;
  neo4j: boolean;
  opensearch: boolean;
}

/* ------------------------------------------------------------------ */
/* UI view models                                                      */
/* ------------------------------------------------------------------ */

/** Plain-language description of a question type, shown in the template picker. */
export interface TemplateDefinition {
  id: Template;
  label: string;
  question: string;
  explanation: string;
  returns: string;
  parameters: TemplateParameter[];
  requiresTopic: boolean;
}

/** The values a user fills in before running a query. */
export interface QueryInput {
  template: Template;
  topic: string;
  unit: string;
  threshold: string;
}

export interface ExampleQuery {
  template: Template;
  topic?: string;
  unit?: string;
}

/** A completed run: the input it was made with and what came back. */
export interface QueryRun {
  input: QueryInput;
  result: QueryResponse;
}

export interface QueryFailure {
  input: QueryInput;
  message: string;
  status?: number;
}

/**
 * Request lifecycle for the results area. `previous` keeps the last completed
 * run visible (dimmed) while a new query is in flight.
 */
export type QueryState =
  | { status: "idle" }
  | { status: "loading"; input: QueryInput; startedAt: number; previous: QueryRun | null }
  | { status: "error"; failure: QueryFailure }
  | { status: "success"; run: QueryRun };

export type FieldName = "topic" | "unit" | "threshold";
export type FieldErrors = Partial<Record<FieldName, string>>;

/** A unit enriched with its ancestor path, used by the unit autocomplete. */
export interface UnitEntry extends UnitOption {
  path: string[];
  searchText: string;
}

/**
 * Both unit lists the form can offer. Technology transfer only offers units
 * that return at least one answer; every other template offers all units.
 */
export interface UnitLists {
  all: UnitEntry[];
  allStatus: LoadStatus;
  techTransfer: UnitEntry[];
  techTransferStatus: LoadStatus;
  /** Answers for all of TU Wien, after the cap (what an empty unit returns). */
  techTransferOverall: number | null;
}

/** One parsed body literal of a Datalog-style rule. */
export interface RuleLiteral {
  text: string;
  negated: boolean;
  kind: "atom" | "comparison";
}

export interface ParsedRule {
  head: string;
  headVars: string[];
  body: RuleLiteral[];
}

/** Segment of a supporting path, e.g. `Person -[authored]-> Publication`. */
export interface PathStep {
  node: string;
  relation?: string;
}

export interface SourceCount {
  source: string;
  count: number;
}

/** A negative constraint rendered in plain language. */
export interface CheckedConstraint {
  raw: string;
  summary: string;
}

export type LoadStatus = "loading" | "ready" | "error";

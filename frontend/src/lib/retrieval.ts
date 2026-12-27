import type {
  EvidenceStrength,
  MatchQuality,
  QueryResponse,
  RetrievalInfo,
  RetrievalStrategy,
} from "../types";
import { parseKeywordNote, queryLevelNotes } from "./evidence";

export type StrengthView = EvidenceStrength | "unknown";

/** RetrievalInfo as the UI uses it; `inferred` when an older API omitted the field. */
export interface RetrievalView extends Omit<RetrievalInfo, "evidence_strength"> {
  evidence_strength: StrengthView;
  inferred: boolean;
}

const RULE_STRATEGY: Record<string, RetrievalStrategy> = {
  kg_keyword_expert: "exact_kg_match",
  kg_keyword_latent_collab: "exact_kg_match",
  retrieval_expert: "fallback_retrieval",
  retrieval_latent_collab: "fallback_retrieval",
  retrieval_influences: "graph_pattern",
};

/**
 * Uses the API's `retrieval` report when present. Otherwise infers only what
 * the rule names prove (which branch ran) and reports strength as unknown;
 * it never guesses a match quality.
 */
export function retrievalFor(result: QueryResponse): RetrievalView {
  if (result.retrieval) return { ...result.retrieval, inferred: false };

  const rule = result.answers[0]?.derivation?.rule_name;
  const strategy: RetrievalStrategy =
    result.answers.length === 0 ? "none" : (rule && RULE_STRATEGY[rule]) || "fallback_retrieval";
  const keywordNote = queryLevelNotes(result.negative_constraints_checked)
    .map(parseKeywordNote)
    .find((n) => n && /keyword/i.test(n.label));
  return {
    strategy,
    matched_keywords: [],
    matched_keyword_total: keywordNote?.items.length ?? 0,
    unmatched_topic_terms: [],
    suggestions: [],
    warnings: [],
    evidence_strength: strategy === "none" ? "none" : strategy === "fallback_retrieval" ? "weak" : "unknown",
    evidence_strength_basis:
      strategy === "fallback_retrieval"
        ? "No graph keyword matched; answers come from full-text retrieval."
        : "This API version does not report match quality.",
    inferred: true,
  };
}

export const STRATEGY_LABEL: Record<RetrievalStrategy, string> = {
  exact_kg_match: "Knowledge-graph keyword match",
  fallback_retrieval: "Full-text search fallback",
  graph_pattern: "Direct graph pattern",
  none: "No match",
};

export const MATCH_LABEL: Record<MatchQuality, string> = {
  exact: "Exact keyword",
  narrower: "More specific keyword",
  partial: "Partial match",
};

export const STRENGTH_LABEL: Record<StrengthView, string> = {
  strong: "Strong",
  moderate: "Moderate",
  weak: "Weak",
  none: "None",
  unknown: "Not reported",
};

/** Filled segments of the 3-step strength meter (always shown with its text label). */
export const STRENGTH_LEVEL: Record<StrengthView, number> = {
  strong: 3,
  moderate: 2,
  weak: 1,
  none: 0,
  unknown: 0,
};

/** Fallback answers are hidden behind an explicit choice: they are not a reliable match. */
export function isUnreliable(r: RetrievalView): boolean {
  return r.strategy === "fallback_retrieval";
}

export function isWeak(r: RetrievalView): boolean {
  return r.evidence_strength === "weak";
}

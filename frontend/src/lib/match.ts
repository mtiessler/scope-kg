import type { EvidenceDocument } from "../types";
import type { RetrievalView } from "./retrieval";

/**
 * How a listed document matched the topic, derived only from the response:
 * a document matches exactly when one of its matched keywords equals the
 * topic (or is reported as an exact match in `retrieval.matched_keywords`);
 * otherwise it matched through an expanded keyword that contains the topic.
 * Documents without matched keywords (full-text fallback) are not classified.
 */
export type DocMatch = { kind: "exact" } | { kind: "expanded"; via: string[] } | { kind: "unknown" };

const norm = (s: string) => s.trim().toLowerCase().replace(/\s+/g, " ");

export function exactKeywordSet(r: RetrievalView): Set<string> {
  const set = new Set(r.matched_keywords.filter((k) => k.match === "exact").map((k) => norm(k.keyword)));
  if (r.topic) set.add(norm(r.topic));
  return set;
}

export function docMatch(doc: EvidenceDocument, exact: Set<string>): DocMatch {
  if (doc.matched_keywords.length === 0 || exact.size === 0) return { kind: "unknown" };
  if (doc.matched_keywords.some((k) => exact.has(norm(k)))) return { kind: "exact" };
  return { kind: "expanded", via: doc.matched_keywords };
}

/**
 * Exact matches among a person's listed documents, only when every listed
 * document could be classified and at least one is not exact.
 * `listedAll` is false when the API listed fewer documents than the person has.
 */
export interface ExactShare {
  exact: number;
  listed: number;
  listedAll: boolean;
  /** One expanded keyword to name as an example. */
  example: string | null;
}

export function exactShare(docs: EvidenceDocument[], total: number | null, exact: Set<string>): ExactShare | null {
  if (docs.length === 0) return null;
  const matches = docs.map((d) => docMatch(d, exact));
  if (matches.some((m) => m.kind === "unknown")) return null;
  const n = matches.filter((m) => m.kind === "exact").length;
  if (n === docs.length) return null;
  const firstExpanded = matches.find((m) => m.kind === "expanded");
  return {
    exact: n,
    listed: docs.length,
    listedAll: total === null || total <= docs.length,
    example: firstExpanded && firstExpanded.kind === "expanded" ? firstExpanded.via[0] : null,
  };
}

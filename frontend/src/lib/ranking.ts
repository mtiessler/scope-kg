import type { AnswerRanking, EvidenceDocument, FactDict, PersonEvidence, QueryResponse } from "../types";
import { yearSpan } from "./text";
import { bridgingPeople, evidenceDocumentCount, publicationPatentYears, walkFacts } from "./evidence";

/** The API's ranking entry for an answer, if it reported one aligned with this index. */
export function rankingFor(result: QueryResponse, index: number): AnswerRanking | null {
  const entry = result.ranking?.answers[index];
  return entry && entry.position === index + 1 ? entry : null;
}

/** The name to show for a person: the API's display name, else the stored label. */
export function personName(person: PersonEvidence): string {
  return person.display_name?.trim() || person.name;
}

/** Number of documents behind a person; `capped` when only the listed facts could be counted. */
export interface DocCount {
  value: number;
  capped: boolean;
}

export function personDocCount(person: PersonEvidence | undefined, fallbackFact?: FactDict): DocCount | null {
  if (person && typeof person.document_count === "number") {
    return { value: person.document_count, capped: false };
  }
  if (fallbackFact) return { value: evidenceDocumentCount(fallbackFact), capped: true };
  return null;
}

/** Expert facts behind an answer: the answer itself, or the two experts of a pair. */
export function expertFacts(answer: FactDict): FactDict[] {
  if (answer.predicate === "expert_in") return [answer];
  if (answer.predicate === "latent_collab") {
    return (answer.derivation?.supporting_facts ?? []).filter((f) => f.predicate === "expert_in");
  }
  return [];
}

/** Main ranking value of an answer, used for the relative bar in the list. */
export function primaryCount(result: QueryResponse, index: number): number | null {
  const answer = result.answers[index];
  const r = rankingFor(result, index);
  if (answer.predicate === "expert_in") {
    return personDocCount(r?.people[0], answer)?.value ?? null;
  }
  if (answer.predicate === "latent_collab") {
    if (typeof r?.combined_document_count === "number") return r.combined_document_count;
    return expertFacts(answer).reduce((sum, f) => sum + evidenceDocumentCount(f), 0);
  }
  return null;
}

export function yearRange(p: PersonEvidence | undefined): string | null {
  return p ? yearSpan(p.first_year, p.last_year) : null;
}

const fmt = new Intl.NumberFormat("en-GB");

/**
 * The one count phrase used in rows, claims and evidence:
 * "30 matching documents, 2020–2024". Full-text fallback answers say
 * "retrieved" instead of "matching", since no keyword matched.
 */
export function countPhrase(count: DocCount, years: string | null, retrieved = false): string {
  const noun = count.value === 1 ? "document" : "documents";
  const n = `${fmt.format(count.value)}${count.capped ? "+" : ""}`;
  return `${n} ${retrieved ? "retrieved" : "matching"} ${noun}${years ? `, ${years}` : ""}`;
}

/**
 * A one-line, template-specific explanation of why an answer holds its
 * position, built only from reported counts and the documented sort keys.
 */
export function positionReason(result: QueryResponse, index: number): string | null {
  const answer = result.answers[index];
  const r = rankingFor(result, index);
  const n = result.answers.length;
  const here = primaryCount(result, index);
  const prev = index > 0 ? primaryCount(result, index - 1) : null;
  const next = index < n - 1 ? primaryCount(result, index + 1) : null;
  const tied = here !== null && (here === prev || here === next);

  if (answer.predicate === "expert_in") {
    const person = r?.people[0];
    if (!person) return null;
    if (person.best_retrieval_rank != null) {
      return tied
        ? "Tied on retrieved documents; ordered by name as recorded in the graph."
        : "Ordered by the number of retrieved documents linked to this person.";
    }
    if (tied && person.keyword_hits != null) {
      return `Tied on documents; ordered by keyword matches (${person.keyword_hits}).`;
    }
    return "Ordered by the number of matching documents.";
  }
  if (answer.predicate === "latent_collab") {
    if (!r) return null;
    return tied && r.min_document_count != null
      ? `Tied on combined documents; ordered by the smaller count (${r.min_document_count}).`
      : "Ordered by the combined documents of both people.";
  }
  if (answer.predicate === "influences") {
    const years = r?.patent?.year ?? publicationPatentYears(answer)?.[1];
    return years ? `Ordered by patent year (${years}), most recent first.` : null;
  }
  return null;
}

/** Tech-transfer view model: from the ranking report, else from the derivation facts. */
export interface PatentLink {
  publication: EvidenceDocument;
  patent: EvidenceDocument;
  people: string[];
  gap: number | null;
}

export function patentLink(result: QueryResponse, index: number): PatentLink | null {
  const answer = result.answers[index];
  if (answer.predicate !== "influences") return null;
  const r = rankingFor(result, index);
  const years = publicationPatentYears(answer);
  const pubYear = r?.publication?.year ?? (years ? Number(years[0]) : null);
  const patYear = r?.patent?.year ?? (years ? Number(years[1]) : null);
  const people = r?.people.map(personName) ?? bridgingPeople(answer);
  return {
    publication: r?.publication ?? {
      id: "",
      type: "publication",
      title: String(answer.args[0]),
      year: pubYear,
      matched_keywords: [],
    },
    patent: r?.patent ?? {
      id: "",
      type: "patent",
      title: String(answer.args[1]),
      year: patYear,
      matched_keywords: [],
    },
    people,
    gap: r?.years_between ?? (pubYear != null && patYear != null ? patYear - pubYear : null),
  };
}

/**
 * Documents listed for a person: the API's records (with year and DOI) when
 * reported, otherwise titles recovered from the supporting facts.
 */
export function documentsFor(person: PersonEvidence | undefined, expertFact: FactDict | undefined): EvidenceDocument[] {
  if (person && person.documents.length > 0) return person.documents;
  if (!expertFact) return [];
  const docs: EvidenceDocument[] = [];
  walkFacts(expertFact, (f) => {
    if (f.predicate === "kg_topic_evidence" || f.predicate === "retrieved_relevant_doc") {
      docs.push({
        id: "",
        type: "document",
        title: String(f.args[1]),
        source: f.source ?? null,
        matched_keywords: f.args[2] ? String(f.args[2]).split(", ") : [],
      });
    }
  });
  return docs;
}

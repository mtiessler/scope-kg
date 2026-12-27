import type {
  CheckedConstraint,
  FactDict,
  ParsedRule,
  PathStep,
  RuleLiteral,
  SourceCount,
} from "../types";

/* ------------------------------------------------------------------ */
/* Rule parsing                                                        */
/* ------------------------------------------------------------------ */

/** Splits on `sep` only at parenthesis depth 0. */
function splitTopLevel(text: string, sep = ","): string[] {
  const parts: string[] = [];
  let depth = 0;
  let current = "";
  for (const ch of text) {
    if (ch === "(") depth += 1;
    if (ch === ")") depth = Math.max(0, depth - 1);
    if (ch === sep && depth === 0) {
      parts.push(current.trim());
      current = "";
    } else {
      current += ch;
    }
  }
  if (current.trim()) parts.push(current.trim());
  return parts;
}

function atomArgs(atom: string): string[] {
  const open = atom.indexOf("(");
  const close = atom.lastIndexOf(")");
  if (open < 0 || close < open) return [];
  return splitTopLevel(atom.slice(open + 1, close));
}

/** Normalises spacing so `pred(A,B)` reads as `pred(A, B)`. */
function tidyAtom(atom: string): string {
  const open = atom.indexOf("(");
  if (open < 0) return atom.trim();
  return `${atom.slice(0, open).trim()}(${atomArgs(atom).join(", ")})`;
}

export function parseRule(ruleText: string): ParsedRule | null {
  const [head, body] = ruleText.split(":-");
  if (!head || body === undefined) return null;
  const literals: RuleLiteral[] = splitTopLevel(body).map((raw) => {
    const negated = /^NOT\s+/i.test(raw);
    const text = raw.replace(/^NOT\s+/i, "");
    const isComparison = /(>=|<=|!=|<|>|=)/.test(text.replace(/\([^)]*\)/g, ""));
    return {
      text: isComparison ? text.replace(/\s*(>=|<=|!=|<|>)\s*/g, " $1 ") : tidyAtom(text),
      negated,
      kind: isComparison ? "comparison" : "atom",
    };
  });
  return { head: tidyAtom(head), headVars: atomArgs(head), body: literals };
}

/** Pairs the rule's head variables with the concrete values of a derived fact. */
export function ruleBindings(rule: ParsedRule, fact: FactDict): [string, string][] {
  if (rule.headVars.length !== fact.args.length) return [];
  return rule.headVars.map((v, i) => [v, String(fact.args[i])]);
}

function minimumCount(ruleText: string): string | undefined {
  return ruleText.match(/count\([^)]*\)\s*>=\s*(\d+)/)?.[1];
}

/** One-sentence reading of the rules the pipeline can emit. */
export function ruleGloss(ruleName: string, ruleText: string): string | undefined {
  const n = minimumCount(ruleText);
  const docs = n === "1" ? "1 document" : `${n ?? "several"} documents`;
  switch (ruleName) {
    case "kg_keyword_expert":
      return `A person counts as an expert when at least ${docs} they authored or took part in carry a knowledge-graph keyword that matches the topic.`;
    case "retrieval_expert":
      return `Fallback used when keyword matching finds too few people: a person counts as an expert when at least ${docs} retrieved for the question are linked to them.`;
    case "kg_keyword_latent_collab":
    case "retrieval_latent_collab":
      return "Two people form a latent collaboration when both are experts on the topic and no co-authored publication links them.";
    case "retrieval_influences":
      return "A publication is linked to a patent when one of its authors is an inventor of that patent and the publication appeared first.";
    default:
      return undefined;
  }
}

/* ------------------------------------------------------------------ */
/* Answer interpretation                                               */
/* ------------------------------------------------------------------ */

/** The entities an answer is about (people, or publication and patent). */
export function answerEntities(answer: FactDict): string[] {
  const args = answer.args.map(String);
  switch (answer.predicate) {
    case "expert_in":
      return args.slice(0, 1);
    case "latent_collab":
      return args.slice(0, 2);
    case "influences":
      return args.slice(0, 2);
    default:
      return args;
  }
}

export function walkFacts(fact: FactDict, visit: (f: FactDict) => void): void {
  visit(fact);
  fact.derivation?.supporting_facts.forEach((sf) => walkFacts(sf, visit));
}

export function baseFacts(fact: FactDict): FactDict[] {
  const out: FactDict[] = [];
  walkFacts(fact, (f) => {
    if (f.is_base) out.push(f);
  });
  return out;
}

/** People who connect a publication to a patent (from `authored` and `invented` facts). */
export function bridgingPeople(answer: FactDict): string[] {
  const authors = new Set<string>();
  const inventors = new Set<string>();
  walkFacts(answer, (f) => {
    if (f.predicate === "authored") authors.add(String(f.args[0]));
    if (f.predicate === "invented") inventors.add(String(f.args[0]));
  });
  return [...authors].filter((p) => inventors.has(p));
}

export function publicationPatentYears(answer: FactDict): [string, string] | null {
  let years: [string, string] | null = null;
  walkFacts(answer, (f) => {
    if (f.predicate === "publication_before_patent" && f.args.length >= 4) {
      years = [String(f.args[2]), String(f.args[3])];
    }
  });
  return years;
}

/** Number of distinct evidence documents behind an expert (or each expert in a pair). */
export function evidenceDocumentCount(fact: FactDict): number {
  const docs = new Set<string>();
  walkFacts(fact, (f) => {
    if (f.predicate === "kg_topic_evidence" || f.predicate === "retrieved_relevant_doc") {
      docs.add(`${f.args[0]}|${f.args[1]}`);
    }
  });
  return docs.size;
}

/* ------------------------------------------------------------------ */
/* Provenance                                                          */
/* ------------------------------------------------------------------ */

/** Counts base facts per source system. Facts without a source are computed values. */
export function sourcesForFact(fact: FactDict): SourceCount[] {
  const counts = new Map<string, number>();
  for (const f of baseFacts(fact)) {
    const key = f.source ?? "";
    counts.set(key, (counts.get(key) ?? 0) + 1);
  }
  return [...counts.entries()]
    .map(([source, count]) => ({ source, count }))
    .sort((a, b) => (a.source === "" ? 1 : b.source === "" ? -1 : b.count - a.count));
}

/* ------------------------------------------------------------------ */
/* Supporting paths                                                    */
/* ------------------------------------------------------------------ */

export function parsePath(path: string): PathStep[] {
  const pieces = path.split(/\s-\[([^\]]+)\]->\s/);
  const steps: PathStep[] = [];
  for (let i = 0; i < pieces.length; i += 2) {
    steps.push({ node: pieces[i].trim(), relation: pieces[i + 1] });
  }
  return steps;
}

/** Paths are returned per query; this keeps the ones that touch this answer's entities. */
export function pathsForAnswer(paths: string[], answer: FactDict): string[] {
  const entities = new Set(answerEntities(answer));
  return paths.filter((p) => parsePath(p).some((step) => entities.has(step.node)));
}

/* ------------------------------------------------------------------ */
/* Negative constraints                                                */
/* ------------------------------------------------------------------ */

const NEGATED = /^NOT\s+([a-z_]+)\((.*)\)$/i;

function describeNegation(predicate: string, args: string[]): string {
  if ((predicate === "coauthor" || predicate === "co_authored") && args.length >= 2) {
    return `No co-authored publication found between ${args[0]} and ${args[1]}.`;
  }
  return `Checked and absent: ${predicate}(${args.join(", ")}).`;
}

/** Negative constraints that mention this answer's entities. */
export function constraintsForAnswer(constraints: string[], answer: FactDict): CheckedConstraint[] {
  const entities = answerEntities(answer);
  return constraints.flatMap((raw) => {
    const m = raw.trim().match(NEGATED);
    if (!m) return [];
    const args = splitTopLevel(m[2]);
    const relevant = entities.length > 0 && entities.every((e) => args.includes(e));
    return relevant ? [{ raw: raw.trim(), summary: describeNegation(m[1], args) }] : [];
  });
}

/** Entries in `negative_constraints_checked` that describe the query, not a single answer. */
export function queryLevelNotes(constraints: string[]): string[] {
  return constraints.filter((c) => !NEGATED.test(c.trim()));
}

/** Splits "Matched KG keywords: a, b, c" into its parts, if it has that shape. */
export function parseKeywordNote(note: string): { label: string; items: string[] } | null {
  const idx = note.indexOf(":");
  if (idx < 0) return null;
  const items = note
    .slice(idx + 1)
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
  return items.length ? { label: note.slice(0, idx).trim(), items } : null;
}

export function ruleHasNegation(ruleText: string): boolean {
  return /\bNOT\s+/i.test(ruleText);
}

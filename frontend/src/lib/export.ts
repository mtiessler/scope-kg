import type { EvidenceDocument, FactDict, QueryRun } from "../types";
import { baseFacts, constraintsForAnswer, pathsForAnswer } from "./evidence";
import { patentLink, personName, rankingFor } from "./ranking";
import { retrievalFor, STRATEGY_LABEL, STRENGTH_LABEL } from "./retrieval";
import { sourceLabel } from "./sources";
import { describeInput, scopeLabel } from "./templates";

/** DOI resolver link, only for strings that look like a DOI. */
export function doiUrl(doi: string | null | undefined): string | null {
  if (!doi) return null;
  const clean = doi.trim().replace(/^https?:\/\/(dx\.)?doi\.org\//i, "");
  return /^10\.\d{4,9}\/\S+$/.test(clean) ? `https://doi.org/${clean}` : null;
}

/** A plain reference from the fields the API has: title, year, DOI. Not a full citation. */
export function documentReference(doc: EvidenceDocument): string {
  const parts = [doc.title.trim().replace(/\.$/, "")];
  const meta: string[] = [];
  if (doc.year) meta.push(String(doc.year));
  if (doc.patent_number) meta.push(`Patent ${doc.patent_number}`);
  let text = `${parts[0]}${meta.length ? ` (${meta.join(", ")})` : ""}.`;
  const url = doiUrl(doc.doi);
  if (url) text += ` ${url}`;
  return text;
}

function answerTitle(answer: FactDict): string {
  const a = answer.args.map(String);
  if (answer.predicate === "latent_collab") return `${a[0]} and ${a[1]}`;
  if (answer.predicate === "influences") return `${a[0]} → ${a[1]}`;
  return a[0] ?? answer.fact;
}

/** Plain-text summary of one answer, for “Copy answer”. */
export function answerText(run: QueryRun, index: number): string {
  const { result, input } = run;
  const answer = result.answers[index];
  const r = rankingFor(result, index);
  const retrieval = retrievalFor(result);
  const docWord = retrieval.strategy === "fallback_retrieval" ? "retrieved" : "matching";
  const lines = [
    `${describeInput(input)} (${scopeLabel(input)}): answer ${index + 1} of ${result.answers.length}`,
    answerTitle(answer),
    `Match: ${STRATEGY_LABEL[retrieval.strategy]}; evidence strength: ${STRENGTH_LABEL[retrieval.evidence_strength]}`,
  ];
  if (answer.predicate === "influences") {
    const link = patentLink(result, index);
    if (link) {
      lines.push(`Publication: ${documentReference(link.publication)}`);
      lines.push(`Patent: ${documentReference(link.patent)}`);
      if (link.people.length) lines.push(`Author and inventor: ${link.people.join(", ")}`);
    }
  } else {
    for (const p of r?.people ?? []) {
      lines.push(`${personName(p)}: ${p.document_count ?? "?"} ${docWord} documents`);
      for (const d of p.documents) lines.push(`  - ${documentReference(d)}`);
    }
  }
  for (const c of constraintsForAnswer(result.negative_constraints_checked, answer)) {
    lines.push(`Checked: ${c.summary}`);
  }
  lines.push(`Rule: ${answer.derivation?.rule_name ?? "base fact"}`);
  lines.push(`Link: ${window.location.href}`);
  return lines.join("\n");
}

/** Structured evidence for one answer or the whole run. Real fields only. */
export function evidenceJson(run: QueryRun, indices?: number[]): string {
  const { result, input } = run;
  const pick = indices ?? result.answers.map((_, i) => i);
  return JSON.stringify(
    {
      query: { ...input, scope: scopeLabel(input), question: result.question },
      exported_at: new Date().toISOString(),
      retrieval: result.retrieval ?? null,
      ranking_criteria: result.ranking?.criteria ?? null,
      answers: pick.map((i) => ({
        position: i + 1,
        fact: result.answers[i],
        ranking: rankingFor(result, i),
        negative_constraints: constraintsForAnswer(result.negative_constraints_checked, result.answers[i]).map(
          (c) => c.raw,
        ),
        supporting_paths: pathsForAnswer(result.supporting_paths, result.answers[i]),
      })),
      provenance: result.provenance,
    },
    null,
    2,
  );
}

export function evidenceMarkdown(run: QueryRun, indices?: number[]): string {
  const { result, input } = run;
  const retrieval = retrievalFor(result);
  const docWord = retrieval.strategy === "fallback_retrieval" ? "retrieved" : "matching";
  const pick = indices ?? result.answers.map((_, i) => i);
  const out: string[] = [
    `# ${describeInput(input)}`,
    "",
    `- Scope: ${scopeLabel(input)}`,
    `- Match: ${STRATEGY_LABEL[retrieval.strategy]}`,
    `- Evidence strength: ${STRENGTH_LABEL[retrieval.evidence_strength]} (${retrieval.evidence_strength_basis})`,
  ];
  if (retrieval.matched_keywords.length) {
    out.push(`- Matched graph keywords: ${retrieval.matched_keywords.slice(0, 10).map((k) => k.keyword).join(", ")}`);
  }
  for (const w of retrieval.warnings) out.push(`- Caveat: ${w.message}`);
  if (result.ranking) out.push(`- Ranked by: ${result.ranking.criteria.join("; ")}`);
  out.push(`- Link: ${window.location.href}`, "");

  for (const i of pick) {
    const answer = result.answers[i];
    const r = rankingFor(result, i);
    out.push(`## ${i + 1}. ${answerTitle(answer)}`, "");
    if (answer.predicate === "influences") {
      const link = patentLink(result, i);
      if (link) {
        out.push(`- Publication: ${documentReference(link.publication)}`);
        out.push(`- Patent: ${documentReference(link.patent)}`);
        if (link.people.length) out.push(`- Author and inventor: ${link.people.join(", ")}`);
      }
    }
    for (const p of r?.people ?? []) {
      if (answer.predicate === "influences") break;
      out.push(`- ${personName(p)}: ${p.document_count ?? "?"} ${docWord} documents`);
      for (const d of p.documents) out.push(`  - ${documentReference(d)}`);
    }
    for (const c of constraintsForAnswer(result.negative_constraints_checked, answer)) {
      out.push(`- Checked: ${c.summary}`);
    }
    const sources = [...new Set(baseFacts(answer).map((f) => (f.source ? sourceLabel(f.source) : "Computed")))];
    out.push(`- Sources: ${sources.join(", ")}`);
    if (answer.derivation) out.push(`- Rule: \`${answer.derivation.rule_text}\``);
    out.push("");
  }
  return out.join("\n");
}

export function download(filename: string, content: string, mime: string): void {
  const url = URL.createObjectURL(new Blob([content], { type: `${mime};charset=utf-8` }));
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.append(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.append(area);
    area.select();
    const ok = document.execCommand("copy");
    area.remove();
    return ok;
  }
}

export function fileStem(run: QueryRun): string {
  const base = [run.input.template, run.input.topic, run.input.unit].filter(Boolean).join("-");
  return `scope-${base.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 60)}`;
}

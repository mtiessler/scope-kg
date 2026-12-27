import { INSTITUTION } from "../../lib/institution";
import { useMemo, useState, type ReactNode } from "react";
import {
  ArrowLeftIcon,
  BookmarkSimpleIcon,
  CaretLeftIcon,
  CaretRightIcon,
  CertificateIcon,
  DownloadSimpleIcon,
  FilesIcon,
  FileTextIcon,
  LinkBreakIcon,
  TreeViewIcon,
  UserIcon,
  WarningIcon,
  XIcon,
  type Icon,
} from "@phosphor-icons/react";
import { baseFacts, constraintsForAnswer, pathsForAnswer, ruleHasNegation, sourcesForFact } from "../../lib/evidence";
import { answerText, download, evidenceJson, fileStem } from "../../lib/export";
import { exactKeywordSet, exactShare, type ExactShare } from "../../lib/match";
import {
  countPhrase,
  documentsFor,
  expertFacts,
  patentLink,
  personDocCount,
  personName,
  positionReason,
  rankingFor,
  yearRange,
  type DocCount,
} from "../../lib/ranking";
import { retrievalFor, type RetrievalView } from "../../lib/retrieval";
import { sourceLabel } from "../../lib/sources";
import { andList } from "../../lib/text";
import type { EvidenceDocument, QueryRun } from "../../types";
import { CopyButton, IconButton, StrengthBadge } from "../ui";
import ConstraintList from "./ConstraintList";
import DerivationTree from "./DerivationTree";
import DocumentList, { DocumentActions, DocumentTitle } from "./DocumentList";
import { KeywordLookup } from "./keywordLookup";
import PathList from "./PathList";
import RuleBlock from "./RuleBlock";

interface Props {
  run: QueryRun;
  index: number;
  onNavigate: (index: number) => void;
  onClose?: () => void;
  shortlisted: boolean;
  onToggleShortlist: () => void;
  /** Id for the answer title, used as the dialog's accessible name. */
  titleId: string;
}

/**
 * Evidence for one answer in three tiers:
 * 1. the claim (one heading), 2. the evidence that carries it, drawn per
 * question type, 3. provenance and the audit trail, collapsed.
 * Answer actions live in the sticky toolbar. Match type and evidence strength
 * are stated in the retrieval panel above the list; the drawer (below 1280px,
 * where that panel is out of view) repeats only the strength under the claim.
 */
export default function EvidencePanel({
  run,
  index,
  onNavigate,
  onClose,
  shortlisted,
  onToggleShortlist,
  titleId,
}: Props) {
  const { result } = run;
  const total = result.answers.length;
  const retrieval = retrievalFor(result);
  const position = (
    <>
      Answer {index + 1} of {total}
    </>
  );

  return (
    <article className="flex flex-col" aria-labelledby={titleId}>
      <div className="sticky top-0 z-10 flex items-center justify-between gap-2 border-b border-line bg-surface px-2 py-1 pt-[max(0.25rem,env(safe-area-inset-top))] sm:px-4">
        <div className="flex min-w-0 items-center gap-1">
          {onClose && (
            <button
              type="button"
              onClick={onClose}
              className="inline-flex min-h-11 items-center gap-1.5 whitespace-nowrap rounded-md px-2 text-[14px] font-medium text-accent-fg hover:bg-accent-soft md:hidden"
            >
              <ArrowLeftIcon aria-hidden="true" size={16} />
              Results
            </button>
          )}
          <span className={`num whitespace-nowrap px-2 text-[14px] text-fg-3 ${onClose ? "max-sm:hidden" : ""}`}>{position}</span>
        </div>
        <div className="flex items-center">
          <CopyButton variant="icon" text={() => answerText(run, index)} label="Copy answer" done="Answer copied" />
          <IconButton
            label="Export evidence as JSON"
            onClick={() =>
              download(`${fileStem(run)}-answer-${index + 1}.json`, evidenceJson(run, [index]), "application/json")
            }
          >
            <DownloadSimpleIcon aria-hidden="true" size={18} />
          </IconButton>
          <span aria-hidden="true" className="mx-1 h-5 w-px bg-line" />
          <IconButton label="Previous answer" disabled={index === 0} onClick={() => onNavigate(index - 1)}>
            <CaretLeftIcon aria-hidden="true" size={18} />
          </IconButton>
          {onClose && (
            // On phones the position sits between the arrows, so the arrows read as "previous / next answer".
            <span className="num whitespace-nowrap text-[13px] text-fg-3 sm:hidden">
              {index + 1} of {total}
            </span>
          )}
          <IconButton label="Next answer" disabled={index >= total - 1} onClick={() => onNavigate(index + 1)}>
            <CaretRightIcon aria-hidden="true" size={18} />
          </IconButton>
          <IconButton
            label={shortlisted ? "Remove from shortlist" : "Add to shortlist"}
            pressed={shortlisted}
            onClick={onToggleShortlist}
          >
            <BookmarkSimpleIcon aria-hidden="true" size={18} weight={shortlisted ? "fill" : "regular"} />
          </IconButton>
          {onClose && (
            <span className="hidden md:inline-flex">
              <IconButton label="Close evidence" onClick={onClose}>
                <XIcon aria-hidden="true" size={18} />
              </IconButton>
            </span>
          )}
        </div>
      </div>

      <div className="flex flex-col gap-8 px-4 pb-[max(0.5rem,env(safe-area-inset-bottom))] pt-5 sm:px-6">
        <Claim run={run} index={index} titleId={titleId} />
        {onClose && (
          <p className="-mt-5 text-[13px] text-fg-3">
            <StrengthBadge strength={retrieval.evidence_strength} />
          </p>
        )}
        <Evidence run={run} index={index} />
        <Derivation run={run} index={index} />
      </div>
    </article>
  );
}

/* ------------------------------------------------------------------ */
/* Tier 1: the claim                                                   */
/* ------------------------------------------------------------------ */

/** "1 of 4 documents match “history” exactly; the others through longer keywords such as “loading history”." */
function shareSentence(share: ExactShare, topic: string): ReactNode {
  const docs = share.listedAll ? "documents" : "listed documents";
  const via = share.example ? (
    <>
      {" "}
      through longer keywords such as <Strong>“{share.example}”</Strong>
    </>
  ) : (
    " through longer keywords"
  );
  if (share.exact === 0) {
    return (
      <>
        None of the {share.listed} {docs} match <Strong>“{topic}”</Strong> exactly; they match{via}.
      </>
    );
  }
  return (
    <>
      <Strong>
        {share.exact} of {share.listed}
      </Strong>{" "}
      {docs} match <Strong>“{topic}”</Strong> exactly; the others{via}.
    </>
  );
}

/** Where the missing co-authorship was checked, as the end of a sentence. */
function coauthorClause(r: RetrievalView): string {
  if (r.coauthorship_check === "whole_graph") return "have never published together";
  if (r.coauthorship_check === "retrieved_documents") return "have no co-authored publication among the retrieved documents";
  return "have no co-authored publication in the graph data checked";
}

function Claim({ run, index, titleId }: { run: QueryRun; index: number; titleId: string }) {
  const { result } = run;
  const answer = result.answers[index];
  const r = rankingFor(result, index);
  const retrieval = retrievalFor(result);
  const args = answer.args.map(String);
  const fallback = retrieval.strategy === "fallback_retrieval";
  const exact = exactKeywordSet(retrieval);
  // The list states the ranking rule once; here only a tie needs explaining.
  const full = positionReason(result, index);
  const tie = full && full.startsWith("Tied") ? full : null;
  let title: ReactNode = answer.fact;
  let line: ReactNode = null;
  let note: ReactNode = null;

  if (answer.predicate === "expert_in") {
    const person = r?.people[0];
    const docs = personDocCount(person, answer);
    const topic = args[1];
    title = args[0];
    if (fallback) {
      line = (
        <>
          Full-text search for <Strong>“{topic}”</Strong> found{" "}
          {docs ? <Strong>{countPhrase(docs, yearRange(person), true)}</Strong> : "documents"} linked to this person. No graph
          keyword confirms this person as an expert.
        </>
      );
    } else {
      line = (
        <>
          Expert on <Strong>“{topic}”</Strong>
          {docs && (
            <>
              {" "}
              with <Strong>{countPhrase(docs, yearRange(person))}</Strong>
            </>
          )}
          .
        </>
      );
      const share = exactShare(documentsFor(person, answer), docs?.value ?? null, exact);
      if (share) note = shareSentence(share, topic);
    }
  } else if (answer.predicate === "latent_collab") {
    const topic = args[2];
    title = `${args[0]} and ${args[1]}`;
    line = fallback ? (
      <>
        Full-text search matched both to <Strong>“{topic}”</Strong>; neither is confirmed as an expert by graph keywords. They{" "}
        {coauthorClause(retrieval)}
        {retrieval.coauthorship_check === "retrieved_documents" ? ", but may have published together elsewhere" : ""}.
      </>
    ) : (
      <>
        Both are experts on <Strong>“{topic}”</Strong> and {coauthorClause(retrieval)}.
      </>
    );
  } else if (answer.predicate === "influences") {
    const link = patentLink(result, index);
    const py = link?.publication.year;
    const ty = link?.patent.year;
    title = py != null && ty != null ? `A ${py} publication preceded a ${ty} patent` : "A publication preceded a patent";
  }

  return (
    <header className="flex flex-col gap-1.5">
      <h3 id={titleId} tabIndex={-1} className="break-words text-[18px] font-semibold leading-snug text-fg outline-none">
        {title}
      </h3>
      {line && <p className="text-[15px] leading-relaxed text-fg-2">{line}</p>}
      {note && <p className="text-[14px] leading-relaxed text-fg-2">{note}</p>}
      {tie && <p className="text-[13px] text-fg-3">{tie}</p>}
    </header>
  );
}

/* ------------------------------------------------------------------ */
/* Tier 2: the evidence                                                */
/* ------------------------------------------------------------------ */

function Evidence({ run, index }: { run: QueryRun; index: number }) {
  const { result } = run;
  const answer = result.answers[index];
  const r = rankingFor(result, index);
  const retrieval = retrievalFor(result);
  const fallback = retrieval.strategy === "fallback_retrieval";
  const exact = exactKeywordSet(retrieval);

  if (answer.predicate === "influences") {
    const link = patentLink(result, index);
    if (!link) return null;
    const person = link.people.length > 0 ? andList(link.people) : `A ${INSTITUTION} researcher`;
    return (
      <section aria-labelledby={`evidence-${index}`} className="flex flex-col gap-4">
        <TierHeading id={`evidence-${index}`}>Evidence chain</TierHeading>
        <ol className="flex flex-col">
          <ChainStep icon={FileTextIcon} label={link.publication.year ? `${link.publication.year} publication` : "Publication"}>
            <ChainDocument doc={link.publication} />
          </ChainStep>
          <ChainStep icon={UserIcon} label={link.people.length > 1 ? "Authors and inventors" : "Author and inventor"}>
            <p className="text-[15px] font-medium leading-snug text-fg">{person}</p>
            <p className="text-[13px] text-fg-3">Wrote the publication and is named on the patent</p>
          </ChainStep>
          <ChainStep
            icon={CertificateIcon}
            label={
              link.patent.year
                ? `${link.patent.year} patent${link.gap != null ? `, ${link.gap} ${link.gap === 1 ? "year" : "years"} later` : ""}`
                : "Patent"
            }
            last
          >
            <ChainDocument doc={link.patent} />
            {link.patent.patent_number && (
              <p className="text-[13px] text-fg-3">
                Patent number{" "}
                <code className="font-mono text-fg-2" translate="no">
                  {link.patent.patent_number}
                </code>
              </p>
            )}
          </ChainStep>
        </ol>
        <p className="text-[13px] leading-relaxed text-fg-2">
          The graph records no citation between the two; the link rests on the shared person and the order of years.
        </p>
      </section>
    );
  }

  const experts = expertFacts(answer);
  const people = experts.map((fact, k) => {
    const person = r?.people[k];
    return { fact, person, name: person ? personName(person) : String(fact.args[0]) };
  });
  if (people.length === 0) {
    return <p className="text-[14px] text-fg-3">This answer type has no document list. See how it was derived below.</p>;
  }
  const headingId = `evidence-${index}`;

  if (people.length === 1) {
    const { fact, person } = people[0];
    return (
      <section aria-labelledby={headingId} className="flex flex-col gap-2">
        <TierHeading id={headingId}>{fallback ? "Retrieved documents" : "Matching documents"}</TierHeading>
        <DocumentList docs={documentsFor(person, fact)} exact={exact} total={personDocCount(person, fact)?.value ?? null} />
      </section>
    );
  }

  // Latent collaboration: the pair and the missing link first, then each person's documents.
  const scope = retrieval.coauthorship_check;
  const [a, b] = people;
  const topic = String(answer.args[2] ?? "");
  return (
    <section aria-labelledby={headingId} className="flex flex-col gap-4">
      <TierHeading id={headingId}>Evidence</TierHeading>
      <ol className="flex flex-col">
        <ChainStep icon={UserIcon} dashed>
          <PersonLine
            name={a.name}
            count={personDocCount(a.person, a.fact)}
            years={yearRange(a.person)}
            retrieved={fallback}
            share={fallback ? null : exactShare(documentsFor(a.person, a.fact), a.person?.document_count ?? null, exact)}
            topic={topic}
          />
        </ChainStep>
        <li className="grid grid-cols-[32px_minmax(0,1fr)] gap-x-3">
          <div className="flex justify-center">
            <span aria-hidden="true" className="w-px border-l border-dashed border-line-strong" />
          </div>
          <p className="flex items-center gap-2 py-1 pb-5 text-[14px] text-fg-2">
            <LinkBreakIcon aria-hidden="true" size={16} className="shrink-0 text-fg-3" />
            No co-authored publication
            {scope === "whole_graph" ? " anywhere in the graph" : scope === "retrieved_documents" ? " among the retrieved documents" : ""}
          </p>
        </li>
        <ChainStep icon={UserIcon} last>
          <PersonLine
            name={b.name}
            count={personDocCount(b.person, b.fact)}
            years={yearRange(b.person)}
            retrieved={fallback}
            share={fallback ? null : exactShare(documentsFor(b.person, b.fact), b.person?.document_count ?? null, exact)}
            topic={topic}
          />
        </ChainStep>
      </ol>
      <div className="mt-2 flex flex-col gap-6">
        {people.map(({ fact, person, name }, k) => (
          <div key={k} className="flex flex-col gap-0.5">
            <h5 className="text-[14px] font-semibold text-fg">Documents by {name}</h5>
            <DocumentList docs={documentsFor(person, fact)} exact={exact} total={personDocCount(person, fact)?.value ?? null} />
          </div>
        ))}
      </div>
    </section>
  );
}

function PersonLine({
  name,
  count,
  years,
  retrieved,
  share,
  topic,
}: {
  name: string;
  count: DocCount | null;
  years: string | null;
  retrieved: boolean;
  share: ExactShare | null;
  topic: string;
}) {
  return (
    <>
      <p className="text-[15px] font-medium leading-snug text-fg">{name}</p>
      {count && <p className="num text-[13px] text-fg-3">{countPhrase(count, years, retrieved)}</p>}
      {share && (
        <p className="text-[13px] text-fg-3">
          {share.exact === 0 ? "None" : share.exact} of {share.listed} {share.listedAll ? "documents" : "listed documents"} match “
          {topic}” exactly
        </p>
      )}
    </>
  );
}

function TierHeading({ id, children }: { id: string; children: ReactNode }) {
  return (
    <h4 id={id} className="flex items-center gap-2 text-[15px] font-semibold text-fg">
      <FilesIcon aria-hidden="true" size={16} className="shrink-0 text-fg-3" />
      {children}
    </h4>
  );
}

/** One node of a vertical chain: a marker on a rail, a small label, then content. */
function ChainStep({
  icon: StepIcon,
  label,
  last = false,
  dashed = false,
  children,
}: {
  icon: Icon;
  label?: string;
  last?: boolean;
  /** A dashed rail marks a link that is absent rather than recorded. */
  dashed?: boolean;
  children: ReactNode;
}) {
  return (
    <li className="grid grid-cols-[32px_minmax(0,1fr)] gap-x-3">
      <div className="flex flex-col items-center">
        <span className="grid size-8 shrink-0 place-items-center rounded-full border border-line-strong bg-surface text-fg-2">
          <StepIcon aria-hidden="true" size={16} />
        </span>
        {!last && (
          <span
            aria-hidden="true"
            className={`w-px flex-1 ${dashed ? "border-l border-dashed border-line-strong" : "bg-line-strong"}`}
          />
        )}
      </div>
      <div className={`flex min-w-0 flex-col gap-1 pt-1.5 ${last ? "" : dashed ? "pb-2" : "pb-6"}`}>
        {label && <p className="num text-[13px] text-fg-3">{label}</p>}
        {children}
      </div>
    </li>
  );
}

function ChainDocument({ doc }: { doc: EvidenceDocument }) {
  return (
    <div className="flex items-start gap-2">
      <DocumentTitle title={doc.title} className="min-w-0 flex-1 break-words text-[15px] font-medium leading-snug text-fg" />
      <DocumentActions doc={doc} />
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Tier 3: provenance and audit trail                                  */
/* ------------------------------------------------------------------ */

/**
 * Opening the derivation can make the sticky evidence panel taller than the
 * viewport, which switches it to stick by its bottom edge (see useStickyTop)
 * and would carry the summary out of view. Scroll the page so the summary
 * stays where the reader clicked it, near the top.
 */
function keepSummaryInView(e: React.SyntheticEvent<HTMLDetailsElement>) {
  const details = e.currentTarget;
  if (!details.open) return;
  const panel = details.closest<HTMLElement>("[data-sticky-panel]");
  const summary = details.querySelector("summary");
  if (!panel || !summary || !panel.parentElement) return;
  // Two frames: the panel's new sticky offset is applied after its resize is observed.
  window.requestAnimationFrame(() =>
    window.requestAnimationFrame(() => {
      const rect = summary.getBoundingClientRect();
      if (rect.top >= 0 && rect.bottom <= window.innerHeight - 160) return;
      const panelTop = panel.parentElement!.getBoundingClientRect().top + window.scrollY;
      window.scrollTo({ top: panelTop + summary.offsetTop - 16 });
    }),
  );
}

/**
 * A flat disclosure: a divider and a summary row, then sections separated by
 * dividers. No card around it, so the fact and path rows inside are the only
 * bordered elements.
 */
function Derivation({ run, index }: { run: QueryRun; index: number }) {
  const { result } = run;
  const answer = result.answers[index];
  const derivation = answer.derivation;
  const facts = baseFacts(answer);
  const paths = pathsForAnswer(result.supporting_paths, answer);
  const retrieval = retrievalFor(result);
  const constraints = constraintsForAnswer(result.negative_constraints_checked, answer);
  const sources = sourcesForFact(answer).map(({ source }) => (source ? sourceLabel(source) : "record metadata"));
  const warnings = retrieval.warnings
    .filter((w) => w.code !== "coauthorship_checked_locally" || answer.predicate === "latent_collab")
    .map((w) => w.message);
  const negates = derivation ? ruleHasNegation(derivation.rule_text) : false;
  const ranking = rankingFor(result, index);
  const keywords = useMemo(() => {
    const map = new Map<string, string[]>();
    for (const p of ranking?.people ?? []) for (const d of p.documents) map.set(d.title, d.matched_keywords);
    return map;
  }, [ranking]);

  return (
    <details className="group -mx-4 border-t border-line sm:-mx-6" onToggle={keepSummaryInView}>
      <summary className="flex min-h-12 cursor-pointer select-none items-center gap-2 px-4 py-3 text-[15px] font-semibold text-fg hover:bg-subtle sm:px-6">
        <CaretRightIcon aria-hidden="true" size={14} className="shrink-0 text-fg-3 transition-transform group-open:rotate-90" />
        <TreeViewIcon aria-hidden="true" size={16} className="shrink-0 text-fg-3" />
        How this was derived
        <span className="num ml-auto text-[13px] font-normal text-fg-3">
          {facts.length} base {facts.length === 1 ? "fact" : "facts"}, {paths.length} {paths.length === 1 ? "path" : "paths"}
        </span>
      </summary>
      <KeywordLookup.Provider value={keywords}>
        <div className="flex flex-col divide-y divide-line px-4 sm:px-6 [&>*]:py-5 [&>*:first-child]:pt-2">
          {(sources.length > 0 || warnings.length > 0) && (
            <div className="flex flex-col gap-3">
              {sources.length > 0 && <p className="text-[14px] text-fg-2">From {andList([...new Set(sources)])}.</p>}
              {warnings.length > 0 && (
                <ul className="flex flex-col gap-2">
                  {warnings.map((n) => (
                    <li key={n} className="flex gap-2.5 text-[14px] text-fg">
                      <WarningIcon aria-hidden="true" size={16} className="mt-[3px] shrink-0 text-warn" />
                      {n}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}

          {(constraints.length > 0 || negates) && (
            <AuditBlock title="Negative conditions" top>
              <ConstraintList constraints={constraints} ruleNegates={negates} />
            </AuditBlock>
          )}

          <section aria-labelledby={`audit-${index}`} className="flex flex-col gap-6">
            <h5 id={`audit-${index}`} className="text-[14px] font-semibold text-fg">
              Technical details (for audit)
            </h5>

            <AuditBlock title="Applied rule">
              {derivation ? (
                <RuleBlock derivation={derivation} fact={answer} />
              ) : (
                <p className="text-[14px] text-fg-3">This answer is a base fact; no rule was needed.</p>
              )}
            </AuditBlock>

            <AuditBlock title="Formal predicate">
              <code className="block break-words rounded-md bg-subtle px-3 py-2 font-mono text-[13px] text-fg">{answer.fact}</code>
            </AuditBlock>

            <AuditBlock title={`Base facts (${facts.length})`} note="Read from the knowledge graph. Derived facts nest their own rule.">
              {derivation && derivation.supporting_facts.length > 0 ? (
                <DerivationTree facts={derivation.supporting_facts} />
              ) : (
                <p className="text-[14px] text-fg-3">No supporting facts were returned.</p>
              )}
            </AuditBlock>

            <PathsBlock paths={paths} allPaths={result.supporting_paths} />
          </section>
        </div>
      </KeywordLookup.Provider>
    </details>
  );
}

function PathsBlock({ paths, allPaths }: { paths: string[]; allPaths: string[] }) {
  const [showAll, setShowAll] = useState(false);
  const shown = showAll ? allPaths : paths;
  return (
    <AuditBlock title={`Graph paths (${paths.length})`} note="Paths that connect this answer's entities to their evidence.">
      {shown.length > 0 ? (
        <PathList paths={shown} />
      ) : (
        <p className="text-[14px] text-fg-3">
          None of the {allPaths.length} paths returned for this query involve this answer. Only a sample of paths is returned
          per query.
        </p>
      )}
      {allPaths.length > paths.length && (
        <button
          type="button"
          onClick={() => setShowAll((v) => !v)}
          aria-expanded={showAll}
          className="mt-2 min-h-11 text-left text-[14px] font-medium text-accent-fg underline-offset-2 hover:underline lg:min-h-8"
        >
          {showAll ? "Show only this answer's paths" : `Show all ${allPaths.length} paths for this query`}
        </button>
      )}
    </AuditBlock>
  );
}

function AuditBlock({
  title,
  note,
  top = false,
  children,
}: {
  title: string;
  note?: string;
  /** A section of its own rather than a part of the technical details. */
  top?: boolean;
  children: ReactNode;
}) {
  const Heading = top ? "h5" : "h6";
  return (
    <section className="flex flex-col gap-2.5">
      <div>
        <Heading className={`text-[14px] text-fg ${top ? "font-semibold" : "font-medium"}`}>{title}</Heading>
        {note && <p className="text-[13px] text-fg-3">{note}</p>}
      </div>
      {children}
    </section>
  );
}

function Strong({ children }: { children: ReactNode }) {
  return <span className="font-medium text-fg">{children}</span>;
}

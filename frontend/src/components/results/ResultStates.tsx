import { INSTITUTION } from "../../lib/institution";
import {
  ArrowClockwiseIcon,
  CircleNotchIcon,
  EyeIcon,
  MagnifyingGlassIcon,
  ProhibitIcon,
  SealCheckIcon,
  WarningIcon,
  WarningOctagonIcon,
} from "@phosphor-icons/react";
import { describeError } from "../../api";
import { useElapsedSeconds } from "../../lib/hooks";
import { retrievalFor } from "../../lib/retrieval";
import { sourceDescription, sourceLabel } from "../../lib/sources";
import { answerNoun } from "../../lib/templates";
import type { QueryFailure, QueryInput, QueryRun, TemplateDefinition } from "../../types";
import ExampleList from "../query/ExampleList";
import { buttonClass } from "../ui";
import { Suggestions, TermList } from "./RetrievalPanel";

/* ------------------------------------------------------------------ */
/* Initial state                                                       */
/* ------------------------------------------------------------------ */

export function IntroState({
  templates,
  onRunExample,
}: {
  templates: TemplateDefinition[];
  onRunExample: (input: QueryInput) => void;
}) {
  return (
    <div className="flex max-w-[920px] flex-col gap-8">
      <div className="flex max-w-[68ch] flex-col gap-3">
        <h2 className="text-[24px] font-semibold leading-tight tracking-[-0.01em] text-fg [text-wrap:pretty] sm:text-[26px]">
          Find topic experts, collaboration gaps and patent links
        </h2>
        <p className="text-[15px] leading-relaxed text-fg-2">
          Every answer shows how strongly the knowledge graph supports it, which documents it rests on, and the
          formal rule that produced it.
        </p>
      </div>

      <ExampleList templates={templates} disabled={false} onRun={onRunExample} />

      <section aria-labelledby="trust-heading" className="flex max-w-[72ch] flex-col gap-3">
        <h2 id="trust-heading" className="text-[15px] font-semibold text-fg">
          How SCOPE reports confidence
        </h2>
        <ul className="flex flex-col gap-3 text-[14px] leading-relaxed text-fg-2">
          <li className="flex gap-3">
            <SealCheckIcon aria-hidden="true" size={20} weight="fill" className="mt-0.5 shrink-0 text-ok" />
            <span>
              <span className="font-medium text-fg">Knowledge-graph match.</span> The topic matches keywords attached to
              {" "}{INSTITUTION} publications and projects. Answers rest on those documents.
            </span>
          </li>
          <li className="flex gap-3">
            <WarningIcon aria-hidden="true" size={20} weight="fill" className="mt-0.5 shrink-0 text-warn" />
            <span>
              <span className="font-medium text-fg">Weak or partial match.</span> Only part of the topic was found, or
              too few documents qualified. Answers are shown with a warning.
            </span>
          </li>
          <li className="flex gap-3">
            <ProhibitIcon aria-hidden="true" size={20} className="mt-0.5 shrink-0 text-fg-3" />
            <span>
              <span className="font-medium text-fg">No reliable match.</span> No graph keyword matches. Full-text search
              results stay hidden until you choose to see them.
            </span>
          </li>
        </ul>
      </section>

      <section aria-labelledby="sources-heading" className="flex flex-col gap-2">
        <h2 id="sources-heading" className="text-[15px] font-semibold text-fg">
          Data sources
        </h2>
        <ul className="flex flex-col gap-1 text-[14px]">
          {["repositum", "org_sch", "projects_patents"].map((s) => (
            <li key={s}>
              <span className="text-fg">{sourceLabel(s)}</span>
              <span className="text-fg-3">: {sourceDescription(s)}</span>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Loading                                                             */
/* ------------------------------------------------------------------ */

const STEPS: Record<string, string[]> = {
  topic: [
    "Match the topic against knowledge-graph keywords",
    "If no keyword matches, fall back to full-text search",
    "Apply the rule and rank the answers",
  ],
  tech_transfer: [
    "Find people who are both authors and inventors",
    "Keep publications that appeared before the patent",
    "Rank by patent year",
  ],
};

/** Server-side steps in order, with elapsed time. The client cannot see which step is active, so none is claimed. */
export function LoadingProgress({
  input,
  startedAt,
  onCancel,
  compact = false,
}: {
  input: QueryInput;
  startedAt: number;
  onCancel: () => void;
  compact?: boolean;
}) {
  const seconds = useElapsedSeconds(startedAt);
  const steps = STEPS[input.template === "tech_transfer" ? "tech_transfer" : "topic"];
  return (
    <div className="flex flex-col gap-3 rounded-md border border-line bg-surface px-4 py-3.5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="flex items-center gap-2.5 text-[15px] font-medium text-fg">
          <CircleNotchIcon aria-hidden="true" size={18} className="text-accent motion-safe:animate-spin" />
          Searching the knowledge graph…
          <span className="num text-[14px] font-normal text-fg-3" aria-hidden="true">
            {seconds} s
          </span>
        </p>
        <button type="button" onClick={onCancel} className={buttonClass.secondary}>
          Cancel
        </button>
      </div>
      {!compact && (
        <ol className="flex list-decimal flex-col gap-1 pl-[48px] text-[14px] text-fg-2 marker:text-fg-3">
          {steps.map((s) => (
            <li key={s}>{s}</li>
          ))}
        </ol>
      )}
      {seconds >= 6 && (
        <p className="pl-[30px] text-[13px] text-fg-3">
          Still working. A full-text fallback can take several seconds the first time it runs.
        </p>
      )}
    </div>
  );
}

export function ListSkeleton({ rows = 6 }: { rows?: number }) {
  return (
    <div aria-hidden="true" className="rounded-md border border-line bg-surface">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="flex gap-3 border-b border-line px-4 py-4 last:border-b-0">
          <div className="skeleton h-3.5 w-5" />
          <div className="flex flex-1 flex-col gap-2">
            <div className="skeleton h-3.5" style={{ width: `${50 + ((i * 17) % 35)}%` }} />
            <div className="skeleton h-3 w-40" />
          </div>
        </div>
      ))}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Request failed                                                      */
/* ------------------------------------------------------------------ */

export function ErrorState({ failure, onRetry }: { failure: QueryFailure; onRetry: () => void }) {
  const view = describeError(failure.message, failure.status);
  return (
    <div role="alert" className="flex max-w-[72ch] gap-3 rounded-md border border-danger/50 bg-danger-soft p-4">
      <WarningOctagonIcon aria-hidden="true" size={20} weight="fill" className="mt-0.5 shrink-0 text-danger" />
      <div className="flex min-w-0 flex-col gap-2">
        <h3 className="text-[16px] font-semibold text-fg">{view.title}</h3>
        <p className="text-[14px] leading-relaxed text-fg-2">{view.message}</p>
        <div className="mt-1 flex flex-wrap gap-2">
          <button type="button" onClick={onRetry} className={buttonClass.secondary}>
            <ArrowClockwiseIcon aria-hidden="true" size={16} />
            Try again
          </button>
        </div>
        <details className="mt-1 text-[14px]">
          <summary className="flex min-h-11 cursor-pointer items-center text-fg-2 underline underline-offset-2 hover:text-fg lg:min-h-8">
            Technical details
          </summary>
          <pre className="mt-2 overflow-x-auto whitespace-pre-wrap break-words rounded-md bg-surface p-3 font-mono text-[13px] text-fg-2">
            {view.technical}
          </pre>
        </details>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Ran fine, nothing derived                                           */
/* ------------------------------------------------------------------ */

export function ZeroAnswersState({
  run,
  templates,
  onRun,
}: {
  run: QueryRun;
  templates: TemplateDefinition[];
  onRun: (input: QueryInput) => void;
}) {
  const { input, result } = run;
  const r = retrievalFor(result);
  const reason = r.fallback_detail || result.error || "No rule produced an answer for this query.";
  const corrections: { label: string; next: QueryInput }[] = [];
  if (input.unit.trim()) {
    corrections.push({ label: `Search all of ${INSTITUTION}`, next: { ...input, unit: "" } });
  }
  const threshold = Number(input.threshold);
  if (input.threshold.trim() && threshold > 1) {
    corrections.push({ label: "Lower minimum to 1 document", next: { ...input, threshold: "1" } });
  }
  if (input.template === "latent_collab" && input.topic.trim()) {
    corrections.push({ label: `Find experts in ${input.topic.trim()}`, next: { ...input, template: "expert_finding" } });
  }

  return (
    <div className="flex flex-col gap-6">
      <div className="flex max-w-[72ch] gap-3 rounded-md border border-line bg-surface p-4">
        <MagnifyingGlassIcon aria-hidden="true" size={20} className="mt-0.5 shrink-0 text-fg-3" />
        <div className="flex min-w-0 flex-col gap-3">
          <h3 className="text-[16px] font-semibold text-fg">No answers for this query</h3>
          <p className="text-[14px] leading-relaxed text-fg-2">{reason}</p>
          {r.unmatched_topic_terms.length > 0 && (
            <p className="text-[14px] text-fg-2">
              Not found as a graph keyword: <TermList terms={r.unmatched_topic_terms} />
            </p>
          )}
          {corrections.length > 0 && (
            <div className="flex flex-wrap gap-2">
              {corrections.map((c) => (
                <button key={c.label} type="button" onClick={() => onRun(c.next)} className={buttonClass.secondary}>
                  {c.label}
                </button>
              ))}
            </div>
          )}
          {r.suggestions.length > 0 && (
            <Suggestions items={r.suggestions} onUse={(keyword) => onRun({ ...input, topic: keyword })} />
          )}
        </div>
      </div>
      <ExampleList templates={templates} disabled={false} onRun={onRun} headingLevel="h3" />
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Fallback only: no reliable match                                    */
/* ------------------------------------------------------------------ */

export function NoReliableMatch({
  run,
  onRun,
  onReveal,
}: {
  run: QueryRun;
  onRun: (input: QueryInput) => void;
  onReveal: () => void;
}) {
  const { input, result } = run;
  const r = retrievalFor(result);
  const n = result.answers.length;
  const noun = answerNoun(input.template, n);
  // The heading already says nothing matched; other reasons are worth one clause.
  const reason = r.fallback_reason && r.fallback_reason !== "no_keyword_match" ? r.fallback_detail : null;
  return (
    <section
      aria-labelledby="no-match-heading"
      className="flex max-w-[72ch] flex-col gap-3 rounded-md border border-warn-line bg-warn-soft p-4 sm:p-5"
    >
      <h3 id="no-match-heading" className="flex items-start gap-2 text-[18px] font-semibold leading-snug text-fg">
        <ProhibitIcon aria-hidden="true" size={20} className="mt-[3px] shrink-0 text-warn" />
        No reliable match{input.topic.trim() ? <> for “{input.topic.trim()}”</> : null}
      </h3>
      <p className="max-w-[65ch] text-[14px] leading-normal text-fg">
        {reason ? `${reason.replace(/\.$/, "")}. ` : ""}Full-text search found {n} {noun}, but no graph keyword confirms
        them and they may be unrelated.
      </p>

      {r.suggestions.length > 0 && (
        <Suggestions items={r.suggestions} onUse={(keyword) => onRun({ ...input, topic: keyword })} />
      )}

      <div className="flex flex-wrap items-center gap-2 pt-1">
        <button type="button" onClick={onReveal} className={buttonClass.secondary}>
          <EyeIcon aria-hidden="true" size={16} />
          Show {n} unverified {noun}
        </button>
        {input.unit.trim() && (
          <button type="button" onClick={() => onRun({ ...input, unit: "" })} className={buttonClass.quiet}>
            Search all of {INSTITUTION}
          </button>
        )}
      </div>
    </section>
  );
}

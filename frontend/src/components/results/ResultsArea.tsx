import { useEffect, useLayoutEffect, useRef, useState, type Ref, type RefObject } from "react";
import { ArrowClockwiseIcon, PencilSimpleLineIcon } from "@phosphor-icons/react";
import { readUrlState } from "../../lib/hooks";
import { isUnreliable, retrievalFor, STRATEGY_LABEL, STRENGTH_LABEL, type RetrievalView } from "../../lib/retrieval";
import { answerNoun, describeInput, getTemplate, normaliseInput, sameInput, scopeLabel, scopePhrase } from "../../lib/templates";
import type { QueryInput, QueryRun, QueryState, TemplateDefinition } from "../../types";
import EvidencePanel from "../evidence/EvidencePanel";
import EvidenceSheet from "../evidence/EvidenceSheet";
import { buttonClass } from "../ui";
import AnswerList from "./AnswerList";
import QueryDetails from "./QueryDetails";
import { ErrorState, IntroState, ListSkeleton, LoadingProgress, NoReliableMatch, ZeroAnswersState } from "./ResultStates";
import ResultsToolbar from "./ResultsToolbar";
import RetrievalPanel from "./RetrievalPanel";

interface Props {
  state: QueryState;
  templates: TemplateDefinition[];
  /** The form's current (possibly edited) values, to flag results that no longer match it. */
  draft: QueryInput;
  /** ≥1280px: list and evidence side by side. Below, evidence opens in a sheet. */
  wide: boolean;
  selected: number | null;
  sheetOpen: boolean;
  onSelect: (index: number) => void;
  onNavigate: (index: number) => void;
  onCloseSheet: () => void;
  /** Validated run of a corrected or example query. */
  onRun: (input: QueryInput) => void;
  onRunDraft: () => void;
  onRetry: () => void;
  onCancel: () => void;
  headingRef: Ref<HTMLHeadingElement>;
}

export default function ResultsArea(props: Props) {
  return (
    <>
      <LiveStatus state={props.state} />
      <ResultsBody {...props} />
    </>
  );
}

function ResultsBody(props: Props) {
  const { state, templates, onRun, onCancel, headingRef } = props;

  if (state.status === "idle") {
    return (
      <div className="px-4 py-6 sm:px-8 sm:py-8">
        <IntroState templates={templates} onRunExample={onRun} />
      </div>
    );
  }

  if (state.status === "loading") {
    return (
      <div className="flex flex-col gap-5 px-4 py-6 sm:px-8 sm:py-8" aria-busy="true">
        <ResultsHeading input={state.input} headingRef={headingRef} />
        <LoadingProgress input={state.input} startedAt={state.startedAt} onCancel={onCancel} compact={Boolean(state.previous)} />
        {state.previous ? (
          <Inert>
            <p className="mb-3 text-[14px] font-medium text-fg-2">
              Previous results: {describeInput(state.previous.input)} ({scopeLabel(state.previous.input)})
            </p>
            <RunView {...props} run={state.previous} readOnly />
          </Inert>
        ) : (
          <ListSkeleton />
        )}
      </div>
    );
  }

  if (state.status === "error") {
    return (
      <div className="flex flex-col gap-5 px-4 py-6 sm:px-8 sm:py-8">
        <ResultsHeading input={state.failure.input} headingRef={headingRef} />
        <ErrorState failure={state.failure} onRetry={props.onRetry} />
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-5 px-4 py-6 sm:px-8 sm:py-8">
      <RunView key={`${describeInput(state.run.input)}|${state.run.input.unit}|${state.run.input.threshold}`} {...props} run={state.run} />
    </div>
  );
}

/* ------------------------------------------------------------------ */

function ResultsHeading({
  input,
  headingRef,
  count,
  primary = true,
}: {
  input: QueryInput;
  headingRef?: Ref<HTMLHeadingElement>;
  count?: number;
  /** False for the dimmed previous run, which must not reuse the heading id. */
  primary?: boolean;
}) {
  return (
    <header className="flex flex-col gap-1.5">
      <h2
        ref={headingRef}
        tabIndex={primary ? -1 : undefined}
        id={primary ? "results-heading" : undefined}
        className="break-words text-[22px] font-semibold leading-tight tracking-[-0.01em] text-fg outline-none sm:text-[24px]"
      >
        {describeInput(input)}
      </h2>
      <p className="text-[14px] text-fg-3">
        {count !== undefined && (
          <span className="num font-medium text-fg-2">
            {count} {answerNoun(input.template, count)}{" "}
          </span>
        )}
        {scopePhrase(input, count !== undefined)}
        {input.threshold.trim() && <>, at least {input.threshold.trim()} documents per person</>}
      </p>
    </header>
  );
}

function RunView({
  run,
  templates,
  draft,
  wide,
  selected,
  sheetOpen,
  onSelect,
  onNavigate,
  onCloseSheet,
  onRun,
  onRunDraft,
  headingRef,
  readOnly = false,
}: Props & { run: QueryRun; readOnly?: boolean }) {
  const { result, input } = run;
  const retrieval = retrievalFor(result);
  const unreliable = isUnreliable(retrieval);
  // Unverified results stay hidden unless a shared link points at one of them.
  const [revealed, setRevealed] = useState(() => readUrlState().answer !== null);
  const [shortlist, setShortlist] = useState<Set<number>>(new Set());
  const [shortlistOnly, setShortlistOnly] = useState(false);
  const listTopRef = useRef<HTMLDivElement>(null);
  const asideRef = useRef<HTMLElement>(null);
  const n = result.answers.length;
  const asideTop = useStickyTop(asideRef, wide && n > 0 && (!unreliable || revealed));
  // A question switch runs by itself, so only unsubmitted edits to topic, unit or threshold make the results stale.
  const stale =
    !readOnly && draft.template === input.template && !sameInput(normaliseInput(draft, getTemplate(draft.template)), input);

  useEffect(() => {
    if (shortlist.size === 0) setShortlistOnly(false);
  }, [shortlist]);

  const toggleShortlist = (i: number) =>
    setShortlist((s) => {
      const next = new Set(s);
      if (next.has(i)) next.delete(i);
      else next.add(i);
      return next;
    });

  const useKeyword = (keyword: string) => onRun({ ...input, topic: keyword });
  const indices = shortlistOnly ? [...shortlist].sort((a, b) => a - b) : result.answers.map((_, i) => i);
  const current = selected !== null && selected < n ? selected : null;

  return (
    <div className="flex flex-col gap-4">
      <ResultsHeading input={input} headingRef={readOnly ? undefined : headingRef} primary={!readOnly} count={unreliable && !revealed ? undefined : n} />

      {stale && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-line-strong bg-subtle px-4 py-2.5">
          <p className="flex items-start gap-2 text-[14px] text-fg">
            <PencilSimpleLineIcon aria-hidden="true" size={18} className="mt-0.5 shrink-0 text-fg-3" />
            The form has changed. These results are still for the query above.
          </p>
          <button type="button" onClick={onRunDraft} className={buttonClass.secondary}>
            <ArrowClockwiseIcon aria-hidden="true" size={16} />
            Run updated query
          </button>
        </div>
      )}

      {n === 0 ? (
        <ZeroAnswersState run={run} templates={templates} onRun={onRun} />
      ) : unreliable && !revealed ? (
        <NoReliableMatch
          run={run}
          onRun={onRun}
          onReveal={() => {
            setRevealed(true);
            window.requestAnimationFrame(() => listTopRef.current?.focus());
          }}
        />
      ) : (
        <>
          <RetrievalPanel retrieval={retrieval} onUseKeyword={useKeyword} />

          <div
            ref={listTopRef}
            tabIndex={-1}
            className="flex flex-col gap-1 outline-none md:flex-row md:items-center md:justify-between md:gap-6"
          >
            {result.ranking ? (
              <RankingNote criteria={result.ranking.criteria} template={input.template} retrieval={retrieval} />
            ) : (
              <span />
            )}
            {!readOnly && (
              <ResultsToolbar
                run={run}
                shortlist={shortlist}
                shortlistOnly={shortlistOnly}
                onShortlistOnly={setShortlistOnly}
              />
            )}
          </div>

          <div className="grid grid-cols-1 items-start gap-6 xl:grid-cols-[minmax(340px,440px)_minmax(0,1fr)]">
            <AnswerList
              result={result}
              indices={indices}
              selected={current}
              onSelect={onSelect}
              selectOnFocus={wide}
              shortlist={shortlist}
              onToggleShortlist={toggleShortlist}
              unverified={unreliable}
            />
            {wide && (
              <aside
                ref={asideRef}
                data-sticky-panel=""
                aria-label="Evidence for the selected answer"
                style={{ top: asideTop }}
                className="sticky rounded-md border border-line bg-surface"
              >
                {current !== null ? (
                  <EvidencePanel
                    key={current}
                    run={run}
                    index={current}
                    onNavigate={onNavigate}
                    shortlisted={shortlist.has(current)}
                    onToggleShortlist={() => toggleShortlist(current)}
                    titleId="evidence-title-panel"
                  />
                ) : (
                  <p className="p-6 text-[14px] text-fg-3">Select an answer to see its evidence.</p>
                )}
              </aside>
            )}
          </div>
        </>
      )}

      <QueryDetails result={result} retrievalShown={n > 0 && (!unreliable || revealed)} />

      {!wide && !readOnly && (
        <EvidenceSheet open={sheetOpen && current !== null} onClose={onCloseSheet} labelledBy="evidence-title-sheet">
          {current !== null && (
            <EvidencePanel
              key={current}
              run={run}
              index={current}
              onNavigate={onNavigate}
              onClose={onCloseSheet}
              shortlisted={shortlist.has(current)}
              onToggleShortlist={() => toggleShortlist(current)}
              titleId="evidence-title-sheet"
            />
          )}
        </EvidenceSheet>
      )}
    </div>
  );
}

/** Lead sentence per question type; the API's own criteria list follows on request. */
function rankingLead(template: QueryInput["template"], retrieval: RetrievalView, first: string): string {
  const docs = retrieval.strategy === "fallback_retrieval" ? "retrieved" : "matching";
  if (template === "expert_finding") return `Ranked by number of ${docs} documents.`;
  if (template === "latent_collab") return `Ranked by total ${docs} documents for the pair.`;
  if (template === "tech_transfer") return "Ranked by patent year, most recent first.";
  return `Ranked by ${first.charAt(0).toLowerCase()}${first.slice(1)}.`;
}

/**
 * The ranking rule, stated once for the whole list so rows need not repeat it.
 * Tie-breaks and limits sit behind a disclosure button.
 */
function RankingNote({
  criteria,
  template,
  retrieval,
}: {
  criteria: string[];
  template: QueryInput["template"];
  retrieval: RetrievalView;
}) {
  const [open, setOpen] = useState(false);
  const rest = criteria.slice(1).map((c) => {
    const t = c.replace(/^Tie-break: /, "").replace(/^Then /, "");
    return t.charAt(0).toUpperCase() + t.slice(1);
  });
  const restLabel = criteria.slice(1).every((c) => c.startsWith("Tie-break")) ? "Tie-breaks" : "Ranking details";
  return (
    <div className="min-w-0 max-w-[80ch] text-[13px] leading-snug text-fg-3">
      <p className="flex flex-wrap items-baseline gap-x-2">
        <span className="text-fg-2">{rankingLead(template, retrieval, criteria[0] ?? "")}</span>
        {rest.length > 0 && (
          <button
            type="button"
            aria-expanded={open}
            aria-controls="ranking-rest"
            onClick={() => setOpen((v) => !v)}
            className="min-h-11 text-accent-fg underline decoration-accent/40 underline-offset-[3px] hover:decoration-accent lg:min-h-7"
          >
            {restLabel}
          </button>
        )}
      </p>
      {rest.length > 0 && (
        <ol id="ranking-rest" hidden={!open} className="mt-1 flex list-decimal flex-col gap-0.5 pl-5 marker:text-fg-3">
          <li>{criteria[0]}</li>
          {rest.map((c) => (
            <li key={c}>{c}</li>
          ))}
        </ol>
      )}
    </div>
  );
}

/**
 * Sticky offset for the evidence panel. A panel that fits the viewport sticks
 * 16px below the top. A taller one (derivation open) sticks by its bottom
 * edge instead, so it scrolls with the page until its end is visible. The page
 * stays the only scroll area; the panel has no scrollbar of its own.
 */
function useStickyTop(ref: RefObject<HTMLElement | null>, active: boolean, gap = 16): number {
  const [top, setTop] = useState(gap);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el || !active) return;
    const update = () => setTop(Math.min(gap, window.innerHeight - el.offsetHeight - gap));
    update();
    const observer = new ResizeObserver(update);
    observer.observe(el);
    window.addEventListener("resize", update);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", update);
    };
  }, [ref, active, gap]);
  return top;
}

/** Previous results while a new query runs: visible, dimmed, and removed from focus and the accessibility tree. */
function Inert({ children }: { children: React.ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (ref.current) ref.current.inert = true;
  }, []);
  return (
    <div ref={ref} className="pointer-events-none select-none opacity-45 saturate-50 motion-safe:transition-opacity">
      {children}
    </div>
  );
}

function LiveStatus({ state }: { state: QueryState }) {
  let text = "";
  if (state.status === "loading") text = "Searching the knowledge graph…";
  if (state.status === "error") text = "The query failed.";
  if (state.status === "success") {
    const { result, input } = state.run;
    const n = result.answers.length;
    const r = retrievalFor(result);
    if (n === 0) text = "No answers for this query.";
    else if (isUnreliable(r))
      text = `No reliable match for ${input.topic}. ${n} unverified ${answerNoun(input.template, n)} from full-text search are hidden.`;
    else
      text = `${n} ${answerNoun(input.template, n)}. ${STRATEGY_LABEL[r.strategy]}. Evidence strength: ${STRENGTH_LABEL[r.evidence_strength]}.`;
  }
  return (
    <p role="status" aria-live="polite" className="sr-only">
      {text}
    </p>
  );
}

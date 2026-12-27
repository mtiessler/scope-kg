import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { XIcon } from "@phosphor-icons/react";
import { ApiError, checkHealth, fetchTechTransferUnits, fetchTemplates, fetchUnits, runQuery } from "./api";
import AppHeader from "./components/AppHeader";
import QueryPanel from "./components/query/QueryPanel";
import QuerySummaryBar from "./components/query/QuerySummaryBar";
import ResultsArea from "./components/results/ResultsArea";
import { buttonClass } from "./components/ui";
import { pushUrl, readUrlState, replaceUrl, useMediaQuery } from "./lib/hooks";
import { TEMPLATE_DEFINITIONS, buildQuestion, mergeTemplates, normaliseInput, sameInput } from "./lib/templates";
import { buildTechTransferIndex, buildUnitIndex } from "./lib/units";
import { hasErrors, validateInput } from "./lib/validation";
import type {
  FieldErrors,
  HealthStatus,
  LoadStatus,
  QueryInput,
  QueryRun,
  QueryState,
  Template,
  TechTransferUnits,
  TemplateDefinition,
  UnitLists,
  UnitOption,
} from "./types";

const EMPTY_INPUT: QueryInput = { template: "expert_finding", topic: "", unit: "", threshold: "" };
const HEALTH_POLL_MS = 30_000;
/** Arrow keys in the question group run the new question only once the selection rests this long. */
const TEMPLATE_SETTLE_MS = 250;

type HistoryMode = "push" | "replace" | "none";

/**
 * Top-level container. Ownership:
 * - URL: the submitted query and the selected answer (?…&answer=N). Submitting
 *   pushes a history entry; Back/Forward re-runs or reselects from the URL.
 * - `input`: the form draft. `errors`: validation shared by form, examples and URLs.
 * - `state`: the request lifecycle, keeping the previous run while loading.
 * - `selected` / `sheetOpen`: evidence selection. The sheet opens only on an
 *   explicit request below 1280px, never because of a resize.
 */
export default function App() {
  const [templates, setTemplates] = useState<TemplateDefinition[]>(TEMPLATE_DEFINITIONS);
  const [units, setUnits] = useState<UnitOption[]>([]);
  const [unitsStatus, setUnitsStatus] = useState<LoadStatus>("loading");
  const [ttUnits, setTtUnits] = useState<TechTransferUnits | null>(null);
  const [ttStatus, setTtStatus] = useState<LoadStatus>("loading");
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [healthStatus, setHealthStatus] = useState<LoadStatus>("loading");

  const initialUrl = useMemo(() => readUrlState(), []);
  const [input, setInput] = useState<QueryInput>(initialUrl.input ?? EMPTY_INPUT);
  const [errors, setErrors] = useState<FieldErrors>({});
  const [errorFocusToken, setErrorFocusToken] = useState(0);
  const [state, setState] = useState<QueryState>({ status: "idle" });
  const [selected, setSelected] = useState<number | null>(null);
  const [sheetOpen, setSheetOpen] = useState(false);
  const [queryExpanded, setQueryExpanded] = useState(false);
  /** Shown under the unit field when a question switch had to clear the unit. */
  const [unitNote, setUnitNote] = useState<string | null>(null);
  /** The cleared unit, restored when switching to a question that can use it again. */
  const clearedUnit = useRef<string | null>(null);

  const wide = useMediaQuery("(min-width: 1280px)");
  const desktop = useMediaQuery("(min-width: 1024px)");

  const abortRef = useRef<AbortController | null>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const stateRef = useRef(state);
  stateRef.current = state;
  const wideRef = useRef(wide);
  wideRef.current = wide;
  const sheetRef = useRef({ open: false, pushed: false });
  sheetRef.current.open = sheetOpen;
  const inputRef = useRef(input);
  inputRef.current = input;
  const settleTimer = useRef<number | null>(null);

  const unitIndex = useMemo(() => buildUnitIndex(units), [units]);
  const unitLists = useMemo<UnitLists>(
    () => ({
      all: unitIndex,
      allStatus: unitsStatus,
      techTransfer: ttUnits ? buildTechTransferIndex(unitIndex, ttUnits.units, ttUnits.maxAnswers) : [],
      techTransferStatus: ttStatus,
      techTransferOverall: ttUnits ? Math.min(ttUnits.total, ttUnits.maxAnswers) : null,
    }),
    [unitIndex, unitsStatus, ttUnits, ttStatus],
  );
  const templateFor = useCallback(
    (q: QueryInput) => templates.find((t) => t.id === q.template) ?? templates[0],
    [templates],
  );
  /** The question needs a topic the draft does not have: show its start state instead of running. */
  const awaitingTopic = useCallback(
    (q: QueryInput) => {
      const t = templateFor(q);
      return t.parameters.includes("topic") && t.requiresTopic && !q.topic.trim();
    },
    [templateFor],
  );

  /* ---------------- data loading ---------------- */

  useEffect(() => {
    fetchTemplates()
      .then((remote) => setTemplates(mergeTemplates(remote)))
      .catch(() => setTemplates(TEMPLATE_DEFINITIONS));
    fetchUnits()
      .then((u) => {
        setUnits(u);
        setUnitsStatus("ready");
      })
      .catch(() => setUnitsStatus("error"));
    fetchTechTransferUnits()
      .then((t) => {
        setTtUnits(t);
        setTtStatus("ready");
      })
      .catch(() => setTtStatus("error"));
  }, []);

  useEffect(() => {
    let cancelled = false;
    const poll = () =>
      checkHealth()
        .then((h) => {
          if (cancelled) return;
          setHealth(h);
          setHealthStatus("ready");
        })
        .catch(() => {
          if (cancelled) return;
          setHealth(null);
          setHealthStatus("error");
        });
    poll();
    const id = window.setInterval(poll, HEALTH_POLL_MS);
    return () => {
      cancelled = true;
      window.clearInterval(id);
    };
  }, []);

  /* ---------------- query lifecycle ---------------- */

  // Set when a submission moved focus to the results heading; that heading is
  // replaced when the answer arrives, so focus is restored once, if it was lost.
  const pendingFocus = useRef(false);
  useEffect(() => {
    if (state.status === "loading" || !pendingFocus.current) return;
    pendingFocus.current = false;
    const active = document.activeElement;
    if (!active || active === document.body) headingRef.current?.focus({ preventScroll: true });
  }, [state.status]);

  const focusResults = useCallback(() => {
    pendingFocus.current = true;
    window.requestAnimationFrame(() => {
      const h = headingRef.current;
      if (!h) return;
      h.focus({ preventScroll: true });
      h.scrollIntoView({ block: "start" });
    });
  }, []);

  const execute = useCallback(
    async (next: QueryInput, history: HistoryMode, answer: number | null = null, openSheet = false) => {
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;

      const current = stateRef.current;
      const previous: QueryRun | null =
        current.status === "success" ? current.run : current.status === "loading" ? current.previous : null;

      setInput(next);
      setErrors({});
      setQueryExpanded(false);
      setSheetOpen(false);
      sheetRef.current.pushed = false;
      if (history === "push") pushUrl(next, answer);
      if (history === "replace") replaceUrl(next, answer);
      setState({ status: "loading", input: next, startedAt: Date.now(), previous });

      const threshold = Number.parseInt(next.threshold, 10);
      try {
        const result = await runQuery(
          {
            template: next.template,
            question: buildQuestion(next),
            topic: next.topic.trim() || undefined,
            unit: next.unit.trim() || undefined,
            expert_threshold: Number.isFinite(threshold) && threshold > 0 ? threshold : undefined,
          },
          controller.signal,
        );
        if (controller.signal.aborted) return;
        const index = answer !== null && answer < result.answers.length ? answer : null;
        setState({ status: "success", run: { input: next, result } });
        setSelected(index ?? (wideRef.current && result.answers.length > 0 ? 0 : null));
        setSheetOpen(openSheet && index !== null && !wideRef.current);
      } catch (err) {
        if ((err as Error).name === "AbortError") return;
        setState({
          status: "error",
          failure: { input: next, message: (err as Error).message, status: err instanceof ApiError ? err.status : undefined },
        });
      }
    },
    [],
  );

  /** The single entry point for running a query: validates, then executes. */
  const submit = useCallback(
    (candidate: QueryInput, history: HistoryMode = "push", answer: number | null = null, openSheet = false) => {
      const template = templateFor(candidate);
      const found = validateInput(candidate, template, unitLists);
      if (hasErrors(found)) {
        setInput(candidate);
        setErrors(found);
        setQueryExpanded(true);
        setErrorFocusToken((t) => t + 1);
        return false;
      }
      void execute(normaliseInput(candidate, template), history, answer, openSheet);
      if (!desktop) focusResults();
      return true;
    },
    [templateFor, unitLists, execute, desktop, focusResults],
  );

  const cancel = useCallback(() => {
    abortRef.current?.abort();
    const current = stateRef.current;
    if (current.status !== "loading") return;
    if (current.previous) {
      setState({ status: "success", run: current.previous });
      setInput(current.previous.input);
      replaceUrl(current.previous.input);
    } else {
      setState({ status: "idle" });
      replaceUrl(null);
    }
  }, []);

  const clearSettle = useCallback(() => {
    if (settleTimer.current !== null) window.clearTimeout(settleTimer.current);
    settleTimer.current = null;
  }, []);
  useEffect(() => clearSettle, [clearSettle]);

  /** Clears any results and shows the start state for `next` (a question still waiting for its topic). */
  const showStart = useCallback((next: QueryInput, history: HistoryMode) => {
    abortRef.current?.abort();
    setState({ status: "idle" });
    setInput(next);
    setErrors({});
    setSelected(null);
    setSheetOpen(false);
    sheetRef.current.pushed = false;
    if (history === "push") pushUrl(next);
    if (history === "replace") replaceUrl(next);
  }, []);

  /**
   * The question group behaves like tabs: a new question runs with the current
   * topic, unit and threshold. A unit the new question cannot use (technology
   * transfer lists only units with patent links) is cleared with a note under
   * the unit field, and restored on a later switch to a question that accepts
   * it. A question that needs a topic the draft lacks shows its start state.
   */
  const applyTemplate = useCallback(
    (draft: QueryInput, focusTopic: boolean) => {
      const template = templateFor(draft);
      let next = draft;
      let note: string | null = null;
      const restore = clearedUnit.current;
      if (!next.unit.trim() && restore && template.parameters.includes("unit")) {
        const candidate = { ...next, unit: restore };
        if (!validateInput(candidate, template, unitLists).unit) {
          next = candidate;
          clearedUnit.current = null;
        }
      }
      if (next.unit.trim() && validateInput(next, template, unitLists).unit) {
        clearedUnit.current = next.unit.trim();
        note = `“${next.unit.trim()}” was cleared: it has no ${template.label.toLowerCase()} results.`;
        next = { ...next, unit: "" };
      }
      setUnitNote(note);
      if (next !== draft) setInput(next);
      if (awaitingTopic(next)) {
        showStart(next, stateRef.current.status === "idle" ? "replace" : "push");
        if (focusTopic) window.requestAnimationFrame(() => document.getElementById("topic")?.focus());
        return;
      }
      if (submit(next)) {
        // Keep values the new question ignores (e.g. the topic under technology transfer) for the next switch.
        setInput(next);
      } else {
        abortRef.current?.abort();
        setState({ status: "idle" });
        setSelected(null);
      }
    },
    [templateFor, unitLists, awaitingTopic, showStart, submit],
  );

  const switchTemplate = useCallback(
    (id: Template, settle: boolean) => {
      clearSettle();
      const draft = { ...inputRef.current, template: id };
      setInput(draft);
      setErrors({});
      if (!settle) {
        applyTemplate(draft, true);
        return;
      }
      settleTimer.current = window.setTimeout(() => {
        settleTimer.current = null;
        applyTemplate(inputRef.current, false);
      }, TEMPLATE_SETTLE_MS);
    },
    [clearSettle, applyTemplate],
  );

  /* ---------------- URL: first load and Back/Forward ---------------- */

  // A shared link runs on load, through the same validation as the form.
  // Unit names are checked against the list, so wait until it has loaded (or failed).
  const urlHandled = useRef(false);
  useEffect(() => {
    if (urlHandled.current || !initialUrl.input) return;
    if (initialUrl.input.unit.trim()) {
      if (unitsStatus === "loading") return;
      if (initialUrl.input.template === "tech_transfer" && ttStatus === "loading") return;
    }
    urlHandled.current = true;
    if (awaitingTopic(initialUrl.input)) return;
    submit(initialUrl.input, "replace", initialUrl.answer, initialUrl.answer !== null);
  }, [initialUrl, unitsStatus, ttStatus, submit, awaitingTopic]);

  useEffect(() => {
    const onPop = () => {
      const url = readUrlState();
      sheetRef.current.pushed = false;
      clearSettle();
      const current = stateRef.current;
      const shown =
        current.status === "success" ? current.run.input : current.status === "loading" ? current.input : current.status === "error" ? current.failure.input : null;

      if (!url.input) {
        abortRef.current?.abort();
        setState({ status: "idle" });
        setInput(EMPTY_INPUT);
        setErrors({});
        setSheetOpen(false);
        setSelected(null);
        return;
      }
      if (shown && sameInput(shown, url.input)) {
        // Same query: only the answer selection changed (e.g. Back closes the evidence sheet).
        if (url.answer !== null) setSelected(url.answer);
        setSheetOpen(url.answer !== null && !wideRef.current);
        return;
      }
      if (awaitingTopic(url.input)) {
        showStart(url.input, "none");
        return;
      }
      submit(url.input, "none", url.answer, url.answer !== null);
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, [submit, clearSettle, awaitingTopic, showStart]);

  /* ---------------- evidence selection ---------------- */

  const runInput = state.status === "success" ? state.run.input : null;

  const selectAnswer = useCallback(
    (index: number) => {
      setSelected(index);
      if (!runInput) return;
      if (wide) {
        replaceUrl(runInput, index);
      } else {
        // Opening the sheet is a navigation step on small screens: Back closes it.
        pushUrl(runInput, index);
        sheetRef.current.pushed = true;
        setSheetOpen(true);
      }
    },
    [runInput, wide],
  );

  const navigateAnswer = useCallback(
    (index: number) => {
      setSelected(index);
      if (runInput) replaceUrl(runInput, index);
    },
    [runInput],
  );

  const closeSheet = useCallback(() => {
    if (!sheetRef.current.open) return;
    setSheetOpen(false);
    if (sheetRef.current.pushed) {
      sheetRef.current.pushed = false;
      window.history.back();
    } else if (runInput) {
      replaceUrl(runInput, null);
    }
  }, [runInput]);

  // Crossing 1280px never opens a modal by itself. Going wide closes the sheet
  // and shows the same answer in the panel; going narrow leaves the sheet closed.
  useEffect(() => {
    if (wide) {
      setSheetOpen(false);
      sheetRef.current.pushed = false;
      if (stateRef.current.status === "success" && stateRef.current.run.result.answers.length > 0) {
        setSelected((s) => s ?? 0);
      }
    }
  }, [wide]);

  /* ---------------- layout ---------------- */

  const hasRun = state.status !== "idle";
  const compact = !desktop;
  const collapsed = compact && hasRun && !queryExpanded;
  const lastRunInput =
    state.status === "success" ? state.run.input : state.status === "loading" ? state.input : state.status === "error" ? state.failure.input : null;
  const edited = Boolean(
    lastRunInput && input.template === lastRunInput.template && !sameInput(normaliseInput(input, templateFor(input)), lastRunInput),
  );

  const form = (
    <QueryPanel
      templates={templates}
      unitLists={unitLists}
      input={input}
      onInputChange={(next) => {
        setInput(next);
        if (next.unit !== input.unit) {
          setUnitNote(null);
          clearedUnit.current = null;
        }
        setErrors((e) => {
          const cleared = { ...e };
          if (next.topic !== input.topic) delete cleared.topic;
          if (next.unit !== input.unit) delete cleared.unit;
          if (next.threshold !== input.threshold) delete cleared.threshold;
          return cleared;
        });
      }}
      onTemplateChange={switchTemplate}
      onSubmit={(q) => {
        clearSettle();
        submit(q);
      }}
      onCancel={cancel}
      errors={errors}
      errorFocusToken={errorFocusToken}
      unitNote={unitNote}
      running={state.status === "loading"}
    />
  );

  return (
    <div className="flex min-h-dvh flex-col">
      <a
        href="#results"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-3 focus:z-50 focus:rounded-md focus:bg-surface focus:px-3 focus:py-2 focus:text-fg focus:shadow"
      >
        Skip to results
      </a>
      <AppHeader health={health} status={healthStatus} />

      {collapsed && lastRunInput && (
        <QuerySummaryBar
          input={lastRunInput}
          edited={edited}
          onEdit={() => {
            setQueryExpanded(true);
            window.scrollTo({ top: 0 });
            window.requestAnimationFrame(() =>
              document.querySelector<HTMLInputElement>("#query-form-region input[name=template]:checked")?.focus(),
            );
          }}
        />
      )}

      <div className="mx-auto grid w-full max-w-[1600px] flex-1 grid-cols-1 lg:grid-cols-[320px_minmax(0,1fr)] xl:grid-cols-[340px_minmax(0,1fr)]">
        <aside
          id="query-form-region"
          aria-label="Query"
          hidden={collapsed}
          className="border-line lg:sticky lg:top-0 lg:max-h-dvh lg:self-start lg:overflow-y-auto lg:border-r"
        >
          <div className="flex flex-col gap-4 px-4 py-6 sm:px-6">
            {compact && hasRun && (
              <div className="flex items-center justify-between gap-3">
                <h2 className="text-[16px] font-semibold text-fg">Edit query</h2>
                <button type="button" onClick={() => setQueryExpanded(false)} className={buttonClass.quiet}>
                  <XIcon aria-hidden="true" size={16} />
                  Close
                </button>
              </div>
            )}
            {form}
          </div>
        </aside>
        <main
          id="results"
          tabIndex={-1}
          aria-labelledby={hasRun ? "results-heading" : undefined}
          className="min-w-0 border-t border-line outline-none lg:border-t-0"
        >
          <ResultsArea
            state={state}
            templates={templates}
            draft={input}
            wide={wide}
            selected={selected}
            sheetOpen={sheetOpen}
            onSelect={selectAnswer}
            onNavigate={navigateAnswer}
            onCloseSheet={closeSheet}
            onRun={(q) => submit(q)}
            onRunDraft={() => submit(input)}
            onRetry={() => state.status === "error" && submit(state.failure.input, "none")}
            onCancel={cancel}
            headingRef={headingRef}
          />
        </main>
      </div>
      <AppFooter />
    </div>
  );
}

/** Attribution on every view. Normal flow, so it never covers the sticky bar or the evidence sheet. */
function AppFooter() {
  return (
    <footer className="border-t border-line bg-surface">
      <div className="mx-auto flex max-w-[1600px] flex-col gap-1 px-4 pb-[max(1.25rem,env(safe-area-inset-bottom))] pt-5 text-[14px] leading-relaxed text-fg-3 sm:px-6 lg:text-[13px]">
        <p>
          <span translate="no">SCOPE</span> was developed as a Master’s thesis project at TU Wien by Max Tiessler.
        </p>
        <p>© 2026 Max Tiessler. Code licensed under Apache-2.0; data not included.</p>
      </div>
    </footer>
  );
}

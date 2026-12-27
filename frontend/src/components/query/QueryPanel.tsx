import { useEffect, useRef } from "react";
import { CircleNotchIcon, MagnifyingGlassIcon, StackIcon } from "@phosphor-icons/react";
import { actionLabel, runningLabel, TOPIC_SUGGESTIONS } from "../../lib/templates";
import { FIELD_ORDER, THRESHOLD_MAX } from "../../lib/validation";
import { unitListFor } from "../../lib/units";
import type { FieldErrors, QueryInput, Template, TemplateDefinition, UnitLists } from "../../types";
import { buttonClass } from "../ui";
import FieldShell from "./FieldShell";
import TemplatePicker from "./TemplatePicker";
import UnitCombobox from "./UnitCombobox";

interface Props {
  templates: TemplateDefinition[];
  unitLists: UnitLists;
  input: QueryInput;
  onInputChange: (input: QueryInput) => void;
  /** Switching question type runs it (after arrow-key selection settles, when `settle`). */
  onTemplateChange: (id: Template, settle: boolean) => void;
  onSubmit: (input: QueryInput) => void;
  onCancel: () => void;
  errors: FieldErrors;
  /** Incremented after a failed validation; focus moves once the errors are rendered. */
  errorFocusToken: number;
  running: boolean;
  /** Why the unit was just cleared by a question switch. */
  unitNote: string | null;
}

/**
 * The query form. Validation lives in App (shared with URL loading); this
 * component renders errors and moves focus to the first invalid field.
 */
export default function QueryPanel({
  templates,
  unitLists,
  input,
  onInputChange,
  onTemplateChange,
  onSubmit,
  onCancel,
  errors,
  errorFocusToken,
  running,
  unitNote,
}: Props) {
  const refs = {
    topic: useRef<HTMLInputElement>(null),
    unit: useRef<HTMLInputElement>(null),
    threshold: useRef<HTMLInputElement>(null),
  };
  const detailsRef = useRef<HTMLDetailsElement>(null);

  const template = templates.find((t) => t.id === input.template) ?? templates[0];
  const showTopic = template.parameters.includes("topic");
  const showUnit = template.parameters.includes("unit");
  const errorList = FIELD_ORDER.filter((f) => errors[f]);
  const techTransfer = template.id === "tech_transfer";
  const unitList = unitListFor(template.id, unitLists);
  // Only hints that prevent a wrong entry; the empty field's placeholder already says "All of TU Wien".
  const unitHelp =
    unitList.status === "error"
      ? "The unit list could not be loaded. You can still type an exact unit name."
      : techTransfer
        ? "Lists only units with patent links."
        : undefined;

  // Runs after the errors are in the DOM, so the field's description is current when focus lands.
  useEffect(() => {
    if (errorFocusToken === 0) return;
    const first = FIELD_ORDER.find((f) => errors[f]);
    if (!first) return;
    if (first === "threshold" && detailsRef.current) detailsRef.current.open = true;
    refs[first].current?.focus();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [errorFocusToken]);

  function update(patch: Partial<QueryInput>) {
    onInputChange({ ...input, ...patch });
  }

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        onSubmit(input);
      }}
      noValidate
      aria-label="Query"
      className="flex flex-col gap-6"
    >
      <p role="status" aria-live="polite" className="sr-only">
        {errorList.length > 0 &&
          `${errorList.length === 1 ? "1 field needs" : `${errorList.length} fields need`} attention. ${errorList
            .map((f) => errors[f])
            .join(" ")}`}
      </p>

      <TemplatePicker templates={templates} value={input.template} onChange={onTemplateChange} />

      {showTopic && (
        <FieldShell
          id="topic"
          label="Topic"
          required={template.requiresTopic}
          error={errors.topic}
        >
          {(describedBy) => (
            <div className="flex flex-col gap-2">
              <div className="relative">
                <MagnifyingGlassIcon
                  aria-hidden="true"
                  size={18}
                  className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-fg-3"
                />
                <input
                  ref={refs.topic}
                  id="topic"
                  name="topic"
                  type="text"
                  autoComplete="off"
                  spellCheck={false}
                  enterKeyHint="search"
                  placeholder="e.g. machine learning"
                  required={template.requiresTopic}
                  aria-required={template.requiresTopic}
                  value={input.topic}
                  onChange={(e) => update({ topic: e.target.value })}
                  aria-invalid={Boolean(errors.topic)}
                  aria-describedby={describedBy}
                  className="h-11 w-full rounded-md border border-line-strong bg-surface pl-10 pr-3 text-[15px] text-fg placeholder:text-fg-3 aria-invalid:border-2 aria-invalid:border-danger lg:h-10"
                />
              </div>
              {!input.topic.trim() && (
                <div className="flex flex-wrap items-baseline gap-x-2">
                  <span className="text-[13px] text-fg-3" id="topic-suggestions-label">
                    Try
                  </span>
                  {TOPIC_SUGGESTIONS.map((s) => (
                    <button
                      key={s}
                      type="button"
                      aria-describedby="topic-suggestions-label"
                      onClick={() => {
                        update({ topic: s });
                        refs.topic.current?.focus();
                      }}
                      className="min-h-11 rounded-[4px] text-left text-[13px] text-accent-fg underline decoration-accent/40 underline-offset-[3px] hover:decoration-accent lg:min-h-7"
                    >
                      {s}
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}
        </FieldShell>
      )}

      {showUnit && (
        <FieldShell
          id="unit"
          label="Organisational unit"
          help={unitNote ? <span role="status" className="text-fg-2">{unitNote}</span> : unitHelp}
          error={errors.unit}
        >
          {(describedBy) => (
            <UnitCombobox
              ref={refs.unit}
              id="unit"
              index={unitList.index}
              loading={unitList.status === "loading"}
              showCounts={techTransfer && unitList.status === "ready"}
              value={input.unit}
              onChange={(unit) => update({ unit })}
              invalid={Boolean(errors.unit)}
              describedBy={describedBy}
            />
          )}
        </FieldShell>
      )}

      {showTopic && (
        <details ref={detailsRef} className="group rounded-md border border-line bg-surface" open={Boolean(errors.threshold) || undefined}>
          <summary className="flex min-h-11 cursor-pointer select-none items-center justify-between gap-3 px-3 text-[14px] text-fg-2 hover:text-fg lg:min-h-10">
            <span className="flex items-center gap-2.5">
              <StackIcon aria-hidden="true" size={18} className="shrink-0 text-fg-3" />
              Minimum documents
            </span>
            <span className="num whitespace-nowrap text-fg">
              {input.threshold.trim() || "2"}
              {!input.threshold.trim() && <span className="text-fg-3"> (default)</span>}
            </span>
          </summary>
          <div className="border-t border-line px-3 py-3">
            <FieldShell
              id="threshold"
              label="Minimum documents"
              hideLabel
              error={errors.threshold}
              help="Matching documents (publications or projects) per expert. If nobody qualifies, it is lowered to 1 and reported."
            >
              {(describedBy) => (
                <input
                  ref={refs.threshold}
                  id="threshold"
                  name="threshold"
                  type="number"
                  inputMode="numeric"
                  min={1}
                  max={THRESHOLD_MAX}
                  step={1}
                  autoComplete="off"
                  placeholder="2"
                  value={input.threshold}
                  onChange={(e) => update({ threshold: e.target.value })}
                  aria-invalid={Boolean(errors.threshold)}
                  aria-describedby={describedBy}
                  className="num h-11 w-28 rounded-md border border-line-strong bg-surface px-3 text-[15px] text-fg placeholder:text-fg-3 aria-invalid:border-2 aria-invalid:border-danger lg:h-10"
                />
              )}
            </FieldShell>
          </div>
        </details>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <button type="submit" disabled={running} className={`${buttonClass.primary} flex-1`}>
          {running && <CircleNotchIcon aria-hidden="true" size={18} className="motion-safe:animate-spin" />}
          {running ? runningLabel(input.template) : actionLabel(input.template)}
        </button>
        {running && (
          <button type="button" onClick={onCancel} className={buttonClass.secondary}>
            Cancel
          </button>
        )}
      </div>
    </form>
  );
}

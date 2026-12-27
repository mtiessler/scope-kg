import { PencilSimpleIcon } from "@phosphor-icons/react";
import { describeInput, scopePhrase } from "../../lib/templates";
import type { QueryInput } from "../../types";
import { buttonClass } from "../ui";

interface Props {
  input: QueryInput;
  /** The form holds edits that have not been run yet. */
  edited: boolean;
  onEdit: () => void;
}

/** Compact, sticky stand-in for the query form below 1024px once a query has run. */
export default function QuerySummaryBar({ input, edited, onEdit }: Props) {
  return (
    <div className="sticky top-0 z-20 border-b border-line bg-surface/95 pt-[env(safe-area-inset-top)] backdrop-blur-sm supports-[backdrop-filter]:bg-surface/90">
      <div className="mx-auto flex max-w-[1600px] items-center gap-3 px-4 py-2 sm:px-6">
        <div className="min-w-0 flex-1">
          <p className="truncate text-[15px] font-medium text-fg">{describeInput(input)}</p>
          {edited ? (
            <p className="truncate text-[13px] text-warn">The form has edits that have not been run</p>
          ) : (
            <p className="truncate text-[13px] text-fg-3">{scopePhrase(input)}</p>
          )}
        </div>
        <button type="button" onClick={onEdit} className={buttonClass.secondary} aria-controls="query-form-region">
          <PencilSimpleIcon aria-hidden="true" size={16} />
          Edit query
        </button>
      </div>
    </div>
  );
}

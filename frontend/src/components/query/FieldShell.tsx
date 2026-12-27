import type { ReactNode } from "react";
import { WarningCircleIcon } from "@phosphor-icons/react";

interface Props {
  id: string;
  label: string;
  required?: boolean;
  /** The label is already visible nearby (e.g. a disclosure summary); keep it for assistive technology only. */
  hideLabel?: boolean;
  help?: ReactNode;
  error?: string;
  /** Receives the ids the control should reference in `aria-describedby`. */
  children: (describedBy: string | undefined) => ReactNode;
}

/** Label, control, inline error, then help text. The error is referenced first. */
export default function FieldShell({ id, label, required, hideLabel, help, error, children }: Props) {
  const helpId = help ? `${id}-help` : undefined;
  const errorId = error ? `${id}-error` : undefined;
  const describedBy = [errorId, helpId].filter(Boolean).join(" ") || undefined;

  return (
    <div className="flex flex-col gap-1.5">
      <label htmlFor={id} className={`${hideLabel ? "sr-only" : "flex"} items-baseline justify-between gap-2 text-[14px] font-medium text-fg`}>
        {label}
        {!required && <span className="text-[13px] font-normal text-fg-3">Optional</span>}
      </label>
      {children(describedBy)}
      {error && (
        <p id={errorId} className="flex gap-1.5 text-[14px] text-danger">
          <WarningCircleIcon aria-hidden="true" size={18} weight="fill" className="mt-px shrink-0" />
          {error}
        </p>
      )}
      {help && (
        <p id={helpId} className="text-[13px] leading-snug text-fg-3">
          {help}
        </p>
      )}
    </div>
  );
}

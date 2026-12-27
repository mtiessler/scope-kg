import { useState, type ReactNode } from "react";
import { CheckIcon, CopyIcon } from "@phosphor-icons/react";
import { copyText } from "../lib/export";
import { STRENGTH_LABEL, STRENGTH_LEVEL, type StrengthView } from "../lib/retrieval";

/*
 * Small shared primitives. Touch targets are 44px below 1024px and may
 * shrink to 36–40px on desktop layouts.
 */

const base =
  "inline-flex shrink-0 items-center justify-center gap-2 rounded-md font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50";

export const buttonClass = {
  primary: `${base} min-h-11 px-4 text-[15px] bg-primary text-on-primary hover:bg-primary-hover lg:min-h-10`,
  secondary: `${base} min-h-11 px-3.5 text-[14px] border border-line-strong bg-surface text-fg hover:bg-subtle hover:border-fg-3 lg:min-h-9`,
  quiet: `${base} min-h-11 px-3 text-[14px] text-accent-fg hover:bg-accent-soft lg:min-h-9`,
  /** Repeated per-item action (e.g. on every document): accent text, smaller than `quiet`. */
  quietSm: `${base} min-h-11 px-3 text-[13px] text-accent-fg hover:bg-accent-soft lg:min-h-8`,
  /** Low-emphasis toolbar action: no border, secondary text, compact on desktop. */
  subtle: `${base} min-h-11 px-2.5 text-[13px] text-fg-2 hover:bg-subtle hover:text-fg lg:min-h-8`,
};

/** Icon-only button: 44px touch target, 36px on desktop. */
export const iconButtonClass =
  "grid size-11 shrink-0 place-items-center rounded-md text-fg-2 transition-colors hover:bg-subtle hover:text-fg disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-transparent lg:size-9";
/** Repeated per-item icon action (e.g. on every document): muted until hovered, 32px on desktop. */
export const iconButtonSmClass =
  "grid size-11 shrink-0 place-items-center rounded-md text-fg-3 transition-colors hover:bg-subtle hover:text-fg lg:size-8";

export function IconButton({
  label,
  onClick,
  disabled,
  pressed,
  children,
}: {
  label: string;
  onClick: () => void;
  disabled?: boolean;
  pressed?: boolean;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      aria-pressed={pressed}
      onClick={onClick}
      disabled={disabled}
      className={iconButtonClass}
    >
      {children}
    </button>
  );
}

/** Three-step meter. Always rendered next to its text label; never the only signal. */
export function StrengthMeter({ strength }: { strength: StrengthView }) {
  const level = STRENGTH_LEVEL[strength];
  const tone =
    strength === "strong" ? "bg-ok" : strength === "moderate" ? "bg-accent" : strength === "weak" ? "bg-warn" : "bg-line-strong";
  return (
    <span aria-hidden="true" className="inline-flex items-end gap-[3px]">
      {[1, 2, 3].map((i) => (
        <span
          key={i}
          className={`w-[5px] rounded-[1px] ${i <= level ? tone : "bg-line-strong/60"}`}
          style={{ height: 5 + i * 3 }}
        />
      ))}
    </span>
  );
}

export function StrengthBadge({ strength }: { strength: StrengthView }) {
  return (
    <span className="inline-flex items-center gap-2 text-[14px] text-fg">
      <StrengthMeter strength={strength} />
      <span>
        <span className="text-fg-3">Evidence strength: </span>
        <span className="font-medium">{STRENGTH_LABEL[strength]}</span>
      </span>
    </span>
  );
}

/**
 * Copy-to-clipboard button with a visible and announced confirmation.
 * `icon` / `iconSm` render it icon-only, with the label as name and tooltip.
 */
export function CopyButton({
  text,
  label,
  done = "Copied",
  variant = "secondary",
}: {
  text: () => string;
  label: string;
  done?: string;
  variant?: keyof typeof buttonClass | "icon" | "iconSm";
}) {
  const [copied, setCopied] = useState(false);
  const iconOnly = variant === "icon" || variant === "iconSm";
  const onClick = async () => {
    const ok = await copyText(text());
    if (ok) {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    }
  };
  if (iconOnly) {
    return (
      <button
        type="button"
        aria-label={label}
        title={copied ? done : label}
        className={variant === "icon" ? iconButtonClass : iconButtonSmClass}
        onClick={onClick}
      >
        {copied ? <CheckIcon aria-hidden="true" size={variant === "icon" ? 18 : 16} /> : <CopyIcon aria-hidden="true" size={variant === "icon" ? 18 : 16} />}
        <span className="sr-only" aria-live="polite">
          {copied ? done : ""}
        </span>
      </button>
    );
  }
  return (
    <button
      type="button"
      className={buttonClass[variant]}
      onClick={onClick}
    >
      {copied ? <CheckIcon aria-hidden="true" size={16} /> : <CopyIcon aria-hidden="true" size={16} />}
      <span aria-live="polite">{copied ? done : label}</span>
    </button>
  );
}

export function Kbd({ children }: { children: ReactNode }) {
  return (
    <kbd className="rounded-[4px] border border-line-strong bg-surface px-1 font-mono text-[12.5px] text-fg-2">
      {children}
    </kbd>
  );
}

/**
 * Keywords as separate chips, matching the retrieval panel. Keywords can
 * themselves contain commas ("history, ancient"), so they are never joined.
 */
export function KeywordChips({ keywords, label }: { keywords: string[]; label?: string }) {
  return (
    <ul aria-label={label} className="flex flex-wrap items-center gap-1">
      {keywords.map((k, i) => (
        <li key={`${k}-${i}`} className="rounded-[4px] bg-subtle px-1.5 py-px text-[13px] leading-snug text-fg-2">
          {k}
        </li>
      ))}
    </ul>
  );
}

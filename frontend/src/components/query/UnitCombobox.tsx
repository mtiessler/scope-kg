import { INSTITUTION } from "../../lib/institution";
import { forwardRef, useId, useLayoutEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { BuildingsIcon, XIcon } from "@phosphor-icons/react";
import { formatResultCount, formatUnitKind, searchUnits } from "../../lib/units";
import type { UnitEntry } from "../../types";

interface Props {
  id: string;
  index: UnitEntry[];
  loading: boolean;
  value: string;
  onChange: (value: string) => void;
  invalid: boolean;
  describedBy?: string;
  /** Technology transfer: show each unit's answer count; the index is already sorted by it. */
  showCounts?: boolean;
}

/**
 * Autocomplete over GET /units, following the WAI-ARIA 1.2 combobox pattern:
 * focus stays in the input, the active option is announced via
 * aria-activedescendant.
 */
const UnitCombobox = forwardRef<HTMLInputElement, Props>(function UnitCombobox(
  { id, index, loading, value, onChange, invalid, describedBy, showCounts = false },
  ref,
) {
  const listId = useId();
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);

  const options = useMemo(() => searchUnits(index, value, 8), [index, value]);
  const expanded = open && !loading && index.length > 0;
  const wrapRef = useRef<HTMLDivElement>(null);
  const placement = useListPlacement(wrapRef, expanded);
  const activeId = expanded && active >= 0 ? `${listId}-opt-${active}` : undefined;

  function choose(entry: UnitEntry) {
    onChange(entry.label);
    setOpen(false);
    setActive(-1);
  }

  function onKeyDown(e: React.KeyboardEvent<HTMLInputElement>) {
    switch (e.key) {
      case "ArrowDown":
        e.preventDefault();
        setOpen(true);
        setActive((i) => (options.length ? (i + 1) % options.length : -1));
        break;
      case "ArrowUp":
        e.preventDefault();
        setOpen(true);
        setActive((i) => (options.length ? (i <= 0 ? options.length - 1 : i - 1) : -1));
        break;
      case "Enter":
        if (expanded && active >= 0 && options[active]) {
          e.preventDefault();
          choose(options[active]);
        }
        break;
      case "Escape":
        if (expanded) {
          e.preventDefault();
          setOpen(false);
          setActive(-1);
        } else if (value) {
          onChange("");
        }
        break;
      case "Tab":
        setOpen(false);
        break;
    }
  }

  return (
    <div ref={wrapRef} className="relative">
      <BuildingsIcon
        aria-hidden="true"
        size={18}
        className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-fg-3"
      />
      <input
        ref={ref}
        id={id}
        name="unit"
        type="text"
        role="combobox"
        aria-autocomplete="list"
        aria-expanded={expanded}
        aria-controls={listId}
        aria-activedescendant={activeId}
        aria-invalid={invalid}
        aria-describedby={describedBy}
        autoComplete="off"
        spellCheck={false}
        placeholder={loading ? "Loading units…" : `All of ${INSTITUTION}`}
        value={value}
        onChange={(e) => {
          onChange(e.target.value);
          setOpen(true);
          setActive(-1);
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        onKeyDown={onKeyDown}
        className="h-11 w-full rounded-md border border-line-strong bg-surface pl-10 pr-12 text-[15px] text-fg placeholder:text-fg-3 aria-invalid:border-danger aria-invalid:border-2 lg:h-10 lg:pr-10"
      />
      {value && (
        <button
          type="button"
          aria-label="Clear unit"
          onClick={() => onChange("")}
          className="absolute right-0 top-0 grid size-11 place-items-center rounded-md text-fg-3 hover:text-fg lg:size-10"
        >
          <XIcon aria-hidden="true" size={16} />
        </button>
      )}
      <ul
        id={listId}
        role="listbox"
        aria-label={showCounts ? "Organisational units with technology-transfer results" : "Organisational units"}
        hidden={!expanded}
        style={placement}
        className="fixed z-30 overflow-y-auto overscroll-contain rounded-md border border-line-strong bg-surface py-1 shadow-[0_8px_24px_-8px_rgb(20_30_40/0.25)]"
      >
        {options.length === 0 ? (
          <li className="px-3 py-2.5 text-[14px] text-fg-3">
            {showCounts
              ? `No unit with technology-transfer results matches “${value.trim()}”.`
              : `No unit matches “${value.trim()}”.`}
          </li>
        ) : (
          options.map((entry, i) => (
            <li
              key={entry.id}
              id={`${listId}-opt-${i}`}
              role="option"
              aria-selected={i === active}
              onMouseDown={(e) => e.preventDefault()}
              onMouseEnter={() => setActive(i)}
              onClick={() => choose(entry)}
              className={`min-h-11 cursor-pointer px-3 py-2 ${i === active ? "bg-accent-soft" : ""}`}
            >
              <span className="flex min-w-0 items-baseline justify-between gap-3 text-[15px] text-fg">
                <span className="line-clamp-2 min-w-0 leading-snug">{entry.label}</span>
                {showCounts && entry.tech_transfer_count !== undefined && (
                  <span className="num shrink-0 whitespace-nowrap text-[13px] text-fg-2">
                    {formatResultCount(entry.tech_transfer_count)}
                  </span>
                )}
              </span>
              <span className="line-clamp-2 block text-[13px] leading-snug text-fg-3">
                {formatUnitKind(entry.kind)}
                {entry.path.length > 0 && `, ${entry.path[entry.path.length - 1]}`}
              </span>
            </li>
          ))
        )}
      </ul>
    </div>
  );
});

export default UnitCombobox;

/**
 * The list is fixed to the viewport so the sidebar's scroll container cannot
 * clip it. At least 28rem wide (wider than the field) but never wider than
 * the viewport minus 16px gutters; it opens upwards when there is more room
 * above than below.
 */
function useListPlacement(anchor: React.RefObject<HTMLDivElement | null>, open: boolean): CSSProperties | undefined {
  const [style, setStyle] = useState<CSSProperties>();
  useLayoutEffect(() => {
    if (!open) return;
    const place = () => {
      const el = anchor.current;
      if (!el) return;
      const r = el.getBoundingClientRect();
      const vw = document.documentElement.clientWidth;
      const vh = window.innerHeight;
      const width = Math.min(Math.max(r.width, 448), vw - 32);
      const left = Math.max(16, Math.min(r.left, vw - 16 - width));
      const below = vh - r.bottom - 16;
      const above = r.top - 16;
      const up = below < 240 && above > below;
      setStyle({
        left,
        width,
        maxHeight: Math.min(352, up ? above : below),
        ...(up ? { bottom: vh - r.top + 4 } : { top: r.bottom + 4 }),
      });
    };
    place();
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, [anchor, open]);
  return style;
}

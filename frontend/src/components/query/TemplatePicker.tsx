import { useRef } from "react";
import type { Template, TemplateDefinition } from "../../types";
import { TEMPLATE_ICON } from "../templateIcons";

interface Props {
  templates: TemplateDefinition[];
  value: Template;
  /**
   * `settle`: the change came from arrow keys, so the caller should wait for
   * the selection to settle before running. Click, Space and Enter run at once.
   */
  onChange: (id: Template, settle: boolean) => void;
}

const ARROWS = new Set(["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"]);

/**
 * Native radio group as compact rows: icon, name, and a one-line question.
 * Arrow keys move between options. The question line is the explanation;
 * there is no second description below the group.
 */
export default function TemplatePicker({ templates, value, onChange }: Props) {
  const viaArrow = useRef(false);

  return (
    <fieldset
      className="flex flex-col"
      onKeyDown={(e) => {
        const target = e.target as HTMLInputElement;
        if (target.name !== "template") return;
        if (ARROWS.has(e.key)) viaArrow.current = true;
        if (e.key === "Enter") {
          // Enter commits the focused question instead of submitting the form with a pending switch.
          e.preventDefault();
          onChange(target.value as Template, false);
        }
      }}
      onKeyUp={() => {
        viaArrow.current = false;
      }}
    >
      <legend className="mb-1.5 text-[14px] font-medium text-fg">Question</legend>
      <div className="flex flex-col overflow-hidden rounded-md border border-line bg-surface">
        {templates.map((t) => {
          const checked = t.id === value;
          const Icon = TEMPLATE_ICON[t.id];
          return (
            <label
              key={t.id}
              className={`relative flex min-h-11 cursor-pointer items-start gap-3 border-b border-line px-3 py-2.5 last:border-b-0 has-[:focus-visible]:outline-2 has-[:focus-visible]:-outline-offset-2 has-[:focus-visible]:outline-accent ${
                checked ? "bg-accent-soft" : "hover:bg-subtle"
              }`}
            >
              <input
                type="radio"
                name="template"
                value={t.id}
                checked={checked}
                onChange={() => {
                  const settle = viaArrow.current;
                  viaArrow.current = false;
                  onChange(t.id, settle);
                }}
                className="mt-[3px]"
              />
              <Icon aria-hidden="true" size={20} className={`mt-px shrink-0 ${checked ? "text-accent-fg" : "text-fg-3"}`} />
              <span className="flex min-w-0 flex-col">
                <span className={`text-[15px] font-medium leading-snug ${checked ? "text-accent-fg" : "text-fg"}`}>
                  {t.label}
                </span>
                <span className="text-[14px] leading-snug text-fg-2">{t.question}</span>
              </span>
            </label>
          );
        })}
      </div>
    </fieldset>
  );
}

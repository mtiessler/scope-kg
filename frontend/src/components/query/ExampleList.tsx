import { INSTITUTION } from "../../lib/institution";
import { actionLabel, EXAMPLE_QUERIES, exampleToInput } from "../../lib/templates";
import { TEMPLATE_ICON } from "../templateIcons";
import type { QueryInput, TemplateDefinition } from "../../types";

interface Props {
  templates: TemplateDefinition[];
  disabled: boolean;
  onRun: (input: QueryInput) => void;
  headingLevel?: "h2" | "h3";
}

/**
 * Queries from the thesis evaluation set as one list of runnable rows. Each
 * row reads as the action it runs ("Find experts in machine learning").
 */
export default function ExampleList({ templates, disabled, onRun, headingLevel = "h2" }: Props) {
  const Heading = headingLevel;
  const label = (id: string) => templates.find((t) => t.id === id)?.label ?? id;

  return (
    <section aria-labelledby="examples-heading" className="flex max-w-[72ch] flex-col gap-3">
      <Heading id="examples-heading" className="text-[15px] font-semibold text-fg">
        Example questions
      </Heading>
      <ul className="flex flex-col divide-y divide-line overflow-hidden rounded-md border border-line bg-surface">
        {EXAMPLE_QUERIES.map((example) => {
          const Icon = TEMPLATE_ICON[example.template];
          const action = example.topic ? `${actionLabel(example.template)} in ${example.topic}` : actionLabel(example.template);
          const scope = example.unit ?? `All of ${INSTITUTION}`;
          return (
            <li key={`${example.template}-${example.topic}-${example.unit}`}>
              <button
                type="button"
                disabled={disabled}
                aria-label={`Run example: ${action}, ${scope} (${label(example.template)})`}
                onClick={() => onRun(exampleToInput(example))}
                className="group flex min-h-11 w-full items-start gap-3 px-3 py-2.5 text-left transition-colors focus-visible:-outline-offset-2 hover:bg-accent-soft disabled:cursor-not-allowed disabled:opacity-60"
              >
                <Icon aria-hidden="true" size={16} className="mt-[3px] shrink-0 text-fg-3 group-hover:text-accent-fg" />
                <span className="min-w-0 flex-1">
                  <span className="block text-[15px] font-medium leading-snug text-fg">{action}</span>
                  <span className="block text-[13px] text-fg-3">{scope}</span>
                </span>
                <span className="mt-px shrink-0 text-[13px] font-medium text-accent-fg">Run</span>
              </button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

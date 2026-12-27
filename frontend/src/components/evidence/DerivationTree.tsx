import { useId, useState } from "react";
import { CaretRightIcon } from "@phosphor-icons/react";
import { baseFacts } from "../../lib/evidence";
import type { FactDict } from "../../types";
import FactRow from "./FactRow";
import RuleBlock from "./RuleBlock";

interface Props {
  facts: FactDict[];
  depth?: number;
}

/** Supporting facts of a derivation. Derived facts nest their own rule and facts. */
export default function DerivationTree({ facts, depth = 0 }: Props) {
  return (
    <ul className="flex flex-col divide-y divide-line border-y border-line">
      {facts.map((fact, i) => (
        <li key={`${fact.fact}-${i}`}>
          {fact.derivation ? (
            <DerivedFact fact={fact} depth={depth} />
          ) : (
            <FactRow fact={fact} />
          )}
        </li>
      ))}
    </ul>
  );
}

function DerivedFact({ fact, depth }: { fact: FactDict; depth: number }) {
  const [open, setOpen] = useState(depth === 0);
  const bodyId = useId();
  const derivation = fact.derivation!;
  const count = baseFacts(fact).length;

  return (
    <div>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={bodyId}
        onClick={() => setOpen((o) => !o)}
        className="-mx-2 flex min-h-11 w-[calc(100%+1rem)] items-start gap-2.5 rounded-md px-2 py-2.5 text-left hover:bg-subtle"
      >
        <CaretRightIcon
          aria-hidden="true"
          size={14}
          className={`mt-[3px] shrink-0 text-fg-3 transition-transform ${open ? "rotate-90" : ""}`}
        />
        <span className="min-w-0 flex-1">
          <span className="block break-words font-mono text-[13px] text-fg">{fact.fact}</span>
          <span className="mt-0.5 block text-[13px] text-fg-3">
            Derived by {derivation.rule_name} from {count} base {count === 1 ? "fact" : "facts"}
          </span>
        </span>
      </button>
      {open && (
        <div id={bodyId} className="ml-[7px] flex flex-col gap-3 border-l border-line-strong pb-3 pl-4">
          <RuleBlock derivation={derivation} fact={fact} compact />
          <DerivationTree facts={derivation.supporting_facts} depth={depth + 1} />
        </div>
      )}
    </div>
  );
}

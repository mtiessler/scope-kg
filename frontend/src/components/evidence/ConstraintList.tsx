import { CheckCircleIcon } from "@phosphor-icons/react";
import type { CheckedConstraint } from "../../types";

interface Props {
  constraints: CheckedConstraint[];
  /** Whether the applied rule contains a NOT literal at all. */
  ruleNegates: boolean;
}

/** Closed-world checks the reasoner verified as absent for this answer. Renders nothing when the rule has none. */
export default function ConstraintList({ constraints, ruleNegates }: Props) {
  if (constraints.length === 0) {
    return ruleNegates ? (
      <p className="text-[13px] text-fg-3">The rule requires a negative check, but the API did not report one for this answer.</p>
    ) : null;
  }

  return (
    <ul className="flex flex-col gap-2">
      {constraints.map((c) => (
        <li key={c.raw} className="flex gap-2.5">
          <CheckCircleIcon aria-hidden="true" size={16} weight="fill" className="mt-0.5 shrink-0 text-ok" />
          <span className="flex min-w-0 flex-col gap-0.5">
            <span className="text-[14px] text-fg">{c.summary}</span>
            <code className="break-words font-mono text-[13px] text-fg-3">{c.raw}</code>
          </span>
        </li>
      ))}
    </ul>
  );
}

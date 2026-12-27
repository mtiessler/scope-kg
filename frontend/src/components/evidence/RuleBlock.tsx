import { parseRule, ruleBindings, ruleGloss } from "../../lib/evidence";
import type { DerivationNode, FactDict } from "../../types";

interface Props {
  derivation: DerivationNode;
  fact: FactDict;
  /** Compact variant for nested derivations: no gloss, no bindings. */
  compact?: boolean;
}

/**
 * Renders a Datalog-style rule as readable logic:
 *
 *   expert_in(P, Q)
 *     if   authored_or_participated(P, D)
 *     and  keyword_match(D, Q)
 *     and  count(D) >= 2
 *
 * followed by the variable bindings for this answer.
 */
export default function RuleBlock({ derivation, fact, compact = false }: Props) {
  const rule = parseRule(derivation.rule_text);
  const gloss = compact ? undefined : ruleGloss(derivation.rule_name, derivation.rule_text);
  const bindings = rule && !compact ? ruleBindings(rule, fact) : [];

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <span className="text-[13px] text-fg-3">Rule</span>
        <code className="rounded-[4px] bg-subtle px-1.5 py-0.5 font-mono text-[13px] text-fg">
          {derivation.rule_name}
        </code>
      </div>
      {gloss && <p className="text-[14px] leading-relaxed text-fg-2">{gloss}</p>}

      {rule ? (
        <div
          className={`overflow-x-auto rounded-md border border-line font-mono text-[13px] leading-[1.75] ${
            compact ? "bg-transparent px-3 py-2" : "bg-subtle px-4 py-3"
          }`}
        >
          <div className="font-medium text-fg">{rule.head}</div>
          {rule.body.map((lit, i) => (
            <div key={`${lit.text}-${i}`} className="flex gap-3 pl-4">
              <span className="w-8 shrink-0 text-fg-3">{i === 0 ? "if" : "and"}</span>
              <span className="text-fg-2">
                {lit.negated && <span className="font-medium text-accent-fg">not </span>}
                {lit.text}
              </span>
            </div>
          ))}
        </div>
      ) : (
        <code className="block break-words rounded-md bg-subtle px-3 py-2 font-mono text-[13px]">
          {derivation.rule_text}
        </code>
      )}

      {bindings.length > 0 && (
        <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-[13px]">
          {bindings.map(([variable, value]) => (
            <div key={variable} className="contents">
              <dt className="font-mono text-fg-3">{variable} =</dt>
              <dd className="min-w-0 break-words text-fg">{value}</dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  );
}

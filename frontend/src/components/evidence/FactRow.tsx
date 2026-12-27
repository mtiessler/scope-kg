import { sourceLabel } from "../../lib/sources";
import type { FactDict } from "../../types";
import { KeywordChips } from "../ui";
import { useKeywordsFor } from "./keywordLookup";

/** A base fact: predicate, a readable reading of its arguments, and its source system. */
export default function FactRow({ fact }: { fact: FactDict }) {
  return (
    <div className="flex flex-col gap-1 py-2.5">
      <div className="flex items-center justify-between gap-3">
        <code className="font-mono text-[13px] text-fg-3">{fact.predicate}</code>
        <span className="shrink-0 text-[13px] text-fg-3">
          {fact.source ? sourceLabel(fact.source) : "Computed"}
          {fact.source_date && `, ${fact.source_date}`}
        </span>
      </div>
      <FactContent fact={fact} />
    </div>
  );
}

function FactContent({ fact }: { fact: FactDict }) {
  const a = fact.args.map(String);

  switch (fact.predicate) {
    case "kg_topic_evidence":
      return (
        <>
          <span className="text-[14px] leading-snug text-fg">{a[1]}</span>
          {a[2] && <FactKeywords title={a[1]} raw={a[2]} />}
        </>
      );
    case "retrieved_relevant_doc":
      return (
        <>
          <span className="text-[14px] leading-snug text-fg">{a[1]}</span>
          <span className="text-[13px] text-fg-3">Retrieved for the question, linked to {a[0]}</span>
        </>
      );
    case "authored":
      return (
        <>
          <span className="text-[14px] leading-snug text-fg">{a[1]}</span>
          <span className="text-[13px] text-fg-3">Author: {a[0]}</span>
        </>
      );
    case "invented":
      return (
        <>
          <span className="text-[14px] leading-snug text-fg">{a[1]}</span>
          <span className="text-[13px] text-fg-3">Inventor: {a[0]}</span>
        </>
      );
    case "publication_before_patent":
      return (
        <span className="text-[14px] text-fg">
          Publication year <span className="tabular-nums">{a[2]}</span>, patent year{" "}
          <span className="tabular-nums">{a[3]}</span>
        </span>
      );
    default:
      return <code className="break-words font-mono text-[13px] text-fg">{fact.fact}</code>;
  }
}

/**
 * The fact stores its keywords as one comma-joined argument, and keywords can
 * contain commas themselves. Show the document's keyword list from the ranking
 * report when available; otherwise the argument verbatim, quoted, unsplit.
 */
function FactKeywords({ title, raw }: { title: string; raw: string }) {
  const list = useKeywordsFor(title);
  return (
    <span className="flex flex-wrap items-center gap-x-1.5 gap-y-1 text-[13px] text-fg-3">
      <span>Matched keywords</span>
      {list && list.length > 0 ? (
        <KeywordChips keywords={list} label="Matched keywords" />
      ) : (
        <code className="break-words font-mono text-fg-2">“{raw}”</code>
      )}
    </span>
  );
}

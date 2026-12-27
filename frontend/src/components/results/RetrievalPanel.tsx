import {
  GraphIcon,
  InfoIcon,
  MagnifyingGlassIcon,
  SealCheckIcon,
  WarningIcon,
} from "@phosphor-icons/react";
import type { ReactNode } from "react";
import { MATCH_LABEL, STRATEGY_LABEL, type RetrievalView } from "../../lib/retrieval";
import type { KeywordSuggestion } from "../../types";
import { buttonClass, StrengthBadge } from "../ui";

const fmt = new Intl.NumberFormat("en-GB");

type Tone = "ok" | "info" | "warn";

const TONE: Record<Tone, string> = {
  ok: "border-line bg-surface",
  info: "border-line bg-surface",
  warn: "border-warn-line bg-warn-soft",
};

function headline(r: RetrievalView): { tone: Tone; icon: ReactNode; title: string } {
  if (r.strategy === "graph_pattern") {
    return { tone: "info", icon: <GraphIcon size={18} className="text-accent" />, title: "Direct graph pattern" };
  }
  if (r.strategy === "fallback_retrieval") {
    return {
      tone: "warn",
      icon: <WarningIcon size={18} weight="fill" className="text-warn" />,
      title: "Unverified full-text search results",
    };
  }
  if (r.match_quality === "partial") {
    return {
      tone: "warn",
      icon: <WarningIcon size={18} weight="fill" className="text-warn" />,
      title: "Only part of the topic is in the graph",
    };
  }
  if (r.evidence_strength === "weak") {
    return {
      tone: "warn",
      icon: <WarningIcon size={18} weight="fill" className="text-warn" />,
      title: "Knowledge-graph match with thin evidence",
    };
  }
  if (r.match_quality === "exact") {
    return {
      tone: "ok",
      icon: <SealCheckIcon size={18} weight="fill" className="text-ok" />,
      title: "Exact match in the knowledge graph",
    };
  }
  if (r.match_quality === "narrower") {
    return {
      tone: "info",
      icon: <InfoIcon size={18} weight="fill" className="text-accent" />,
      title: "Matched more specific graph keywords",
    };
  }
  return { tone: "info", icon: <InfoIcon size={18} className="text-accent" />, title: STRATEGY_LABEL[r.strategy] };
}

interface Props {
  retrieval: RetrievalView;
  onUseKeyword: (keyword: string) => void;
}

/**
 * The first thing above every answer list: how the topic was matched, how
 * strong that makes the evidence, and what to try instead.
 */
export default function RetrievalPanel({ retrieval: r, onUseKeyword }: Props) {
  const h = headline(r);
  return (
    <section
      aria-labelledby="retrieval-heading"
      className={`flex flex-col gap-2.5 rounded-md border px-4 py-3.5 ${TONE[h.tone]}`}
    >
      <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-2">
        <h3 id="retrieval-heading" className="flex items-start gap-2 text-[15px] font-semibold leading-snug text-fg">
          <span aria-hidden="true" className="mt-0.5 shrink-0">
            {h.icon}
          </span>
          {h.title}
        </h3>
        <StrengthBadge strength={r.evidence_strength} />
      </div>

      <p className="max-w-[75ch] text-[14px] leading-normal text-fg-2">{r.evidence_strength_basis}</p>

      <KeywordSummary r={r} />

      {r.unmatched_topic_terms.length > 0 && r.strategy === "exact_kg_match" && (
        <p className="text-[14px] text-fg-2">
          Not found as a graph keyword: <TermList terms={r.unmatched_topic_terms} />
        </p>
      )}

      {r.warnings.filter((w) => w.code !== "fallback_retrieval" && w.code !== "partial_topic_match").length > 0 && (
        <ul className="flex flex-col gap-1.5">
          {r.warnings
            .filter((w) => w.code !== "fallback_retrieval" && w.code !== "partial_topic_match")
            .map((w) => (
              <li key={w.code} className="flex gap-2 text-[14px] text-fg">
                <WarningIcon aria-hidden="true" size={16} className="mt-[3px] shrink-0 text-warn" />
                <span>{w.message}</span>
              </li>
            ))}
        </ul>
      )}

      {r.suggestions.length > 0 && <Suggestions items={r.suggestions} onUse={onUseKeyword} />}
    </section>
  );
}

/** Matched graph keywords as compact chips (keyword and document count); the full table is in the query details. */
function KeywordSummary({ r }: { r: RetrievalView }) {
  if (r.strategy !== "exact_kg_match" || r.matched_keywords.length === 0) return null;
  const shown = r.matched_keywords.slice(0, 4);
  const rest = r.matched_keyword_total - shown.length;
  const KIND: Record<string, string> = { exact: "exact", narrower: "more specific", partial: "partial" };
  const kinds = [...new Set(r.matched_keywords.map((k) => KIND[k.match] ?? k.match))];
  return (
    <div className="flex flex-col gap-1.5 text-[13px]">
      <p className="text-fg-3">
        {fmt.format(r.matched_keyword_total)} matched {r.matched_keyword_total === 1 ? "keyword" : "keywords"} ({kinds.join(" or ")})
        and their document counts
      </p>
      <ul className="flex flex-wrap items-center gap-1.5">
        {shown.map((k) => (
          <li
            key={k.keyword}
            title={`${MATCH_LABEL[k.match]}, ${fmt.format(k.document_count)} ${k.document_count === 1 ? "document" : "documents"}`}
            className="flex items-baseline gap-1.5 rounded-[4px] bg-subtle px-2 py-0.5"
          >
            <span className={k.match === "exact" ? "font-medium text-fg" : "text-fg"}>{k.keyword}</span>
            <span className="num text-fg-3">
              <span className="sr-only">{MATCH_LABEL[k.match]}, </span>
              {fmt.format(k.document_count)}
            </span>
          </li>
        ))}
        {rest > 0 && <li className="px-0.5 text-fg-3">and {fmt.format(rest)} more</li>}
      </ul>
    </div>
  );
}

export function TermList({ terms }: { terms: string[] }) {
  return (
    <>
      {terms.map((t, i) => (
        <span key={t}>
          {i > 0 && ", "}
          <span className="font-medium text-fg">“{t}”</span>
        </span>
      ))}
    </>
  );
}

export function Suggestions({
  items,
  onUse,
  title = "Try an existing graph keyword instead",
}: {
  items: KeywordSuggestion[];
  onUse: (keyword: string) => void;
  title?: string;
}) {
  return (
    <div className="flex flex-col gap-2">
      <p className="text-[14px] font-medium text-fg">{title}</p>
      <ul className="flex flex-wrap gap-2">
        {items.map((s) => (
          <li key={s.keyword}>
            <button
              type="button"
              onClick={() => onUse(s.keyword)}
              className={`${buttonClass.secondary} font-normal`}
              aria-label={`Search for ${s.keyword} (${s.document_count} documents, ${s.reason === "similar_spelling" ? "similar spelling" : "shares a term"})`}
            >
              <MagnifyingGlassIcon aria-hidden="true" size={16} className="text-fg-3" />
              <span className="font-medium">{s.keyword}</span>
              <span className="num text-[13px] text-fg-3">{fmt.format(s.document_count)} {s.document_count === 1 ? "document" : "documents"}</span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

import { useState } from "react";
import { CaretRightIcon } from "@phosphor-icons/react";
import { parseKeywordNote, queryLevelNotes } from "../../lib/evidence";
import { MATCH_LABEL, STRATEGY_LABEL, retrievalFor } from "../../lib/retrieval";
import { sourceLabel } from "../../lib/sources";
import type { QueryResponse } from "../../types";

const fmt = new Intl.NumberFormat("en-GB");

/**
 * Retrieval internals for auditors. Collapsed by default, no nested scroll
 * areas. When the retrieval panel is on screen, the match type and quality it
 * already states are left out here.
 */
export default function QueryDetails({ result, retrievalShown }: { result: QueryResponse; retrievalShown: boolean }) {
  const r = retrievalFor(result);
  const notes = queryLevelNotes(result.negative_constraints_checked);
  const [allSeeds, setAllSeeds] = useState(false);
  const [allKeywords, setAllKeywords] = useState(false);
  const seeds = allSeeds ? result.seed_entities : result.seed_entities.slice(0, 8);
  const keywords = allKeywords ? r.matched_keywords : r.matched_keywords.slice(0, 10);

  return (
    <details className="group rounded-md border border-line bg-surface">
      <summary className="flex min-h-11 cursor-pointer select-none items-center gap-2 px-4 py-2 text-[14px] text-fg-2 hover:text-fg">
        <CaretRightIcon aria-hidden="true" size={14} className="shrink-0 transition-transform group-open:rotate-90" />
        <h3 className="text-[14px] font-medium">How this query was processed</h3>
      </summary>

      <div className="grid gap-6 border-t border-line px-4 py-4 text-[14px] md:grid-cols-2">
        <div className="flex flex-col gap-5">
          <Block title="Retrieval">
            <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5">
              {!retrievalShown && (
                <>
                  <dt className="text-fg-3">Match</dt>
                  <dd>{STRATEGY_LABEL[r.strategy]}</dd>
                </>
              )}
              {!retrievalShown && r.match_quality && (
                <>
                  <dt className="text-fg-3">Best match</dt>
                  <dd>{MATCH_LABEL[r.match_quality]}</dd>
                </>
              )}
              {r.fallback_reason && r.fallback_detail && (
                <>
                  <dt className="text-fg-3">Why full-text search</dt>
                  <dd>{r.fallback_detail}</dd>
                </>
              )}
              {r.expert_threshold_applied != null && (
                <>
                  <dt className="text-fg-3">Minimum documents</dt>
                  <dd className="num">
                    {r.expert_threshold_applied}
                    {r.expert_threshold_requested != null && r.expert_threshold_requested !== r.expert_threshold_applied && (
                      <span className="text-warn"> (requested {r.expert_threshold_requested})</span>
                    )}
                  </dd>
                </>
              )}
              {r.unit_requested && (
                <>
                  <dt className="text-fg-3">Unit filter</dt>
                  <dd>{r.unit_filter_applied === false ? "Not applied" : "Applied"}</dd>
                </>
              )}
              {r.coauthorship_check && (
                <>
                  <dt className="text-fg-3">Co-authorship checked in</dt>
                  <dd>{r.coauthorship_check === "whole_graph" ? "Whole graph" : "Retrieved documents only"}</dd>
                </>
              )}
            </dl>
            {r.inferred && (
              <p className="mt-2 text-[13px] text-fg-3">Inferred from the rule names; this server version reports no retrieval details.</p>
            )}
          </Block>

          <Block title="Graph searched">
            <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5">
              <dt className="text-fg-3">Starting points found by search</dt>
              <dd className="num">{fmt.format(result.subgraph.seed_entity_count)}</dd>
              <dt className="text-fg-3">Graph nodes examined</dt>
              <dd className="num">{fmt.format(result.subgraph.node_count)}</dd>
              <dt className="text-fg-3">Relationships examined</dt>
              <dd className="num">{fmt.format(result.subgraph.relationship_count)}</dd>
              <dt className="text-fg-3">Facts derived on the way</dt>
              <dd className="num">{fmt.format(result.intermediate_facts.length)}</dd>
              <dt className="text-fg-3">Graph paths returned</dt>
              <dd className="num">{fmt.format(result.supporting_paths.length)}</dd>
            </dl>
          </Block>

          <Block title="Sources consulted">
            {result.provenance.length === 0 ? (
              <p className="text-fg-3">None reported.</p>
            ) : (
              <ul className="flex flex-wrap gap-1.5">
                {result.provenance.map((p) => (
                  <li key={`${p.source}-${p.date ?? ""}`} className="rounded-[4px] border border-line px-2 py-0.5 text-fg-2">
                    {sourceLabel(p.source)}
                    {p.date && <span className="text-fg-3"> ({p.date})</span>}
                  </li>
                ))}
              </ul>
            )}
          </Block>

          {r.matched_keywords.length === 0 &&
            notes.map((note) => {
              const parsed = parseKeywordNote(note);
              return (
                <Block key={note} title={parsed ? parsed.label : "Note"}>
                  <p className="leading-relaxed text-fg-2">{parsed ? parsed.items.join(", ") : note}</p>
                </Block>
              );
            })}

          <Block title="Search text">
            <p className="break-words font-mono text-[13px] text-fg-2">{result.question}</p>
          </Block>
        </div>

        <div className="flex flex-col gap-5">
          {r.matched_keywords.length > 0 && (
            <Block title={`Matched graph keywords (${fmt.format(r.matched_keyword_total)})`}>
              <table className="w-full text-left">
                <thead className="text-[13px] text-fg-3">
                  <tr>
                    <th className="py-1 pr-3 font-normal">Keyword</th>
                    <th className="py-1 pr-3 font-normal">Match</th>
                    <th className="py-1 text-right font-normal">Documents</th>
                  </tr>
                </thead>
                <tbody>
                  {keywords.map((k) => (
                    <tr key={k.keyword} className="border-t border-line">
                      <td className="py-1.5 pr-3 break-words">{k.keyword}</td>
                      <td className="py-1.5 pr-3 text-fg-2">{MATCH_LABEL[k.match]}</td>
                      <td className="num py-1.5 text-right">{fmt.format(k.document_count)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {r.matched_keywords.length > 10 && (
                <ToggleMore open={allKeywords} onToggle={() => setAllKeywords((v) => !v)} total={r.matched_keywords.length} />
              )}
              {r.matched_keyword_total > r.matched_keywords.length && (
                <p className="mt-1 text-[13px] text-fg-3">
                  Showing the first {r.matched_keywords.length} of {fmt.format(r.matched_keyword_total)}.
                </p>
              )}
            </Block>
          )}

          <Block title={`Starting points (${result.seed_entities.length})`}>
            <ol className="flex flex-col gap-1.5">
              {seeds.map((e) => (
                <li key={e.id} className="grid grid-cols-[1fr_auto] gap-3">
                  <span className="min-w-0">
                    <span className="block break-words text-fg">{e.label}</span>
                    <span className="text-[13px] capitalize text-fg-3">{e.entity_type}</span>
                  </span>
                  <span className="num font-mono text-[13px] text-fg-3" title="Search score">
                    {e.score.toFixed(2)}
                  </span>
                </li>
              ))}
            </ol>
            {result.seed_entities.length > 8 && (
              <ToggleMore open={allSeeds} onToggle={() => setAllSeeds((v) => !v)} total={result.seed_entities.length} />
            )}
          </Block>
        </div>
      </div>
    </details>
  );
}

function ToggleMore({ open, onToggle, total }: { open: boolean; onToggle: () => void; total: number }) {
  return (
    <button
      type="button"
      aria-expanded={open}
      onClick={onToggle}
      className="mt-2 min-h-11 text-[14px] font-medium text-accent-fg underline-offset-2 hover:underline lg:min-h-8"
    >
      {open ? "Show fewer" : `Show all ${total}`}
    </button>
  );
}

function Block({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div>
      <h4 className="mb-2 text-[14px] font-semibold text-fg">{title}</h4>
      {children}
    </div>
  );
}

import { useRef } from "react";
import { ArrowDownIcon, BookmarkSimpleIcon } from "@phosphor-icons/react";
import { countPhrase, expertFacts, patentLink, personDocCount, rankingFor, yearRange } from "../../lib/ranking";
import type { FactDict, QueryResponse } from "../../types";
import { andList, displayTitle, yearSpan } from "../../lib/text";
import { ANSWER_ICON } from "../templateIcons";
import { Kbd } from "../ui";

interface Props {
  result: QueryResponse;
  /** Indices to show (all answers, or the shortlist). */
  indices: number[];
  selected: number | null;
  onSelect: (index: number) => void;
  /** In master-detail mode, moving with the arrow keys also changes the evidence shown. */
  selectOnFocus: boolean;
  shortlist: Set<number>;
  onToggleShortlist: (index: number) => void;
  /** Answers came from the full-text fallback. */
  unverified: boolean;
}

/**
 * Latent-collaboration answers are ranked by combined documents, so one
 * well-published person often anchors several pairs in a row. Consecutive
 * pairs that share the first person are drawn under one header naming that
 * person once; every row stays its own button with the full pair as its name.
 *
 * Runs are compared on the stored name from the ranking report: two people
 * can share a display name and must not be merged under one header.
 */
function firstPersonKey(result: QueryResponse, index: number): string {
  return rankingFor(result, index)?.people[0]?.name ?? String(result.answers[index].args[0]);
}

function groupLeads(result: QueryResponse, indices: number[]): Map<number, number> {
  const leads = new Map<number, number>();
  let k = 0;
  while (k < indices.length) {
    const first = result.answers[indices[k]];
    const firstKey = firstPersonKey(result, indices[k]);
    let end = k + 1;
    if (first.predicate === "latent_collab") {
      while (
        end < indices.length &&
        result.answers[indices[end]].predicate === "latent_collab" &&
        firstPersonKey(result, indices[end]) === firstKey
      ) {
        end++;
      }
    }
    if (end - k > 1) leads.set(indices[k], end - k);
    for (let j = k + 1; j < end; j++) leads.set(indices[j], 0);
    k = end;
  }
  return leads;
}

export default function AnswerList({
  result,
  indices,
  selected,
  onSelect,
  selectOnFocus,
  shortlist,
  onToggleShortlist,
  unverified,
}: Props) {
  const listRef = useRef<HTMLOListElement>(null);
  const groups = groupLeads(result, indices);

  function onKeyDown(e: React.KeyboardEvent<HTMLOListElement>) {
    const target = e.target as HTMLElement;
    if (!target.dataset.row) return;
    const buttons = [...(listRef.current?.querySelectorAll<HTMLButtonElement>("button[data-row]") ?? [])];
    const pos = buttons.indexOf(target as HTMLButtonElement);
    const moves: Record<string, number> = {
      ArrowDown: pos + 1,
      ArrowUp: pos - 1,
      Home: 0,
      End: buttons.length - 1,
    };
    if (!(e.key in moves) || buttons.length === 0) return;
    e.preventDefault();
    const next = buttons[(moves[e.key] + buttons.length) % buttons.length];
    next.focus();
    if (selectOnFocus) onSelect(Number(next.dataset.row));
  }

  return (
    <div className="rounded-md border border-line bg-surface">
      <div className="flex items-center justify-between gap-3 border-b border-line px-4 py-2.5">
        <h3 className={`text-[14px] font-semibold ${unverified ? "text-warn" : "text-fg"}`}>
          {unverified ? "Unverified answers from full-text search" : "Ranked answers"}
        </h3>
        <span className="hidden text-[13px] text-fg-3 lg:inline">
          <Kbd>↑</Kbd> <Kbd>↓</Kbd> to move
        </span>
      </div>
      <ol ref={listRef} onKeyDown={onKeyDown} className="divide-y divide-line">
        {indices.map((i) => {
          const answer = result.answers[i];
          const isSelected = selected === i;
          const listed = shortlist.has(i);
          const TypeIcon = ANSWER_ICON[answer.predicate] ?? ANSWER_ICON.expert_in;
          // Size of the group this row starts, 0 inside a group, undefined when ungrouped.
          const group = groups.get(i);
          const grouped = group !== undefined;
          const row = (
            <li key={answer.fact} className={`flex items-stretch ${isSelected ? "bg-accent-soft" : ""}`}>
              <button
                type="button"
                data-row={i}
                aria-current={isSelected ? "true" : undefined}
                onClick={() => onSelect(i)}
                className={`flex min-w-0 flex-1 gap-3 py-3 pl-4 pr-1 text-left focus-visible:-outline-offset-2 ${
                  isSelected ? "" : "hover:bg-subtle"
                }`}
              >
                <span className={`num w-6 shrink-0 pt-px text-[14px] ${isSelected ? "font-semibold text-accent-fg" : "text-fg-3"}`}>
                  <span className="sr-only">Rank </span>
                  {i + 1}
                </span>
                <span className="flex min-w-0 flex-1 items-start gap-2">
                  <TypeIcon
                    aria-hidden="true"
                    size={16}
                    className={`mt-[2px] shrink-0 ${isSelected ? "text-accent-fg" : "text-fg-3"}`}
                  />
                  <span className="min-w-0 flex-1">
                    <AnswerSummary answer={answer} result={result} index={i} grouped={grouped} unverified={unverified} />
                  </span>
                </span>
              </button>
              <div className="flex shrink-0 items-start pr-2 pt-2">
                <button
                  type="button"
                  aria-pressed={listed}
                  aria-label={`Shortlist answer ${i + 1}`}
                  title={listed ? "Remove from shortlist" : "Add to shortlist"}
                  onClick={() => onToggleShortlist(i)}
                  className="grid size-11 place-items-center rounded-md text-fg-3 hover:bg-subtle hover:text-fg aria-pressed:text-accent lg:size-9"
                >
                  <BookmarkSimpleIcon aria-hidden="true" size={18} weight={listed ? "fill" : "regular"} />
                </button>
              </div>
            </li>
          );
          if (!group) return row;
          return [<GroupHeader key={`group-${answer.fact}`} result={result} index={i} unverified={unverified} />, row];
        })}
      </ol>
    </div>
  );
}

/**
 * The shared first person of a run of pairs, named once. Hidden from
 * assistive technology: each row below already carries the full pair.
 */
function GroupHeader({
  result,
  index,
  unverified,
}: {
  result: QueryResponse;
  index: number;
  unverified: boolean;
}) {
  const answer = result.answers[index];
  const r = rankingFor(result, index);
  const person = r?.people[0];
  const docs = personDocCount(person, expertFacts(answer)[0]);
  return (
    <li aria-hidden="true" className="flex items-baseline gap-3 bg-subtle/60 py-2 pl-4 pr-4">
      <span className="w-6 shrink-0" />
      <span className="min-w-0 flex-1 pl-6">
        <span className="block break-words text-[15px] font-semibold leading-snug text-fg">{String(answer.args[0])}</span>
        <span className="block text-[13px] text-fg-3">
          {docs && <span className="num">{countPhrase(docs, yearRange(person), unverified)}</span>}
        </span>
      </span>
    </li>
  );
}

function AnswerSummary({
  answer,
  result,
  index,
  grouped,
  unverified,
}: {
  answer: FactDict;
  result: QueryResponse;
  index: number;
  /** Row sits under a group header naming the first person. */
  grouped: boolean;
  unverified: boolean;
}) {
  const args = answer.args.map(String);
  const r = rankingFor(result, index);

  if (answer.predicate === "expert_in") {
    const person = r?.people[0];
    const docs = personDocCount(person, answer);
    return (
      <>
        <span className="block break-words text-[15px] font-medium leading-snug text-fg">{args[0]}</span>
        {docs && <span className="num mt-0.5 block text-[14px] text-fg-2">{countPhrase(docs, yearRange(person), unverified)}</span>}
      </>
    );
  }

  if (answer.predicate === "latent_collab") {
    const experts = expertFacts(answer);
    const people = [0, 1].map((k) => ({
      name: args[k],
      docs: personDocCount(r?.people[k], experts[k]),
      years: yearRange(r?.people[k]),
    }));
    if (grouped) {
      const partner = people[1];
      return (
        <>
          <span className="block break-words text-[15px] leading-snug text-fg">
            <span className="sr-only">{people[0].name} </span>
            <span className="text-fg-3">and </span>
            <span className="font-medium">{partner.name}</span>
          </span>
          {partner.docs && (
            <span className="num mt-0.5 block text-[14px] text-fg-2">{countPhrase(partner.docs, partner.years, unverified)}</span>
          )}
        </>
      );
    }
    return (
      <span className="flex flex-col gap-1.5">
        {people.map((p, k) => (
          <span key={p.name + k} className="block">
            <span className="block break-words text-[15px] leading-snug text-fg">
              {k === 1 && <span className="text-fg-3">and </span>}
              <span className="font-medium">{p.name}</span>
            </span>
            {p.docs && <span className="num block text-[14px] text-fg-2">{countPhrase(p.docs, p.years, unverified)}</span>}
          </span>
        ))}
      </span>
    );
  }

  if (answer.predicate === "influences") {
    const link = patentLink(result, index);
    const years = link ? yearSpan(link.publication.year, link.patent.year) : null;
    const patent = displayTitle(args[1]);
    return (
      <>
        <span className="line-clamp-2 break-words text-[15px] font-medium leading-snug text-fg">{args[0]}</span>
        {/* Pulled into the row's icon column (16px icon + 8px gap) so the arrow sits under the publication icon. */}
        <span className="-ml-6 mt-1 flex gap-2 text-[14px] text-fg-2">
          <ArrowDownIcon aria-hidden="true" size={16} className="mt-[2px] shrink-0 text-fg-3" />
          <span className="line-clamp-2 break-words" title={patent !== args[1] ? args[1] : undefined}>
            <span className="sr-only">preceded patent </span>
            {patent}
          </span>
        </span>
        {link && (link.people.length > 0 || years) && (
          <span className="mt-1 block text-[14px] text-fg-3">
            {link.people.length > 0 && <>Via {andList(link.people)}</>}
            {years && (
              <span className="num">
                {link.people.length ? ", " : ""}
                {years}
              </span>
            )}
          </span>
        )}
      </>
    );
  }

  return <code className="block break-words font-mono text-[14px] text-fg">{answer.fact}</code>;
}

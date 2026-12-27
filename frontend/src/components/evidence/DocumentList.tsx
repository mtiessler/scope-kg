import { useState } from "react";
import { ArrowSquareOutIcon } from "@phosphor-icons/react";
import { doiUrl, documentReference } from "../../lib/export";
import { docMatch } from "../../lib/match";
import { displayTitle } from "../../lib/text";
import type { EvidenceDocument } from "../../types";
import { CopyButton, iconButtonSmClass, KeywordChips } from "../ui";

const TYPE_NOUN: Record<string, string> = {
  publication: "publication",
  project: "project",
  patent: "patent",
};

/** "2024 publication", "Patent": one phrase instead of a separator chain. */
export function documentKind(doc: EvidenceDocument): string | null {
  const noun = TYPE_NOUN[doc.type] ?? (doc.type === "document" ? "document" : doc.type);
  return doc.year ? `${doc.year} ${noun}` : noun.charAt(0).toUpperCase() + noun.slice(1);
}

/** Title in display case; the stored title stays available as a tooltip when it differs. */
export function DocumentTitle({ title, className }: { title: string; className: string }) {
  const shown = displayTitle(title);
  return (
    <p className={className} title={shown !== title ? title : undefined}>
      {shown}
    </p>
  );
}

/**
 * Icon actions a record's data supports: open by DOI when the API returned
 * one, and copy a plain reference. No link is invented.
 */
export function DocumentActions({ doc }: { doc: EvidenceDocument }) {
  const url = doiUrl(doc.doi);
  if (!doc.title) return null;
  return (
    <span className="-my-1.5 -mr-2 flex shrink-0">
      {url && (
        <a
          href={url}
          target="_blank"
          rel="noopener noreferrer"
          aria-label={`Open “${doc.title}” via DOI (opens in a new tab)`}
          title="Open via DOI"
          className={iconButtonSmClass}
        >
          <ArrowSquareOutIcon aria-hidden="true" size={16} />
        </a>
      )}
      <CopyButton variant="iconSm" text={() => documentReference(doc)} label="Copy reference" done="Reference copied" />
    </span>
  );
}

/**
 * A source record: title with its actions, then kind and year. Keywords are
 * shown only when the document matched through an expanded keyword rather
 * than the topic itself; an exact match needs no annotation.
 */
export function DocumentItem({ doc, exact }: { doc: EvidenceDocument; exact: Set<string> }) {
  const kind = documentKind(doc);
  const match = docMatch(doc, exact);
  return (
    <li className="flex flex-col gap-1 py-2.5">
      <div className="flex items-start gap-2">
        <DocumentTitle title={doc.title} className="min-w-0 flex-1 break-words text-[14px] leading-snug text-fg" />
        <DocumentActions doc={doc} />
      </div>
      {kind && <p className="num text-[13px] text-fg-3">{kind}</p>}
      {match.kind === "expanded" && (
        <div className="flex flex-wrap items-center gap-x-1.5 gap-y-1 text-[13px] text-fg-3">
          <span>Matched via</span>
          <KeywordChips keywords={match.via} label="Matched keywords" />
        </div>
      )}
    </li>
  );
}

const PREVIEW = 2;
const fmt = new Intl.NumberFormat("en-GB");

/** The first two documents, with the rest one click away. */
export default function DocumentList({
  docs,
  exact,
  total,
}: {
  docs: EvidenceDocument[];
  exact: Set<string>;
  /** All documents behind the person; the API lists only some of them. */
  total: number | null;
}) {
  const [all, setAll] = useState(false);
  if (docs.length === 0) return <p className="text-[14px] text-fg-3">No documents were listed for this answer.</p>;
  const shown = all ? docs : docs.slice(0, PREVIEW);
  const hidden = docs.length - PREVIEW;
  const of = Math.max(total ?? 0, docs.length);
  return (
    <div className="flex flex-col">
      {of > shown.length && (
        <p className="num text-[13px] text-fg-3">
          Showing {shown.length} of {fmt.format(of)} documents.
        </p>
      )}
      <ul className="flex flex-col divide-y divide-line">
        {shown.map((d, i) => (
          <DocumentItem key={`${d.id || d.title}-${i}`} doc={d} exact={exact} />
        ))}
      </ul>
      {hidden > 0 && (
        <button
          type="button"
          aria-expanded={all}
          onClick={() => setAll((v) => !v)}
          className="min-h-11 self-start text-[14px] font-medium text-accent-fg underline-offset-2 hover:underline lg:min-h-8"
        >
          {all ? "Show fewer" : `Show ${hidden} more`}
        </button>
      )}
    </div>
  );
}

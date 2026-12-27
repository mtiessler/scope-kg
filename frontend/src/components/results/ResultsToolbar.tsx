import { useRef } from "react";
import { BookmarkSimpleIcon, DownloadSimpleIcon } from "@phosphor-icons/react";
import { download, evidenceJson, evidenceMarkdown, fileStem } from "../../lib/export";
import type { QueryRun } from "../../types";
import { buttonClass, CopyButton } from "../ui";

interface Props {
  run: QueryRun;
  shortlist: Set<number>;
  shortlistOnly: boolean;
  onShortlistOnly: (on: boolean) => void;
}

/** Share, export and shortlist actions. Exports contain only fields the API returned. */
export default function ResultsToolbar({ run, shortlist, shortlistOnly, onShortlistOnly }: Props) {
  const exportRef = useRef<HTMLDetailsElement>(null);
  const picked = shortlist.size > 0 ? [...shortlist].sort((a, b) => a - b) : undefined;
  const scopeText = picked ? `${picked.length} shortlisted` : "all answers";
  const close = () => {
    if (exportRef.current) exportRef.current.open = false;
  };

  return (
    <div className="-mx-2.5 flex shrink-0 flex-wrap items-center md:mx-0 md:-mr-2.5">
      <CopyButton variant="subtle" text={() => window.location.href} label="Copy link" done="Link copied" />

      <details ref={exportRef} className="relative">
        <summary className={`${buttonClass.subtle} cursor-pointer`}>
          <DownloadSimpleIcon aria-hidden="true" size={16} />
          Export
        </summary>
        <div className="absolute left-0 z-20 md:left-auto md:right-0 mt-1 flex w-64 flex-col rounded-md border border-line-strong bg-surface p-1 shadow-[0_10px_30px_-10px_rgb(10_20_30/0.35)]">
          <p className="px-3 py-1.5 text-[13px] text-fg-3">Evidence for {scopeText}</p>
          <button
            type="button"
            className="min-h-11 rounded-md px-3 text-left text-[14px] hover:bg-subtle lg:min-h-9"
            onClick={() => {
              download(`${fileStem(run)}.md`, evidenceMarkdown(run, picked), "text/markdown");
              close();
            }}
          >
            Markdown (.md)
          </button>
          <button
            type="button"
            className="min-h-11 rounded-md px-3 text-left text-[14px] hover:bg-subtle lg:min-h-9"
            onClick={() => {
              download(`${fileStem(run)}.json`, evidenceJson(run, picked), "application/json");
              close();
            }}
          >
            JSON (.json)
          </button>
        </div>
      </details>

      <button
        type="button"
        aria-pressed={shortlistOnly}
        disabled={shortlist.size === 0}
        onClick={() => onShortlistOnly(!shortlistOnly)}
        className={`${buttonClass.subtle} aria-pressed:bg-accent-soft aria-pressed:text-accent-fg`}
      >
        <BookmarkSimpleIcon aria-hidden="true" size={16} weight={shortlist.size ? "fill" : "regular"} />
        Shortlist <span className="num">({shortlist.size})</span>
      </button>
      <span className="sr-only" aria-live="polite">
        {shortlist.size} {shortlist.size === 1 ? "answer" : "answers"} shortlisted.
      </span>
    </div>
  );
}

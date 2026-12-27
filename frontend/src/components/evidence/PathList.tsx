import { parsePath } from "../../lib/evidence";
import { KeywordChips } from "../ui";
import { useKeywordsFor } from "./keywordLookup";

/** Plain readings of the relation names the pipeline writes into paths; the raw name stays in the tooltip. */
const RELATION_LABEL: Record<string, string> = {
  topic_doc: "authored or took part in",
  keyword: "has keywords",
  relevant_doc: "linked to retrieved document",
  authored: "authored",
  invented: "is inventor of",
  participated_in: "took part in",
};

export function relationLabel(relation: string): string {
  return RELATION_LABEL[relation] ?? relation.replace(/_/g, " ");
}

/** Each path drawn as a vertical chain: node, relation, node. */
export default function PathList({ paths }: { paths: string[] }) {
  return (
    <ol className="flex flex-col gap-2">
      {paths.map((path, i) => {
        const steps = parsePath(path);
        return (
          <li key={`${path}-${i}`} className="rounded-md border border-line px-3 py-2.5" aria-label={path}>
            <ol className="flex flex-col">
              {steps.map((step, j) => (
                <li key={j} className="flex flex-col">
                  <span className="flex gap-2.5">
                    <span
                      aria-hidden="true"
                      className={`mt-[7px] size-1.5 shrink-0 rounded-full ${j === 0 ? "bg-accent" : "bg-line-strong"}`}
                    />
                    {j > 0 && steps[j - 1].relation === "keyword" ? (
                      <PathKeywords document={steps[j - 1].node} raw={step.node} />
                    ) : (
                      <span
                        className={`min-w-0 break-words text-[13px] leading-snug ${j === 0 ? "font-medium text-fg" : "text-fg-2"}`}
                      >
                        {step.node}
                      </span>
                    )}
                  </span>
                  {step.relation && (
                    <span
                      title={step.relation}
                      className="my-0.5 ml-[2.5px] border-l border-line-strong py-1 pl-4 text-[13px] text-fg-3"
                    >
                      {relationLabel(step.relation)}
                    </span>
                  )}
                </li>
              ))}
            </ol>
          </li>
        );
      })}
    </ol>
  );
}

/** The keyword end of a path is one joined string; show the document's own keyword list when known. */
function PathKeywords({ document, raw }: { document: string; raw: string }) {
  const list = useKeywordsFor(document);
  if (!list || list.length === 0) {
    return <span className="min-w-0 break-words text-[13px] leading-snug text-fg-2">{raw}</span>;
  }
  return <KeywordChips keywords={list} label="Keywords" />;
}

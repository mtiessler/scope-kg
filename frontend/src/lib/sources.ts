import { INSTITUTION } from "./institution";
/** Readable names for the source systems recorded in fact provenance. */
const SOURCE_LABELS: Record<string, { label: string; description: string }> = {
  repositum: {
    label: "reposiTUm",
    description: `${INSTITUTION} publication repository`,
  },
  org_sch: {
    label: "Organisation and scholarly data",
    description: "Organisational structure, roles and scholarly profiles",
  },
  projects_patents: {
    label: "Projects and patents",
    description: "Research project and patent records",
  },
  opensearch: {
    label: "OpenSearch retrieval",
    description: "Document retrieved for the question text",
  },
};

export function sourceLabel(source: string): string {
  return SOURCE_LABELS[source]?.label ?? source;
}

export function sourceDescription(source: string): string | undefined {
  return SOURCE_LABELS[source]?.description;
}

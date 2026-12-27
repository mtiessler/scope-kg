import { INSTITUTION } from "./institution";
import type { ExampleQuery, QueryInput, Template, TemplateDefinition, TemplateInfo } from "../types";

/**
 * Plain-language copy for each question type. The API's `/templates` list is
 * merged in (parameters) when available, so the UI still works if that call
 * fails.
 */
export const TEMPLATE_DEFINITIONS: TemplateDefinition[] = [
  {
    id: "expert_finding",
    label: "Expert finding",
    question: "Who has worked repeatedly on a topic?",
    explanation: "Researchers ranked by how many of their documents (publications and projects) match the topic.",
    returns: "Researchers",
    parameters: ["topic", "unit"],
    requiresTopic: true,
  },
  {
    id: "latent_collab",
    label: "Latent collaboration",
    question: "Which topic experts have never published together?",
    explanation: "Pairs of experts on the same topic with no co-authored publication.",
    returns: "Pairs of researchers",
    parameters: ["topic", "unit"],
    requiresTopic: true,
  },
  {
    id: "tech_transfer",
    label: "Technology transfer",
    question: "Which publications preceded a patent?",
    explanation: "A publication linked to a later patent by a person who is both author and inventor.",
    returns: "Publication and patent pairs",
    parameters: ["unit"],
    requiresTopic: false,
  },
];

/** Specific verbs for the primary action, per question type. */
const ACTIONS: Record<Template, { run: string; running: string; noun: [string, string] }> = {
  expert_finding: { run: "Find experts", running: "Finding experts…", noun: ["expert", "experts"] },
  latent_collab: {
    run: "Find collaborations",
    running: "Finding collaborations…",
    noun: ["pair", "pairs"],
  },
  tech_transfer: {
    run: "Find patent links",
    running: "Finding patent links…",
    noun: ["link", "links"],
  },
};

export function actionLabel(id: Template): string {
  return ACTIONS[id].run;
}

export function runningLabel(id: Template): string {
  return ACTIONS[id].running;
}

export function answerNoun(id: Template, count: number): string {
  return ACTIONS[id].noun[count === 1 ? 0 : 1];
}

export const TEMPLATE_IDS = TEMPLATE_DEFINITIONS.map((t) => t.id);

export function isTemplate(value: string | null | undefined): value is Template {
  return Boolean(value) && (TEMPLATE_IDS as string[]).includes(value as string);
}

export function getTemplate(id: Template): TemplateDefinition {
  return TEMPLATE_DEFINITIONS.find((t) => t.id === id) ?? TEMPLATE_DEFINITIONS[0];
}

/** Keeps the local copy but respects the parameters the API declares for each template. */
export function mergeTemplates(remote: TemplateInfo[]): TemplateDefinition[] {
  return TEMPLATE_DEFINITIONS.map((local) => {
    const match = remote.find((r) => r.id === local.id);
    if (!match) return local;
    const parameters = match.parameters.filter(
      (p): p is "topic" | "unit" => p === "topic" || p === "unit",
    );
    return { ...local, parameters: parameters.length ? parameters : local.parameters };
  });
}

/** Topics and units taken from the thesis evaluation set. */
export const EXAMPLE_QUERIES: ExampleQuery[] = [
  { template: "expert_finding", topic: "machine learning" },
  { template: "expert_finding", topic: "density functional theory" },
  { template: "expert_finding", topic: "finite element method" },
  { template: "latent_collab", topic: "machine learning", unit: "Faculty of Informatics" },
  { template: "latent_collab", topic: "deep learning" },
  { template: "tech_transfer", unit: "Faculty of Technical Chemistry" },
  { template: "tech_transfer" },
];

/** Graph keywords with strong coverage, offered as one-click topic suggestions. */
export const TOPIC_SUGGESTIONS = [
  "machine learning",
  "density functional theory",
  "finite element method",
  "enterprise resource planning",
];

export function exampleToInput(example: ExampleQuery): QueryInput {
  return {
    template: example.template,
    topic: example.topic ?? "",
    unit: example.unit ?? "",
    threshold: "",
  };
}

/** Removes values the selected question type does not use. */
export function normaliseInput(input: QueryInput, template: TemplateDefinition): QueryInput {
  const usesTopic = template.parameters.includes("topic");
  return {
    template: input.template,
    topic: usesTopic ? input.topic.trim() : "",
    unit: template.parameters.includes("unit") ? input.unit.trim() : "",
    threshold: usesTopic ? input.threshold.trim() : "",
  };
}

export function sameInput(a: QueryInput, b: QueryInput): boolean {
  return (
    a.template === b.template &&
    a.topic.trim() === b.topic.trim() &&
    a.unit.trim() === b.unit.trim() &&
    a.threshold.trim() === b.threshold.trim()
  );
}

/** Builds the natural-language question used by the API for seed retrieval. */
export function buildQuestion(input: QueryInput): string {
  const topic = input.topic.trim();
  const unit = input.unit.trim();
  const scope = unit ? ` in ${unit}` : "";

  switch (input.template) {
    case "latent_collab":
      return `Find latent collaboration opportunities${topic ? ` for ${topic}` : ""}${scope}`;
    case "expert_finding":
      return `Find experts${topic ? ` in ${topic}` : ""}${scope}`;
    case "tech_transfer":
      return `Find publication-to-patent influence chains${scope}`;
  }
}

/** Short human title for a run, used as the results heading. */
export function describeInput(input: QueryInput): string {
  const topic = input.topic.trim();
  switch (input.template) {
    case "expert_finding":
      return `Experts in ${topic}`;
    case "latent_collab":
      return `Collaboration gaps in ${topic}`;
    case "tech_transfer":
      return "Publications that preceded a patent";
  }
}

/** "Scoped to Faculty of Informatics" or `Across all of ${INSTITUTION}`; lower-case start for use after a count. */
export function scopePhrase(input: QueryInput, midSentence = false): string {
  const unit = input.unit.trim();
  const phrase = unit ? `scoped to ${unit}` : `across all of ${INSTITUTION}`;
  return midSentence ? phrase : phrase.charAt(0).toUpperCase() + phrase.slice(1);
}

export function scopeLabel(input: QueryInput): string {
  return input.unit.trim() || `All of ${INSTITUTION}`;
}

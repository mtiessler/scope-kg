import { INSTITUTION } from "./institution";
import type { FieldErrors, QueryInput, TemplateDefinition, UnitLists } from "../types";
import { findUnitByLabel, unitListFor } from "./units";

export const THRESHOLD_MAX = 50;

export const NO_TECH_TRANSFER_RESULTS =
  `No technology-transfer results for this unit. Clear the field to search all of ${INSTITUTION}, or choose a listed unit.`;

/**
 * The one validation used for form submissions, examples and shared URLs, so
 * a link can never run a query the form would have rejected.
 *
 * Unit names are checked only once the unit list has loaded; if it failed to
 * load, a typed unit is let through (the API reports whether it applied it).
 * Technology transfer accepts only units that return at least one answer, so
 * a URL or a template switch can never keep a unit that yields nothing.
 */
export function validateInput(
  input: QueryInput,
  template: TemplateDefinition,
  units: UnitLists,
): FieldErrors {
  const errors: FieldErrors = {};
  const usesTopic = template.parameters.includes("topic");

  if (usesTopic && template.requiresTopic && !input.topic.trim()) {
    errors.topic = "Enter a topic, for example a keyword from publications.";
  } else if (usesTopic && input.topic.trim().length > 200) {
    errors.topic = "Shorten the topic to at most 200 characters.";
  }

  const unit = input.unit.trim();
  const list = unitListFor(template.id, units);
  if (template.parameters.includes("unit") && unit && list.status === "ready" && !findUnitByLabel(list.index, unit)) {
    errors.unit =
      template.id === "tech_transfer" && findUnitByLabel(units.all, unit)
        ? NO_TECH_TRANSFER_RESULTS
        : `Choose a unit from the list, or clear the field to search all of ${INSTITUTION}.`;
  }

  const threshold = input.threshold.trim();
  if (usesTopic && threshold) {
    const n = Number(threshold);
    if (!Number.isInteger(n) || n < 1 || n > THRESHOLD_MAX) {
      errors.threshold = `Enter a whole number from 1 to ${THRESHOLD_MAX}, or leave it empty.`;
    }
  }
  return errors;
}

export function hasErrors(errors: FieldErrors): boolean {
  return Object.values(errors).some(Boolean);
}

/** Field order used to decide which invalid field receives focus. */
export const FIELD_ORDER = ["topic", "unit", "threshold"] as const;

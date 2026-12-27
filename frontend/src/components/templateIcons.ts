import { FileTextIcon, LightbulbIcon, UserFocusIcon, UserIcon, UsersIcon, type Icon } from "@phosphor-icons/react";
import type { Template } from "../types";

/**
 * One icon vocabulary per question type, regular weight everywhere.
 * Picker: what the question looks for (a person, a pair, an invention).
 * Result rows: what one answer is (a person, a pair, a publication that preceded a patent).
 */
export const TEMPLATE_ICON: Record<Template, Icon> = {
  expert_finding: UserFocusIcon,
  latent_collab: UsersIcon,
  tech_transfer: LightbulbIcon,
};

/** Keyed by answer predicate. */
export const ANSWER_ICON: Record<string, Icon> = {
  expert_in: UserIcon,
  latent_collab: UsersIcon,
  influences: FileTextIcon,
};

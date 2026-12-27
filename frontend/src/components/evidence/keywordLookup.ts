import { createContext, useContext } from "react";

/**
 * Document title to its matched keywords, as listed by the API's ranking
 * report. Facts and paths carry keywords as one comma-joined string, which
 * cannot be split safely; this lets them show the original keyword list.
 */
export const KeywordLookup = createContext<Map<string, string[]>>(new Map());

export function useKeywordsFor(title: string): string[] | null {
  return useContext(KeywordLookup).get(title) ?? null;
}

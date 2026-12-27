/** "A", "A and B", "A, B and C" (British style, no serial comma). */
export function andList(items: string[]): string {
  if (items.length <= 1) return items[0] ?? "";
  return `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;
}

/**
 * "2021–2022", or "2021" when both years are equal. Word joiners around the
 * en dash keep the range on one line.
 */
export function yearSpan(from: number | null | undefined, to: number | null | undefined): string | null {
  if (from == null || to == null) return null;
  return from === to ? String(from) : `${from}\u2060–\u2060${to}`;
}

/**
 * Titles stored in capitals (common for patents) shown in sentence case.
 * Mixed-case titles are returned unchanged; exports keep the original.
 */
export function displayTitle(title: string): string {
  const letters = title.replace(/[^\p{L}]/gu, "");
  if (letters.length < 4 || letters !== letters.toUpperCase()) return title;
  const lower = title.toLocaleLowerCase("en");
  return lower.charAt(0).toLocaleUpperCase("en") + lower.slice(1);
}

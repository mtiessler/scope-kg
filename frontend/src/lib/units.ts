import type { LoadStatus, Template, UnitEntry, UnitLists, UnitOption } from "../types";

/** Lower rank sorts first when the user has not typed anything yet. */
const KIND_RANK: Record<string, number> = {
  Faculty: 0,
  Institute: 1,
  ResearchUnit: 2,
  ResearchGroup: 3,
};

export function formatUnitKind(kind: string): string {
  return kind.replace(/([a-z])([A-Z])/g, "$1 $2");
}

/** Adds each unit's ancestor path, so similar names can be told apart in the list. */
export function buildUnitIndex(units: UnitOption[]): UnitEntry[] {
  const byId = new Map(units.map((u) => [u.id, u]));
  return units
    .filter((u) => u.kind !== "Group")
    .map((u) => {
      const path: string[] = [];
      const seen = new Set<string>([u.id]);
      let parent = u.parent_id ? byId.get(u.parent_id) : undefined;
      while (parent && !seen.has(parent.id) && parent.kind !== "Group") {
        path.unshift(parent.label);
        seen.add(parent.id);
        parent = parent.parent_id ? byId.get(parent.parent_id) : undefined;
      }
      return { ...u, path, searchText: u.label.toLowerCase() };
    })
    .sort(
      (a, b) =>
        (KIND_RANK[a.kind] ?? 9) - (KIND_RANK[b.kind] ?? 9) || a.label.localeCompare(b.label),
    );
}

/** Prefix matches first, then word-start matches, then substring matches. */
export function searchUnits(index: UnitEntry[], query: string, limit = 8): UnitEntry[] {
  const q = query.trim().toLowerCase();
  if (!q) return index.slice(0, limit);
  const scored: { entry: UnitEntry; score: number }[] = [];
  for (const entry of index) {
    const pos = entry.searchText.indexOf(q);
    if (pos < 0) continue;
    const wordStart = pos === 0 || entry.searchText[pos - 1] === " ";
    const score = (pos === 0 ? 0 : wordStart ? 1 : 2) * 10 + (KIND_RANK[entry.kind] ?? 9);
    scored.push({ entry, score });
  }
  return scored
    .sort((a, b) => a.score - b.score || a.entry.label.localeCompare(b.entry.label))
    .slice(0, limit)
    .map((s) => s.entry);
}

export function findUnitByLabel(index: UnitEntry[], label: string): UnitEntry | undefined {
  const q = label.trim().toLowerCase();
  return q ? index.find((u) => u.searchText === q) : undefined;
}

/**
 * The technology-transfer list: units from the full index that have answers,
 * with their count shown capped at what one query returns, most answers first.
 */
export function buildTechTransferIndex(
  index: UnitEntry[],
  units: UnitOption[],
  maxAnswers: number,
): UnitEntry[] {
  const counts = new Map<string, number>();
  for (const u of units) {
    if (u.tech_transfer_count && u.tech_transfer_count > 0) counts.set(u.label, u.tech_transfer_count);
  }
  return index
    .filter((u) => counts.has(u.label))
    .map((u) => ({ ...u, tech_transfer_count: counts.get(u.label) }))
    .sort(
      (a, b) =>
        (b.tech_transfer_count ?? 0) - (a.tech_transfer_count ?? 0) ||
        (KIND_RANK[a.kind] ?? 9) - (KIND_RANK[b.kind] ?? 9) ||
        a.label.localeCompare(b.label),
    )
    .map((u) => ({ ...u, tech_transfer_count: Math.min(u.tech_transfer_count ?? 0, maxAnswers) }));
}

/** The unit list a template offers, and whether it has loaded. */
export function unitListFor(template: Template, lists: UnitLists): { index: UnitEntry[]; status: LoadStatus } {
  if (template === "tech_transfer") {
    // Membership in the filtered list needs the full list too (for the "not a unit" case).
    const status: LoadStatus =
      lists.techTransferStatus === "ready" && lists.allStatus === "ready"
        ? "ready"
        : lists.techTransferStatus === "error" || lists.allStatus === "error"
          ? "error"
          : "loading";
    return { index: status === "error" ? lists.all : lists.techTransfer, status };
  }
  return { index: lists.all, status: lists.allStatus };
}

export function formatResultCount(n: number): string {
  return `${n} ${n === 1 ? "result" : "results"}`;
}

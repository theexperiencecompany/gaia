import type { ChipTone } from "../../MetaChip";
import type {
  ParityField,
  ParityRow,
  ParityStatus,
  SourceKind,
} from "../realTypes";

/** Worst first: what the user lost, then what changed, then what got better. */
export const STATUS_ORDER: ParityStatus[] = [
  "lost",
  "changed",
  "improved",
  "same",
];

export const STATUS_LABEL: Record<ParityStatus, string> = {
  lost: "Lost",
  changed: "Changed",
  improved: "Improved",
  same: "Same",
};

export const STATUS_TONE: Record<ParityStatus, ChipTone> = {
  lost: "danger",
  changed: "warning",
  improved: "success",
  same: "default",
};

export const KIND_LABEL: Record<SourceKind, string> = {
  todo: "To-do",
  workflow: "Workflow",
};

const statusRank = (status: ParityStatus) => STATUS_ORDER.indexOf(status);

export function sortRows(rows: ParityRow[]): ParityRow[] {
  return [...rows].sort((a, b) => statusRank(a.status) - statusRank(b.status));
}

export function sortedFields(row: ParityRow): [string, ParityField][] {
  return Object.entries(row.fields).sort(
    ([, a], [, b]) => statusRank(a.status) - statusRank(b.status),
  );
}

export function countByStatus(rows: ParityRow[]): Record<ParityStatus, number> {
  const counts: Record<ParityStatus, number> = {
    lost: 0,
    changed: 0,
    improved: 0,
    same: 0,
  };
  for (const row of rows) counts[row.status] += 1;
  return counts;
}

/** The row's own name: what the task is called now. */
export function rowTitle(row: ParityRow): string {
  const title = row.fields.title?.new;
  return typeof title === "string" && title ? title : row.source_id;
}

/** "next_look" as "Next look". */
export function fieldLabel(name: string): string {
  const words = name.replaceAll("_", " ");
  return `${words[0].toUpperCase()}${words.slice(1)}`;
}

/** An old or new value as the page shows it: words for empty and yes/no, one line per list item. */
export function formatValue(value: unknown): string {
  if (value === null || value === undefined || value === "") return "Nothing";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "string" || typeof value === "number") {
    return String(value);
  }
  if (Array.isArray(value)) {
    return value.length === 0 ? "None" : value.map(formatValue).join("\n");
  }
  return JSON.stringify(value, null, 2);
}

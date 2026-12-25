import type { BlindReason } from "@shared/api/generated";
import {
  differenceInCalendarDays,
  differenceInMinutes,
  format,
  parseISO,
} from "date-fns";
import type {
  TaskEnds,
  TaskWhen,
  WatchSource,
  WatchView,
} from "@/features/tasks/model/taskModel.types";

/** The hour a "reply by" deadline falls at on its day. */
export const DEADLINE_HOUR = 17;

/** The fastest each source may be read, in minutes, as the server holds it. */
const CADENCE_FLOOR: Record<WatchSource["rung"], number> = {
  connector: 15,
  api: 1,
  feed: 1,
  page: 15,
  browser: 120,
  agent: 1440,
};
const UPTIME_FLOOR = 1;
const SEARCH_FLOOR = 180;

function fastest({ kind, source }: WatchView): number {
  if (kind === "uptime") return UPTIME_FLOOR;
  return source.query ? SEARCH_FLOOR : CADENCE_FLOOR[source.rung];
}

/** An open watch has no single source, so it is one look a day. */
const OPEN_EVERY = 1440;

const CADENCES = [1, 15, 60, 180, 360, 1440];

export function cadenceLabel(minutes: number): string {
  if (minutes >= 1440) return "Once a day";
  if (minutes >= 60) {
    const hours = minutes / 60;
    return hours === 1 ? "Every hour" : `Every ${hours} hours`;
  }
  return minutes === 1 ? "Every minute" : `Every ${minutes} min`;
}

/** The speeds a watch can be checked at, from its source's floor up. */
export function cadenceChoices(watch: WatchView): number[] {
  if (watch.kind === "open") return [OPEN_EVERY];
  return CADENCES.filter((minutes) => minutes >= fastest(watch));
}

/** "$50", "150,000 USD": the unit leads when it is a symbol. */
export function amount(value: number, unit = ""): string {
  const number = value.toLocaleString("en-US");
  return unit.length === 1 ? `${unit}${number}` : `${number} ${unit}`.trim();
}

/** "Fri", "Dec 2": a deadline as it reads in a short line. */
function shortDay(iso: string): string {
  const away = differenceInCalendarDays(parseISO(iso), new Date());
  return away >= 0 && away < 7
    ? format(parseISO(iso), "EEE")
    : format(parseISO(iso), "MMM d");
}

/** What a watch looks for, as one short line: "Billy bookcase under $50". */
function watchLabel(watch: WatchView): string {
  const { condition, source } = watch;
  switch (watch.kind) {
    case "threshold":
      return `${source.label} ${condition.direction === "above" ? "over" : "under"} ${amount(condition.value ?? 0, condition.unit ?? "")}`;
    case "state":
      return `${source.label}: ${condition.target ?? "any change"}`;
    case "new_items":
      return source.label;
    case "uptime":
      return `${source.label} goes down`;
    case "reply_by":
      return `Reply from ${condition.reply_from ?? "them"} by ${shortDay(condition.reply_by ?? "")}`;
    case "open":
      return source.label;
  }
}

/** A watch, as the When a task carries; its label is built from it. */
export function onWatch(watch: WatchView, ends?: TaskEnds): TaskWhen {
  return {
    kind: "watch",
    watch,
    app: watch.source.integration_id ?? undefined,
    label: watchLabel(watch),
    ends,
  };
}

/** GAIA looking for it once a day, for what has no one place to read. */
export const lookDaily = (sentence: string): TaskWhen =>
  onWatch(
    {
      sentence,
      kind: "open",
      source: { rung: "agent", label: asLabel(sentence) },
      condition: {},
      everyMinutes: OPEN_EVERY,
      alerts: 0,
    },
    { afterRuns: 1 },
  );

/** The sentence as a label: its "tell me when" lead dropped, capitalised. */
function asLabel(sentence: string): string {
  const core = sentence
    .trim()
    .replace(
      /^(tell me|let me know|ping me|alert me|notify me)\s+(when|if)\s+/i,
      "",
    )
    .replace(/[.?!]+$/, "");
  return core.charAt(0).toUpperCase() + core.slice(1);
}

/** "just now", "12 min ago", "3 hours ago", "yesterday", "Nov 18". */
export function ago(iso: string): string {
  const minutes = differenceInMinutes(new Date(), parseISO(iso));
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const days = differenceInCalendarDays(new Date(), parseISO(iso));
  if (days === 0) {
    const hours = Math.round(minutes / 60);
    return hours === 1 ? "an hour ago" : `${hours} hours ago`;
  }
  if (days === 1) return "yesterday";
  return format(parseISO(iso), "MMM d");
}

/** Why GAIA can't see it, in a few words, and the one fix it suggests. */
export const BLIND: Record<
  BlindReason,
  {
    label: (where: string) => string;
    fix: "Reconnect" | "Retry" | "Change";
  }
> = {
  signed_out: { label: (where) => `Signed out of ${where}`, fix: "Reconnect" },
  blocked: { label: (where) => `Blocked by ${where}`, fix: "Retry" },
  page_changed: { label: (where) => `${where} changed`, fix: "Change" },
  unreachable: { label: (where) => `${where} isn't answering`, fix: "Retry" },
};

/** How a watch's end reads on its row: after an alert, on a date, or by its expiry. */
export function watchEndsLabel(when: TaskWhen): string | undefined {
  const watch = when.watch;
  if (!watch) return undefined;
  const { ends } = when;
  if (watch.kind === "reply_by")
    return `When ${watch.condition.reply_from ?? "they"} replies`;
  if (ends?.afterRuns === 1) return "After it tells you";
  if (ends?.afterRuns) return `${watch.alerts} of ${ends.afterRuns} alerts`;
  const last = ends?.onDate ?? watch.expiresAt;
  if (!last) return undefined;
  return `Until ${format(parseISO(last), "MMM d")}`;
}

import { Priority } from "../types/todo";
import type {
  QuickAddOptions,
  QuickAddProject,
  QuickAddProjectMatch,
  QuickAddResult,
} from "./quickAdd.types";

export type {
  QuickAddOptions,
  QuickAddProject,
  QuickAddProjectMatch,
  QuickAddResult,
} from "./quickAdd.types";

/**
 * A pure quick-add parser mirroring the web client's `useTextProcessor` hook, so web and
 * mobile share one source of truth. Each token needs a trailing whitespace to complete (so
 * in-progress typing doesn't flicker): `@projectname ` (matches `projects`, else free-form),
 * `#labelname ` (multiple allowed), priority (`p1-3` first, then `high|urgent|important` /
 * `medium|normal` / `low`, first match wins), and date tokens (`today`, `tomorrow`, `yesterday`,
 * `in N days`, `next week`, `this weekend`, `next monday`, etc).
 */

const DAY_MS = 86_400_000;

const WEEKDAY_NAMES = [
  "sunday",
  "monday",
  "tuesday",
  "wednesday",
  "thursday",
  "friday",
  "saturday",
] as const;

function addDays(date: Date, days: number): Date {
  return new Date(date.getTime() + days * DAY_MS);
}

function resolveProject(
  raw: string,
  projects: QuickAddProject[] | undefined,
): QuickAddProjectMatch {
  const lookup = raw.toLowerCase();
  const match = projects?.find((p) => {
    const name = p.name.toLowerCase();
    return name === lookup || name.includes(lookup) || lookup.includes(name);
  });
  if (match) return { id: match.id, name: match.name };
  return { name: raw };
}

function detectTimezone(override: string | undefined): string | undefined {
  if (override) return override;
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone;
  } catch {
    return undefined;
  }
}

/** The words and p1-p3 numbers applyPriority's patterns let through. */
const PRIORITY_BY_WORD: Record<string, Priority> = {
  "1": Priority.HIGH,
  high: Priority.HIGH,
  urgent: Priority.HIGH,
  important: Priority.HIGH,
  "2": Priority.MEDIUM,
  medium: Priority.MEDIUM,
  normal: Priority.MEDIUM,
  "3": Priority.LOW,
  low: Priority.LOW,
};

/** Read the first priority token into result and return the text without it. */
export function applyPriority(
  cleaned: string,
  result: Pick<QuickAddResult, "priority">,
): string {
  const priorityNumMatch = /\bp([123])\b/i.exec(cleaned);
  if (priorityNumMatch) {
    result.priority = PRIORITY_BY_WORD[priorityNumMatch[1]];
    return cleaned.replace(priorityNumMatch[0], " ");
  }

  const priorityWordMatch =
    /\b(high|urgent|important|medium|normal|low)\b/i.exec(cleaned);
  if (priorityWordMatch) {
    result.priority = PRIORITY_BY_WORD[priorityWordMatch[1].toLowerCase()];
    return cleaned.replace(priorityWordMatch[0], " ");
  }

  return cleaned;
}

function applyDateTokens(
  cleaned: string,
  result: QuickAddResult,
  now: Date,
): string {
  let text = cleaned;

  const todayMatch = /\btoday\b/i.exec(text);
  if (todayMatch) {
    result.dueDate = new Date(now);
    text = text.replace(todayMatch[0], " ");
  }

  const tomorrowMatch = /\btomorrow\b/i.exec(text);
  if (tomorrowMatch) {
    result.dueDate = addDays(now, 1);
    text = text.replace(tomorrowMatch[0], " ");
  }

  const yesterdayMatch = /\byesterday\b/i.exec(text);
  if (yesterdayMatch) {
    result.dueDate = addDays(now, -1);
    text = text.replace(yesterdayMatch[0], " ");
  }

  const inDaysMatch = /\bin\s+(\d+)\s+days?\b/i.exec(text);
  if (inDaysMatch) {
    const days = Number.parseInt(inDaysMatch[1], 10);
    if (!Number.isNaN(days)) {
      result.dueDate = addDays(now, days);
    }
    text = text.replace(inDaysMatch[0], " ");
  }

  const nextWeekMatch = /\bnext\s+week\b/i.exec(text);
  if (nextWeekMatch) {
    result.dueDate = addDays(now, 7);
    text = text.replace(nextWeekMatch[0], " ");
  }

  const weekendMatch = /\bthis\s+weekend\b/i.exec(text);
  if (weekendMatch) {
    const dayOfWeek = now.getDay();
    const daysUntilSaturday = (6 - dayOfWeek + 7) % 7;
    result.dueDate = addDays(now, daysUntilSaturday || 7);
    text = text.replace(weekendMatch[0], " ");
  }

  const nextDayMatch =
    /\bnext\s+(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b/i.exec(
      text,
    );
  if (nextDayMatch) {
    const dayName = nextDayMatch[1].toLowerCase();
    const targetIndex = WEEKDAY_NAMES.indexOf(
      dayName as (typeof WEEKDAY_NAMES)[number],
    );
    if (targetIndex >= 0) {
      const todayIndex = now.getDay();
      const daysUntilNext = (targetIndex - todayIndex + 7) % 7 || 7;
      result.dueDate = addDays(now, daysUntilNext);
    }
    text = text.replace(nextDayMatch[0], " ");
  }

  return text;
}

export function parseQuickAdd(
  input: string,
  options: QuickAddOptions = {},
): QuickAddResult {
  const result: QuickAddResult = {
    cleanedText: "",
    labels: [],
    dueDate: null,
  };

  if (!input) return result;

  const projects = options.projects;
  const now = options.now ?? new Date();
  const timezone = detectTimezone(options.timezone);
  if (timezone) result.timezone = timezone;

  let cleaned = input;

  // Project: @name<space>
  const projectMatches = cleaned.match(/@([a-zA-Z0-9_-]+)\s/g);
  if (projectMatches) {
    for (const match of projectMatches) {
      const raw = match.slice(1, -1);
      result.project = resolveProject(raw, projects);
      cleaned = cleaned.replace(match, " ");
    }
  }

  // Labels: #name<space> (multiple)
  const labelMatches = cleaned.match(/#([a-zA-Z0-9_-]+)\s/g);
  if (labelMatches) {
    result.labels = labelMatches.map((m) => m.slice(1, -1));
    for (const match of labelMatches) {
      cleaned = cleaned.replace(match, " ");
    }
  }

  // Priority: p1/p2/p3 first, otherwise a priority word. First match wins.
  cleaned = applyPriority(cleaned, result);

  // Date tokens — order matches the web parser. Last match wins because each
  // assignment overwrites `dueDate`.
  cleaned = applyDateTokens(cleaned, result, now);

  result.cleanedText = cleaned.replace(/\s+/g, " ").trim();
  return result;
}

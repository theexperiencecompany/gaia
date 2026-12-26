import { describeCron } from "@shared/utils/cron";
import { getTriggerDisplayInfoBySlug } from "@shared/workflows";
import {
  addDays,
  addWeeks,
  differenceInCalendarDays,
  differenceInCalendarISOWeeks,
  format,
  getDate,
  getDay,
  parseISO,
  startOfISOWeek,
} from "date-fns";
import type {
  EventExtras,
  TaskEnds,
  TaskWhen,
  TriggerData,
  WebhookView,
} from "@/features/tasks/model/taskModel.types";

export const NO_WHEN: TaskWhen = { kind: "anytime" };

/** "8 AM", "9:45 AM": the minutes only when there are some. */
function clock(hour: number, minute: number): string {
  const suffix = hour >= 12 ? "PM" : "AM";
  const hour12 = hour % 12 === 0 ? 12 : hour % 12;
  const minutes = minute ? `:${String(minute).padStart(2, "0")}` : "";
  return `${hour12}${minutes} ${suffix}`;
}

function dayLabel(date: Date, daysAway: number): string {
  if (daysAway === 0) return "Today";
  if (daysAway === 1) return "Tomorrow";
  if (daysAway === -1) return "Yesterday";
  if (daysAway > 1 && daysAway < 7) return format(date, "EEE");
  return format(date, "MMM d");
}

/** Once, on a date, with a time of day when one is set. */
export function onDate(date: Date, time?: string): TaskWhen {
  const order = differenceInCalendarDays(date, new Date());
  const day = dayLabel(date, order);
  const [hour, minute] = (time ?? "").split(":").map(Number);
  return {
    kind: "at",
    date: format(date, "yyyy-MM-dd"),
    time,
    label: time ? `${day}, ${clock(hour, minute)}` : day,
    order,
    isToday: order === 0,
    overdue: order < 0,
  };
}

export const inDays = (days: number, time?: string) =>
  onDate(addDays(new Date(), days), time);

/** A repeat the picker can show; any other cron stays a cron expression. */
export interface Repeat {
  every: "day" | "week" | "month";
  /** Week: days it runs on, 0 is Sunday. */
  days: number[];
  dayOfMonth: number;
  hour: number;
  minute: number;
}

/** The most weeks a schedule can leave between its times: a year. */
export const MAX_WEEKS = 52;

/** Which weeks a schedule runs in: 2 for every other one, counted from a Monday. */
export type WeekCount = Pick<TaskWhen, "everyWeeks" | "weeksFrom">;

export const DEFAULT_REPEAT: Repeat = {
  every: "day",
  days: [1],
  dayOfMonth: 1,
  hour: 9,
  minute: 0,
};

const WHOLE = /^\d+$/;

/** "1-5" or "1,3,5" as day numbers, or null when it is anything else. */
function readDays(field: string): number[] | null {
  const days = new Set<number>();
  for (const part of field.split(",")) {
    const [from, to = from] = part.split("-");
    if (!WHOLE.test(from) || !WHOLE.test(to)) return null;
    for (let day = Number(from); day <= Number(to); day++) days.add(day % 7);
  }
  return [...days].sort((a, b) => a - b);
}

function writeDays(days: number[]): string {
  const sorted = [...days].sort((a, b) => a - b);
  const isRun = sorted.every((day, i) => i === 0 || day === sorted[i - 1] + 1);
  return isRun && sorted.length > 2
    ? `${sorted[0]}-${sorted.at(-1)}`
    : sorted.join(",");
}

export function toCron(repeat: Repeat): string {
  const at = `${repeat.minute} ${repeat.hour}`;
  if (repeat.every === "week") return `${at} * * ${writeDays(repeat.days)}`;
  if (repeat.every === "month") return `${at} ${repeat.dayOfMonth} * *`;
  return `${at} * * *`;
}

/** "every 3 days", "every 2 hours": a step cron keeps; days count from the 1st of each month. */
export const everyFew = (
  step: number,
  unit: "hour" | "day",
  { hour, minute }: Pick<Repeat, "hour" | "minute">,
): string =>
  unit === "hour" ? `0 */${step} * * *` : `${minute} ${hour} */${step} * *`;

/** "every 3 months" on the 1st, from next month; null for a count the year does not divide into. */
export function everyFewMonths(
  step: number,
  { hour, minute }: Pick<Repeat, "hour" | "minute">,
  now: Date,
): string | null {
  if (step === 1)
    return toCron({ ...DEFAULT_REPEAT, every: "month", hour, minute });
  if (step < 1 || 12 % step !== 0) return null;
  const first = (now.getMonth() + 1) % step;
  const months = Array.from(
    { length: 12 / step },
    (_, index) => first + index * step + 1,
  );
  return `${minute} ${hour} 1 ${months.join(",")} *`;
}

/** Whether a cron names days of the week alone, which is what weeks can be skipped from. */
const namesOnlyWeekdays = (cron: string): boolean => {
  const [, , dayOfMonth, month, dayOfWeek = "*"] = cron.trim().split(/\s+/);
  return dayOfMonth === "*" && month === "*" && dayOfWeek !== "*";
};

export function fromCron(cron: string): Repeat | null {
  const [minute, hour, dayOfMonth, month, dayOfWeek, ...rest] = cron
    .trim()
    .split(/\s+/);
  if (rest.length > 0 || month !== "*") return null;
  if (!WHOLE.test(minute ?? "") || !WHOLE.test(hour ?? "")) return null;
  const at = { hour: Number(hour), minute: Number(minute) };
  if (dayOfMonth === "*" && dayOfWeek === "*") {
    return { ...DEFAULT_REPEAT, ...at, every: "day" };
  }
  if (dayOfMonth === "*") {
    const days = readDays(dayOfWeek);
    return days && { ...DEFAULT_REPEAT, ...at, every: "week", days };
  }
  if (dayOfWeek === "*" && WHOLE.test(dayOfMonth)) {
    return {
      ...DEFAULT_REPEAT,
      ...at,
      every: "month",
      dayOfMonth: Number(dayOfMonth),
    };
  }
  return null;
}

/** "every other week", "every 3 weeks". */
export const weeksLabel = (count: number): string => {
  if (count === 1) return "Every week";
  return count === 2 ? "Every other week" : `Every ${count} weeks`;
};

const SHORT_DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const DAYS = [
  "Sundays",
  "Mondays",
  "Tuesdays",
  "Wednesdays",
  "Thursdays",
  "Fridays",
  "Saturdays",
];

function weekLabel(days: number[]): string {
  const key = days.join("");
  if (key === "0123456") return "Every day";
  if (key === "12345") return "Weekdays";
  if (key === "06") return "Weekends";
  if (days.length === 1) return DAYS[days[0]];
  return days.map((day) => SHORT_DAYS[day]).join(", ");
}

/** "Every other Friday", "Every 3 weeks on Tue, Thu", "Every other week on weekdays". */
function skippedWeeksLabel(days: number[], everyWeeks: number): string {
  if (days.length === 7) return `${weeksLabel(everyWeeks)}, every day`;
  if (days.length === 1) {
    const day = DAYS[days[0]].slice(0, -1);
    return everyWeeks === 2
      ? `Every other ${day}`
      : `${weeksLabel(everyWeeks)} on ${day}`;
  }
  const named = weekLabel(days);
  const on = named.includes(",") ? named : named.toLowerCase();
  return `${weeksLabel(everyWeeks)} on ${on}`;
}

function repeatLabel(repeat: Repeat, everyWeeks: number): string {
  const at = clock(repeat.hour, repeat.minute);
  if (everyWeeks > 1)
    return `${skippedWeeksLabel(repeat.days, everyWeeks)}, ${at}`;
  if (repeat.every === "week") return `${weekLabel(repeat.days)}, ${at}`;
  if (repeat.every === "month") {
    const day = format(new Date(2024, 0, repeat.dayOfMonth), "do");
    return `Monthly on the ${day}, ${at}`;
  }
  return `Every day, ${at}`;
}

/** A chip's label for a cron no picker shape and no named pattern covers. */
const CUSTOM_SCHEDULE_LABEL = "Custom schedule";

/** A step through the whole field or a span ("A-B", "A-B/N"), or null when it is anything else. */
function readStep(
  field: string,
): { step: number; from?: number; to?: number } | null {
  const [span, step = "1"] = field.split("/");
  if (!WHOLE.test(step) || Number(step) === 0) return null;
  if (span === "*") return { step: Number(step) };
  const [from, to] = span.split("-");
  if (!WHOLE.test(from ?? "") || !WHOLE.test(to ?? "")) return null;
  return { step: Number(step), from: Number(from), to: Number(to) };
}

function every(step: number, unit: "minute" | "hour"): string {
  return step === 1 ? `every ${unit}` : `every ${step} ${unit}s`;
}

/** The most times a day a label lists before it counts them instead. */
const MAX_LISTED_TIMES = 2;

/** "Every 3 days, 9 AM", or null for any other cron. */
function fewDaysLabel(cron: string): string | null {
  const few = /^(\d+) (\d+) \*\/(\d+) \* \*$/.exec(cron.trim());
  if (!few) return null;
  return `Every ${few[3]} days, ${clock(Number(few[2]), Number(few[1]))}`;
}

/** "Every 3 months on the 1st, 9 AM", "Every year on Mar 14, 9 AM", or null for months that are not evenly apart. */
function fewMonthsLabel(cron: string): string | null {
  const few = /^(\d+) (\d+) (\d+) ([\d,]+) \*$/.exec(cron.trim());
  if (!few) return null;
  const at = clock(Number(few[2]), Number(few[1]));
  const months = few[4].split(",").map(Number);
  if (months.length === 1) {
    const day = new Date(2024, months[0] - 1, Number(few[3]));
    return `Every year on ${format(day, "MMM d")}, ${at}`;
  }
  const step = 12 / months.length;
  const isEven = months.every(
    (month, index) => month === months[0] + index * step,
  );
  if (!isEven) return null;
  const day = format(new Date(2024, 0, Number(few[3])), "do");
  return `Every ${step} months on the ${day}, ${at}`;
}

/** Short labels for the common crons the picker cannot hold: steps and several times a day. */
function patternLabel(cron: string): string | null {
  const [minute, hour, dayOfMonth, month, dayOfWeek, ...rest] = cron
    .trim()
    .split(/\s+/);
  if (rest.length > 0 || month !== "*") return null;
  if (dayOfMonth !== "*") return null;
  const days = dayOfWeek === "*" ? null : readDays(dayOfWeek ?? "");
  if (dayOfWeek !== "*" && !days) return null;
  const withDays = (what: string) =>
    days ? `${weekLabel(days)}, ${what}` : what;
  const capital = (text: string) => text[0].toUpperCase() + text.slice(1);

  const minuteStep = readStep(minute ?? "");
  if (hour === "*" && minuteStep && minuteStep.from === undefined) {
    return capital(withDays(every(minuteStep.step, "minute")));
  }
  if (!WHOLE.test(minute ?? "")) return null;

  const hourStep = readStep(hour ?? "");
  if (hourStep) {
    const window =
      hourStep.from === undefined
        ? ""
        : `, ${clock(hourStep.from, 0)} to ${clock(hourStep.to ?? 0, 0)}`;
    return capital(withDays(`${every(hourStep.step, "hour")}${window}`));
  }

  const hours = (hour ?? "").split(",");
  if (hours.length < 2 || !hours.every((part) => WHOLE.test(part))) return null;
  if (hours.length > MAX_LISTED_TIMES) {
    return capital(withDays(`${hours.length} times a day`));
  }
  const times = hours
    .map((part) => clock(Number(part), Number(minute)))
    .join(" and ");
  return withDays(days ? times : `Every day, ${times}`);
}

/** Days until the repeat next falls due, counting today while its time is still ahead. */
function daysUntilNext(repeat: Repeat): number | undefined {
  const now = new Date();
  const minutesNow = now.getHours() * 60 + now.getMinutes();
  const isAhead = repeat.hour * 60 + repeat.minute > minutesNow;
  const days = new Set(repeat.every === "week" ? repeat.days : []);
  for (let ahead = isAhead ? 0 : 1; ahead <= 31; ahead++) {
    const day = addDays(now, ahead);
    if (repeat.every === "day") return ahead;
    if (repeat.every === "week" && days.has(getDay(day))) return ahead;
    if (repeat.every === "month" && getDate(day) === repeat.dayOfMonth)
      return ahead;
  }
  return undefined;
}

/** The next time a weekly repeat could come, in each of the weeks its count chooses between. */
export function firstTimes(repeat: Repeat, everyWeeks: number): Date[] {
  const now = new Date();
  const monday = startOfISOWeek(now);
  const minutes = repeat.hour * 60 + repeat.minute;
  // The week runs Monday to Sunday, so a Sunday is its last day.
  const inWeek = repeat.days
    .map((day) => (day + 6) % 7)
    .sort((a, b) => a - b)
    .map((day) => addDays(monday, day));
  const ahead = inWeek.find((day) => {
    const away = differenceInCalendarDays(day, now);
    return (
      away > 0 ||
      (away === 0 && minutes > now.getHours() * 60 + now.getMinutes())
    );
  });
  const weeks = Array.from({ length: everyWeeks }, (_, index) => index + 1);
  const later = weeks.map((week) => addWeeks(inWeek[0], week));
  return ahead ? [ahead, ...later.slice(0, -1)] : later;
}

/** The Monday a week is counted from. */
export const weekOf = (date: Date): string =>
  format(startOfISOWeek(date), "yyyy-MM-dd");

/** When a repeat that skips weeks next comes: in the first week its count lands on. */
export function nextOf(
  repeat: Repeat,
  everyWeeks: number,
  weeksFrom?: string,
): Date {
  const times = firstTimes(repeat, everyWeeks);
  if (!weeksFrom) return times[0];
  const from = parseISO(weeksFrom);
  return (
    times.find(
      (time) => differenceInCalendarISOWeeks(time, from) % everyWeeks === 0,
    ) ?? times[0]
  );
}

/** On repeat: the cron, in the timezone it runs in, and the weeks it skips when it names only weekdays. */
export function onSchedule(
  cron: string,
  timezone?: string,
  count: WeekCount = {},
): TaskWhen {
  const repeat = fromCron(cron);
  const everyWeeks = namesOnlyWeekdays(cron) ? (count.everyWeeks ?? 1) : 1;
  const skips = everyWeeks > 1;
  const pattern =
    fewDaysLabel(cron) ?? fewMonthsLabel(cron) ?? patternLabel(cron);
  const spelled =
    pattern && skips
      ? `${pattern}, ${weeksLabel(everyWeeks).toLowerCase()}`
      : pattern;
  const named = repeat ? repeatLabel(repeat, everyWeeks) : spelled;
  const daysAway = (from: Repeat) =>
    skips
      ? differenceInCalendarDays(
          nextOf(from, everyWeeks, count.weeksFrom),
          new Date(),
        )
      : daysUntilNext(from);
  return {
    kind: "schedule",
    cron,
    timezone,
    ...(skips && { everyWeeks, weeksFrom: count.weeksFrom }),
    label: named ?? CUSTOM_SCHEDULE_LABEL,
    detail: named ? undefined : (describeCron(cron) ?? cron),
    order: repeat ? daysAway(repeat) : undefined,
  };
}

/** An event's name as it reads beside its app's logo: "New emails". */
function eventName(trigger: string): { name: string; app?: string } {
  const known = getTriggerDisplayInfoBySlug(trigger, {
    type: "integration",
    trigger_name: trigger,
  });
  const name = (known?.label ?? trigger.replaceAll("_", " ")).replace(
    /^on /,
    "",
  );
  return {
    name: name.charAt(0).toUpperCase() + name.slice(1),
    app: known?.integrationId ?? undefined,
  };
}

/** When something happens in an app, with an optional "only when". */
export function onEvent(
  trigger: string,
  {
    condition,
    triggerData,
    extras,
    app,
  }: {
    condition?: string;
    triggerData?: TriggerData;
    extras?: EventExtras;
    app?: string;
  } = {},
): TaskWhen {
  const known = eventName(trigger);
  return {
    kind: "event",
    trigger,
    app: app ?? known.app,
    triggerData,
    extras,
    condition: condition?.trim() ? condition : undefined,
    label: known.name,
  };
}

/** When another service calls the task's own link. */
export const onWebhook = (webhook: WebhookView): TaskWhen => ({
  kind: "event",
  webhook,
  label: "Webhook",
});

/** When another task finishes. */
export const onFollow = (afterTaskId: string, title?: string): TaskWhen => ({
  kind: "follow",
  afterTaskId,
  label: title ? `After ${title}` : "After another task",
});

/** How a limit reads on its row: "3 of 10 runs", or the last day it runs. */
export function endsLabel(ends: TaskEnds, runCount = 0): string | undefined {
  if (ends.afterRuns) return `${runCount} of ${ends.afterRuns} runs`;
  if (ends.onDate) return `Until ${format(parseISO(ends.onDate), "MMM d")}`;
  return undefined;
}

/** A next check as it reads mid-sentence: "later today", "tomorrow", "Friday", "Dec 2". */
export function checkDay(iso: string): string {
  const date = parseISO(iso);
  const away = differenceInCalendarDays(date, new Date());
  if (away <= 0) return `today at ${clock(date.getHours(), date.getMinutes())}`;
  if (away === 1) return "tomorrow";
  if (away < 7) return format(date, "EEEE");
  return format(date, "MMM d");
}

/** The brief that mentions a to-do: the one on its day, or every day's for a repeat or one you missed. */
export function briefOn(when: TaskWhen): string {
  if (when.kind !== "at" || !when.date || when.overdue)
    return "your daily brief";
  const date = parseISO(when.date);
  const away = differenceInCalendarDays(date, new Date());
  if (away === 0) return "today's brief";
  if (away === 1) return "tomorrow's brief";
  return away < 7
    ? `${format(date, "EEEE")}'s brief`
    : `the ${format(date, "MMM d")} brief`;
}

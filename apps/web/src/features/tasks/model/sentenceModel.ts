import { parse as parseDates } from "chrono-node";
import { addDays, addMonths, addWeeks, format } from "date-fns";

import type {
  Assignee,
  Delivery,
  Priority,
  TaskEnds,
  TaskWhen,
} from "@/features/tasks/model/taskModel.types";
import {
  DEFAULT_REPEAT,
  everyFew,
  everyFewMonths,
  MAX_WEEKS,
  NO_WHEN,
  onDate,
  onEvent,
  onSchedule,
  type Repeat,
  toCron,
} from "@/features/tasks/model/whenModel";

/** What a highlighted stretch of the sentence set, so the field can colour it like the row it fills. */
export type MarkKind = "when" | "app" | "who" | "priority" | "delivery";

export interface Mark {
  start: number;
  end: number;
  kind: MarkKind;
}

/** What one typed sentence says about a new task, read as you type, and which words said it. */
export interface SentenceReading {
  title: string;
  assignee: Assignee;
  when: TaskWhen;
  integrations: string[];
  priority: Priority;
  delivery: Delivery;
  marks: Mark[];
}

const APP_WORDS: [RegExp, string][] = [
  [/\b(gmail|e-?mails?|inbox)\b/gi, "gmail"],
  [/\b(google calendar|calendar|meetings?)\b/gi, "googlecalendar"],
  [/\bslack\b/gi, "slack"],
  [/\bnotion\b/gi, "notion"],
  [/\b(github|pull requests?|PRs?)\b/g, "github"],
  [/\blinear\b/gi, "linear"],
  [/\b(google )?sheets?\b/gi, "googlesheets"],
  [/\b(google )?docs?\b/gi, "googledocs"],
  [/\btodoist\b/gi, "todoist"],
];

/** App events a sentence can name, most specific first. */
const EVENT_WORDS: [RegExp, string][] = [
  [
    /\bwhen(ever)? (i )?(get|receive) an? (new )?e-?mail\b/i,
    "gmail_new_message",
  ],
  [/\bwhen(ever)? (someone|anyone) e-?mails me\b/i, "gmail_new_message"],
  [
    /\b(when(ever)?|before) (a|my|each) meeting( is about to start| starts)?\b/i,
    "calendar_event_starting_soon",
  ],
  [
    /\bwhen(ever)? a (new )?(PR|pull request) (is )?(opened|created)\b/i,
    "github_pr_event",
  ],
  [
    /\bwhen(ever)? a (new )?issue (is )?(added|opened|created) in github\b/i,
    "github_issue_added",
  ],
  [
    /\bwhen(ever)? a (new )?(linear )?issue (is )?created\b/i,
    "linear_issue_created",
  ],
  [/\bwhen(ever)? (i )?(get|receive) a slack message\b/i, "slack_new_message"],
];

/** What narrows an event, straight after it: "from my landlord", "about invoices". */
const ONLY = /^ (from|about|in|with) [^,]+/i;

/** "Tell me when …": GAIA watches for it and tells you once. */
const WATCH_LEAD =
  /^(tell me|let me know|ping me|alert me|notify me) (when|if)\b/i;

const PRIORITY_WORDS: [RegExp, Priority][] = [
  [/\b(urgent(ly)?|asap|high priority)\b|!!+/i, "high"],
  [/\bmedium priority\b/i, "medium"],
  [/\b(low priority|no rush)\b/i, "low"],
];

const QUIET = /\b(quietly|silently|no need to tell me|don'?t notify me)\b/i;
const IN_BRIEF = /\b(in|into|with) my (morning |daily )?brief(ing)?\b/i;

/** "for 4 weeks", "until March 1", "10 times": when a repeat or an event stops on its own. */
const FOR_SPAN = /\bfor (\d+|a|one|two|three) (day|week|month)s?\b/i;
const UNTIL = /\buntil ([^,]+)/i;
const TIMES = /\b(\d+) times\b/i;
const SMALL: Record<string, number> = { a: 1, one: 1, two: 2, three: 3 };

function readEnds(
  text: string,
  now: Date,
): { ends: TaskEnds; mark: Mark } | null {
  const times = TIMES.exec(text);
  if (times)
    return {
      ends: { afterRuns: Number(times[1]) },
      mark: spanOf(times, "when") as Mark,
    };
  const span = FOR_SPAN.exec(text);
  if (span) {
    const count = SMALL[span[1].toLowerCase()] ?? Number(span[1]);
    const unit = span[2].toLowerCase();
    let add = addMonths;
    if (unit === "day") add = addDays;
    else if (unit === "week") add = addWeeks;
    return {
      ends: { onDate: format(add(now, count), "yyyy-MM-dd") },
      mark: spanOf(span, "when") as Mark,
    };
  }
  const until = UNTIL.exec(text);
  const [date] = until ? parseDates(until[1], now, { forwardDate: true }) : [];
  if (until && date)
    return {
      ends: { onDate: format(date.start.date(), "yyyy-MM-dd") },
      mark: {
        start: until.index,
        end: until.index + 6 + date.index + date.text.length,
        kind: "when",
      },
    };
  return null;
}

const REMIND_ME =
  /^(remind me( to| about| that)?|i need to|i have to|i should|don'?t forget to)\b/i;
const ASK_GAIA = /^(ask gaia to|have gaia|gaia,?|can you)\b/i;

/** Verbs that hand work over: GAIA does the task, rather than you being reminded of it. */
const GAIA_VERBS =
  /^(summari[sz]e|draft|reply|research|find|look up|compare|check|send|e-?mail|forward|triage|watch|track|monitor|collect|compile|prepare|book|clean up|sort|label|archive|post|update|write|review)\b/i;
/** The same for thinking and words: "Think of three names", "Give me the numbers for May". */
const GAIA_THINKS =
  /^(think (of|up)|brainstorm|come up with|suggest|figure out|work out (how|what|which|whether|when|why)|analy[sz]e|translate|explain|outline|calculate|estimate|proofread|rewrite|gather|(put|pull) together|(give|get|show|tell) me)\b/i;

/** Chores only you can do: repeated, they are reminders to you and no job for GAIA. */
const YOUR_CHORES =
  /^(pay|water|call|ring|buy|take|wash|feed|walk|clean the|empty|visit|pick up|drop off|go|eat|drink|sleep|stretch|exercise|work ?out|run|meditate|practi[cs]e|study|charge|change the|mow|vacuum|iron|cook)\b/i;

/** Work whose date is mostly the thing's own: a table on Saturday is booked today, not on Saturday. */
const ARRANGES =
  /^(book|reserve|find|look up|compare|research|plan|prepare|draft|organi[sz]e|arrange|order)\b/i;

const DAY_KEYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"];
const DAY = "(?:sun|mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?)(?:day)?s?";
const PLURAL_DAY = "(?:sun|mon|tues|wednes|thurs|fri|satur)days";
const AND = String.raw`(?:\s*,\s*(?:and\s+)?|\s+and\s+|\s*&\s*)`;
const listOf = (day: string) => `${day}(?:${AND}${day})*`;

const PART_OF_DAY: Record<string, number> = {
  morning: 8,
  afternoon: 14,
  evening: 18,
  night: 21,
};
const PART = String.raw`(?:\s+(morning|afternoon|evening|night)s?)?`;

const NTH = String.raw`(\d{1,2})(?:st|nd|rd|th)`;
/** "on the 1st of every month", "every month on the 15th". */
const DAY_OF_MONTH = new RegExp(
  String.raw`\b(?:on\s+)?the\s+${NTH}\s+(?:day\s+)?of\s+(?:every|each)\s+month\b|\b(?:(?:every|each)\s+month|monthly)\s+on\s+the\s+${NTH}\b`,
  "i",
);
/** "every Monday and Thursday morning", "on Fridays", "every week on Tuesday". */
const ON_DAYS = new RegExp(
  String.raw`\b(?:(?:(?:every|each)\s+week|weekly)\s+on\s+(${listOf(DAY)})|(?:every|each)\s+(${listOf(DAY)})|on\s+(${listOf(PLURAL_DAY)}))\b${PART}\b`,
  "i",
);
/** Said beside a date, which it then repeats: "every year on March 14". */
const YEARLY = /\b(?:(?:every|each)\s+year|yearly|annually)\b/i;
const EVERY_UNIT = new RegExp(
  String.raw`\b(?:every|each)\s+(hour|day|weekday|weekend|week|month|morning|afternoon|evening|night)\b${PART}\b|\b(hourly|daily|weekly|monthly)\b`,
  "i",
);
/** "every 3 days", "every other week on Friday", "every other Friday morning". */
const EVERY_FEW = new RegExp(
  String.raw`\b(?:every|each)\s+(other|\d+|two|three|four|five|six)\s+(?:(hour|day|month)s?|weeks?(?:\s+on\s+(${listOf(DAY)}))?|(${listOf(DAY)}))\b${PART}\b`,
  "i",
);
const COUNTS: Record<string, number> = {
  other: 2,
  two: 2,
  three: 3,
  four: 4,
  five: 5,
  six: 6,
};
const CLOCK =
  /\b(?:at )?(\d{1,2})(?::(\d{2}))? ?(am|pm)\b|\bat (\d{1,2})(?::(\d{2}))?\b|\b(?:at )?noon\b/i;

/** A regex match as a span of the sentence. */
function spanOf(match: RegExpExecArray | null, kind: MarkKind): Mark | null {
  if (!match) return null;
  return { start: match.index, end: match.index + match[0].length, kind };
}

/** The time of day a repeat names, read in the part of the day it says: "every evening at 7" is 7 PM. */
function readClock(
  text: string,
  part: string,
): { hour: number; minute: number; mark: Mark | null } {
  const at = CLOCK.exec(text);
  const mark = spanOf(at, "when");
  if (!at) return { hour: PART_OF_DAY[part] ?? 9, minute: 0, mark };
  const said = at[1] ?? at[4];
  if (!said) return { hour: 12, minute: 0, mark };
  const hour = Number(said);
  const minute = Number(at[2] ?? at[5] ?? 0);
  if (hour > 12) return { hour, minute, mark };
  const isLater = part !== "" && part !== "morning";
  const isPm = at[3]
    ? at[3].toLowerCase() === "pm"
    : hour === 12 || isLater || hour < 7;
  return { hour: (hour % 12) + (isPm ? 12 : 0), minute, mark };
}

const daysIn = (words: string) =>
  words
    .split(new RegExp(AND, "i"))
    .map((day) => DAY_KEYS.indexOf(day.trim().slice(0, 3).toLowerCase()));

/** The day part of a repeat: which phrase says it, how often, and in which part of the day. */
function readDaysOfRepeat(text: string): {
  phrase: RegExpExecArray;
  repeat: Partial<Repeat>;
  part?: string;
} | null {
  const monthly = DAY_OF_MONTH.exec(text);
  if (monthly)
    return {
      phrase: monthly,
      repeat: {
        every: "month",
        dayOfMonth: Number(monthly[1] ?? monthly[2]),
      },
    };
  const onDays = ON_DAYS.exec(text);
  if (onDays)
    return {
      phrase: onDays,
      repeat: {
        every: "week",
        days: daysIn(onDays[1] ?? onDays[2] ?? onDays[3]),
      },
      part: onDays[4],
    };
  const phrase = EVERY_UNIT.exec(text);
  if (!phrase) return null;
  const unit = (phrase[1] ?? phrase[3]).toLowerCase();
  const part = phrase[2] ?? (unit in PART_OF_DAY ? unit : undefined);
  if (unit === "month" || unit === "monthly")
    return { phrase, repeat: { every: "month" }, part };
  if (unit === "weekday")
    return { phrase, repeat: { every: "week", days: [1, 2, 3, 4, 5] }, part };
  if (unit === "weekend")
    return { phrase, repeat: { every: "week", days: [0, 6] }, part };
  if (unit === "week" || unit === "weekly")
    return { phrase, repeat: { every: "week" }, part };
  return { phrase, repeat: { every: "day" }, part };
}

/** "every 3 days", "every other Friday": how often, on what, and in which part of the day. */
function readEveryFew(
  few: RegExpExecArray,
  text: string,
  now: Date,
): { when: TaskWhen; marks: Mark[] } | null {
  const step = COUNTS[few[1].toLowerCase()] ?? Number(few[1]);
  const unit = few[2]?.toLowerCase();
  const onDays = few[3] ?? few[4];
  const { mark, ...at } = readClock(text, few[5]?.toLowerCase() ?? "");
  const timed = [spanOf(few, "when"), mark].filter((span) => span !== null);
  if (unit === "hour")
    return {
      when: onSchedule(everyFew(step, unit, at)),
      marks: timed.slice(0, 1),
    };
  if (unit === "day")
    return { when: onSchedule(everyFew(step, unit, at)), marks: timed };
  if (unit === "month") {
    const cron = everyFewMonths(step, at, now);
    return cron ? { when: onSchedule(cron), marks: timed } : null;
  }
  if (step < 1 || step > MAX_WEEKS) return null;
  const days = onDays ? daysIn(onDays) : DEFAULT_REPEAT.days;
  const cron = toCron({ ...DEFAULT_REPEAT, ...at, every: "week", days });
  return {
    when: onSchedule(cron, undefined, { everyWeeks: step }),
    marks: timed,
  };
}

/** The repeat a sentence names and its spans; null when it names none, and no `when` for one no schedule can hold. */
function readRepeat(
  text: string,
  now: Date,
): { when: TaskWhen; marks: Mark[] } | null {
  const few = EVERY_FEW.exec(text);
  if (few) return readEveryFew(few, text, now) ?? { when: NO_WHEN, marks: [] };
  const hourly = spanOf(
    /\b(?:(?:every|each)\s+hour|hourly)\b/i.exec(text),
    "when",
  );
  if (hourly)
    return {
      when: onSchedule(everyFew(1, "hour", DEFAULT_REPEAT)),
      marks: [hourly],
    };
  const read = readDaysOfRepeat(text);
  if (!read) return null;
  const { hour, minute, mark } = readClock(
    text,
    read.part?.toLowerCase() ?? "",
  );
  return {
    when: onSchedule(
      toCron({ ...DEFAULT_REPEAT, ...read.repeat, hour, minute }),
    ),
    marks: [spanOf(read.phrase, "when"), mark].filter((span) => span !== null),
  };
}

/** How a date sits in its sentence: the moment to act, the day it must be done by, or part of what it is about. */
type DateRole = "opens" | "acts" | "deadline" | "about";

const LEADS_IN =
  /(?:^|\s)(by|before|due on|due by|due|on|at|for|from|about|since)\s*$/i;
/** What may follow a date that stands on its own; any other word is the thing the date describes. */
const CLAUSE_ENDS =
  /^\s*(?:$|[,.;:!?)-]|(?:to|and|then|so|but|if|when|with|about|via|using|in|at|from|asking|saying|that|as)\b)/i;

/** Read a date's role, with the word that leads into it taken into its span. */
function placeDate(
  text: string,
  start: number,
  end: number,
): { role: DateRole; isPast: boolean; mark: Mark } {
  const before = text.slice(0, start);
  const lead = LEADS_IN.exec(before);
  const word = lead?.[1].toLowerCase() ?? "";
  const from = lead ? start - lead[0].trimStart().length : start;
  const mark: Mark = { start: from, end, kind: "when" };
  const isPast = ["from", "about", "since"].includes(word);
  const after = text.slice(end);
  const standsAlone = CLAUSE_ENDS.test(after);
  const isFirst = !text
    .slice(0, from)
    .replace(REMIND_ME, "")
    .replace(ASK_GAIA, "")
    .trim();
  if (isPast || word === "for" || /^['’]s\b/.test(after))
    return { role: "about", isPast, mark };
  if (isFirst) return { role: "opens", isPast, mark };
  if (["by", "before"].includes(word) || word.startsWith("due"))
    return { role: "deadline", isPast, mark };
  return { role: standsAlone ? "acts" : "about", isPast, mark };
}

/** The sentence with the spans that set a field taken out: what's left is what the task is. */
function titleWithout(text: string, taken: Mark[]): string {
  let title = "";
  let at = 0;
  for (const mark of [...taken].sort((a, b) => a.start - b.start)) {
    title += `${text.slice(at, mark.start)} `;
    at = Math.max(at, mark.end);
  }
  title = `${title}${text.slice(at)}`
    .replace(/\s+/g, " ")
    .replace(/\s+([,.])/g, "$1")
    .replace(/^[\s,]+|[\s,.]+$/g, "")
    .replace(/^(and|to|then|on)\s+/i, "");
  return title.charAt(0).toUpperCase() + title.slice(1);
}

function readWhen(
  text: string,
  now: Date,
): { when: TaskWhen; marks: Mark[]; role?: DateRole } {
  const watchLead = WATCH_LEAD.exec(text);
  // Only GAIA can say what to watch, and it looks before it answers: that waits until you ask for it.
  if (watchLead)
    return {
      when: { kind: "watch", label: "When it changes", sentence: text.trim() },
      marks: [{ start: 0, end: watchLead[0].length, kind: "when" }],
    };
  for (const [words, trigger] of EVENT_WORDS) {
    const named = words.exec(text);
    if (!named) continue;
    const only = ONLY.exec(text.slice(named.index + named[0].length));
    const condition = only?.[0].trim();
    return {
      when: onEvent(trigger, {
        condition:
          condition && condition.charAt(0).toUpperCase() + condition.slice(1),
      }),
      marks: [
        {
          start: named.index,
          end: named.index + named[0].length + (only?.[0].length ?? 0),
          kind: "when",
        },
      ],
    };
  }
  const repeat = readRepeat(text, now);
  if (repeat) return repeat;
  const [date] = parseDates(text, now, { forwardDate: true });
  if (!date) return { when: NO_WHEN, marks: [] };
  const { role, isPast, mark } = placeDate(
    text,
    date.index,
    date.index + date.text.length,
  );
  if (isPast) return { when: NO_WHEN, marks: [] };
  const known = date.start;
  const time = known.isCertain("hour")
    ? `${String(known.get("hour")).padStart(2, "0")}:${String(known.get("minute") ?? 0).padStart(2, "0")}`
    : undefined;
  const yearly = spanOf(YEARLY.exec(text), "when");
  if (yearly) {
    const { hour, minute } = time
      ? { hour: known.get("hour"), minute: known.get("minute") ?? 0 }
      : DEFAULT_REPEAT;
    const cron = `${minute} ${hour} ${known.get("day")} ${known.get("month")} *`;
    return { when: onSchedule(cron), marks: [yearly, mark] };
  }
  return { when: onDate(known.date(), time), marks: [mark], role };
}

/** Whether GAIA waits for the date: one its work is due by, or about, is no reason to start late. */
const waitsFor = (role: DateRole | undefined, title: string) =>
  role === undefined ||
  role === "opens" ||
  (role === "acts" && !ARRANGES.test(title));

/** Read a sentence, for whoever it says does the task or the assignee already picked. */
export function readSentence(
  text: string,
  { assignee, now = new Date() }: { assignee?: Assignee; now?: Date } = {},
): SentenceReading {
  const read = readWhen(text, now);
  const stops =
    read.when.kind === "schedule" || read.when.kind === "event"
      ? readEnds(text, now)
      : null;
  const appMarks: Mark[] = [];
  const integrations = new Set<string>();
  for (const [words, id] of APP_WORDS) {
    for (const match of text.matchAll(words)) {
      appMarks.push({
        start: match.index,
        end: match.index + match[0].length,
        kind: "app",
      });
      integrations.add(id);
    }
  }
  const priorityHit = PRIORITY_WORDS.map(
    ([words, level]) => [words.exec(text), level] as const,
  ).find(([match]) => match);
  const quiet = QUIET.exec(text);
  const inBrief = IN_BRIEF.exec(text);
  const remind = REMIND_ME.exec(text);
  const askGaia = ASK_GAIA.exec(text);

  const leads = [spanOf(remind, "who"), spanOf(askGaia, "who")];
  const named = [...read.marks, ...leads].filter((mark) => mark !== null);
  const verb = titleWithout(text, named);
  const handsOver =
    !remind &&
    (Boolean(askGaia) ||
      (read.when.kind === "schedule" && !YOUR_CHORES.test(verb)) ||
      read.when.kind === "event" ||
      read.when.kind === "watch" ||
      GAIA_VERBS.test(verb) ||
      GAIA_THINKS.test(verb));
  const isYours = assignee ? assignee === "you" : !handsOver;

  const isKept = isYours || waitsFor(read.role, verb);
  const when = isKept
    ? { ...read.when, ...(stops && { ends: stops.ends }) }
    : NO_WHEN;
  const whenMarks = isKept
    ? [...read.marks, ...(stops ? [stops.mark] : [])]
    : [];
  // An event, a watch or the day a thing is for stays in the title: "add it to Notion" alone loses what "it" is.
  const staysInTitle =
    when.kind === "event" || when.kind === "watch" || read.role === "about";
  const says = [
    ...whenMarks,
    spanOf(priorityHit?.[0] ?? null, "priority"),
    spanOf(quiet, "delivery"),
    spanOf(inBrief, "delivery"),
    ...leads,
  ].filter((mark) => mark !== null);
  const title = titleWithout(
    text,
    staysInTitle ? says.filter((mark) => !read.marks.includes(mark)) : says,
  );
  let delivery: Delivery = inBrief ? "brief" : "now";
  if (quiet) delivery = "silent";
  return {
    title,
    assignee: isYours ? "you" : "gaia",
    when,
    integrations: isYours ? [] : [...integrations],
    priority: priorityHit?.[1] ?? "none",
    delivery,
    // App words only light up when GAIA will use the app.
    marks: [...says, ...(isYours ? [] : appMarks)],
  };
}

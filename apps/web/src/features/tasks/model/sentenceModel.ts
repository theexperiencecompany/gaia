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
  /^(remind me to|i need to|i have to|i should|don'?t forget to)\b/i;
const ASK_GAIA = /^(ask gaia to|have gaia|gaia,?|can you)\b/i;

/** Verbs that hand work over: GAIA does the task, rather than you being reminded of it. */
const GAIA_VERBS =
  /^(summari[sz]e|draft|reply|research|find|check|send|triage|watch|track|monitor|collect|compile|prepare|book|clean up|sort|label|archive|post|update|write|review)\b/i;

const WEEKDAYS = [
  "sunday",
  "monday",
  "tuesday",
  "wednesday",
  "thursday",
  "friday",
  "saturday",
];

const PART_OF_DAY: Record<string, number> = {
  morning: 8,
  afternoon: 14,
  evening: 18,
  night: 21,
};

const REPEAT =
  /\b(every|each) (day|weekday|week|month|morning|evening|night|(sun|mon|tues|wednes|thurs|fri|satur)day)( (morning|afternoon|evening|night))?\b|\b(daily|weekly|monthly)\b/i;
const AT_TIME = /\bat (\d{1,2})(:(\d{2}))? ?(am|pm)?\b/i;

/** A regex match as a span of the sentence. */
function spanOf(match: RegExpExecArray | null, kind: MarkKind): Mark | null {
  if (!match) return null;
  return { start: match.index, end: match.index + match[0].length, kind };
}

/** "every Monday", "every weekday morning", "daily at 9am": the repeat it names and its spans. */
function readRepeat(text: string): { repeat: Repeat; marks: Mark[] } | null {
  const phrase = REPEAT.exec(text);
  if (!phrase) return null;
  const unit = (phrase[2] ?? phrase[6]).toLowerCase();
  const part = (phrase[5] ?? (unit in PART_OF_DAY ? unit : "")).toLowerCase();
  const at = AT_TIME.exec(text);
  let hour = PART_OF_DAY[part] ?? 9;
  let minute = 0;
  if (at) {
    hour =
      (Number(at[1]) % 12) +
      (at[4]?.toLowerCase() === "pm" || (!at[4] && Number(at[1]) < 7) ? 12 : 0);
    minute = Number(at[3] ?? 0);
  }
  const day = WEEKDAYS.indexOf(unit);
  let every: Repeat["every"] = "day";
  if (unit === "month" || unit === "monthly") every = "month";
  else if (day >= 0 || ["week", "weekly", "weekday"].includes(unit))
    every = "week";
  let days = [1];
  if (unit === "weekday") days = [1, 2, 3, 4, 5];
  else if (day >= 0) days = [day];
  const marks = [spanOf(phrase, "when"), spanOf(at, "when")].filter(
    (mark): mark is Mark => mark !== null,
  );
  return { repeat: { every, days, dayOfMonth: 1, hour, minute }, marks };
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

function readWhen(text: string, now: Date): { when: TaskWhen; marks: Mark[] } {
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
  const repeat = readRepeat(text);
  if (repeat)
    return { when: onSchedule(toCron(repeat.repeat)), marks: repeat.marks };
  const [date] = parseDates(text, now, { forwardDate: true });
  if (!date) return { when: { kind: "anytime" }, marks: [] };
  const known = date.start;
  const time = known.isCertain("hour")
    ? `${String(known.get("hour")).padStart(2, "0")}:${String(known.get("minute") ?? 0).padStart(2, "0")}`
    : undefined;
  return {
    when: onDate(known.date(), time),
    marks: [
      { start: date.index, end: date.index + date.text.length, kind: "when" },
    ],
  };
}

export function readSentence(text: string, now = new Date()): SentenceReading {
  const read = readWhen(text, now);
  const stops =
    read.when.kind === "schedule" || read.when.kind === "event"
      ? readEnds(text, now)
      : null;
  const when = stops ? { ...read.when, ends: stops.ends } : read.when;
  const whenMarks = stops ? [...read.marks, stops.mark] : read.marks;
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

  const taken = [
    ...whenMarks,
    spanOf(priorityHit?.[0] ?? null, "priority"),
    spanOf(quiet, "delivery"),
    spanOf(inBrief, "delivery"),
    spanOf(remind, "who"),
    spanOf(askGaia, "who"),
  ].filter((mark): mark is Mark => mark !== null);
  // An event or a watch stays in the title: "add it to Notion" alone loses what "it" is.
  const keepsTrigger = when.kind === "event" || when.kind === "watch";
  const triggerMarks = new Set(read.marks);
  const title = titleWithout(
    text,
    keepsTrigger ? taken.filter((mark) => !triggerMarks.has(mark)) : taken,
  );
  const handsOver =
    !remind &&
    (Boolean(askGaia) ||
      when.kind === "schedule" ||
      when.kind === "event" ||
      when.kind === "watch" ||
      GAIA_VERBS.test(title));
  const isYours = !handsOver;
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
    marks: [...taken, ...(isYours ? [] : appMarks)],
  };
}

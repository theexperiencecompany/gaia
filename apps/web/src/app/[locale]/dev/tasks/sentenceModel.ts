import { parse as parseDates } from "chrono-node";

import type { Assignee, TaskWhen } from "./taskModel";
import { onDate, onEvent, onSchedule, type Repeat, toCron } from "./whenModel";

/**
 * What one typed sentence says about a new task: what it is, who does it, when,
 * and which apps it needs. Prototype reading for the demo; the API's create call
 * reads the same sentence with the model and returns these four fields.
 */
export interface SentenceReading {
  title: string;
  assignee: Assignee;
  when: TaskWhen;
  integrations: string[];
}

const APP_WORDS: [RegExp, string][] = [
  [/\b(gmail|e-?mails?|inbox)\b/i, "gmail"],
  [/\b(calendar|meetings?)\b/i, "googlecalendar"],
  [/\bslack\b/i, "slack"],
  [/\bnotion\b/i, "notion"],
  [/\b(github|pull requests?|PRs?)\b/, "github"],
  [/\blinear\b/i, "linear"],
  [/\b(google )?sheets?\b/i, "googlesheets"],
  [/\b(google )?docs?\b/i, "googledocs"],
  [/\btodoist\b/i, "todoist"],
];

/** App events a sentence can name, most specific first. */
const EVENT_WORDS: [RegExp, string][] = [
  [
    /\bwhen(ever)? (i )?(get|receive) an? (new )?e-?mail\b/i,
    "gmail_new_message",
  ],
  [/\bwhen(ever)? (someone|anyone) e-?mails me\b/i, "gmail_new_message"],
  [
    /\bwhen(ever)? (a|my) meeting (is about to start|starts)\b/i,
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

/** "every Monday", "every weekday morning", "daily at 9am": the repeat it names and the words it took. */
function readRepeat(text: string): { repeat: Repeat; matched: string } | null {
  const phrase =
    /\b(every|each) (day|weekday|week|month|morning|evening|night|(sun|mon|tues|wednes|thurs|fri|satur)day)( (morning|afternoon|evening|night))?|\b(daily|weekly|monthly)\b/i.exec(
      text,
    );
  if (!phrase) return null;
  const unit = (phrase[2] ?? phrase[6]).toLowerCase();
  const part = (phrase[5] ?? (unit in PART_OF_DAY ? unit : "")).toLowerCase();
  const at = /\bat (\d{1,2})(:(\d{2}))? ?(am|pm)?\b/i.exec(text);
  let hour = PART_OF_DAY[part] ?? 9;
  let minute = 0;
  if (at) {
    hour =
      (Number(at[1]) % 12) +
      (at[4]?.toLowerCase() === "pm" || (!at[4] && Number(at[1]) < 7) ? 12 : 0);
    minute = Number(at[3] ?? 0);
  }
  const day = WEEKDAYS.indexOf(unit);
  const every: Repeat["every"] =
    unit === "month" || unit === "monthly"
      ? "month"
      : day >= 0 || unit === "week" || unit === "weekly" || unit === "weekday"
        ? "week"
        : "day";
  const days = unit === "weekday" ? [1, 2, 3, 4, 5] : day >= 0 ? [day] : [1];
  const matched = [phrase[0], at?.[0]].filter(Boolean).join("|");
  return { repeat: { every, days, dayOfMonth: 1, hour, minute }, matched };
}

/** Verbs that hand work over: GAIA does the task, rather than you being reminded of it. */
const GAIA_VERBS =
  /^(summari[sz]e|draft|reply|research|find|check|send|triage|watch|track|monitor|collect|compile|prepare|book|clean up|sort|label|archive|post|update|write)\b/i;

const REMIND_ME =
  /^(remind me to|i need to|i have to|i should|don't forget to)\s+/i;

function cleanTitle(text: string, taken: string[]): string {
  let title = text;
  for (const words of taken)
    for (const part of words.split("|")) title = title.replace(part, " ");
  title = title
    .replace(REMIND_ME, "")
    .replace(/\s+/g, " ")
    .replace(/^[\s,]+|[\s,.]+$/g, "");
  return title.charAt(0).toUpperCase() + title.slice(1);
}

export function readSentence(text: string, now = new Date()): SentenceReading {
  const sentence = text.trim();
  const integrations = [
    ...new Set(
      APP_WORDS.filter(([words]) => words.test(sentence)).map(([, id]) => id),
    ),
  ];
  const taken: string[] = [];
  let when: TaskWhen = { kind: "anytime" };

  const event = EVENT_WORDS.find(([words]) => words.test(sentence));
  const repeat = readRepeat(sentence);
  if (event) {
    const named = event[0].exec(sentence);
    const after = named ? sentence.slice(named.index + named[0].length) : "";
    const only = ONLY.exec(after)?.[0].trim();
    when = onEvent(
      event[1],
      only && only.charAt(0).toUpperCase() + only.slice(1),
    );
    // The title keeps the trigger: "add it to Notion" alone loses what "it" is.
  } else if (repeat) {
    when = onSchedule(toCron(repeat.repeat));
    taken.push(repeat.matched);
  } else {
    const [date] = parseDates(sentence, now, { forwardDate: true });
    if (date) {
      const known = date.start;
      const time = known.isCertain("hour")
        ? `${String(known.get("hour")).padStart(2, "0")}:${String(known.get("minute") ?? 0).padStart(2, "0")}`
        : undefined;
      when = onDate(known.date(), time);
      taken.push(date.text);
    }
  }

  const handsOver =
    !REMIND_ME.test(sentence) &&
    (when.kind === "schedule" ||
      when.kind === "event" ||
      GAIA_VERBS.test(cleanTitle(sentence, taken)));
  return {
    title: cleanTitle(sentence, taken),
    assignee: handsOver ? "gaia" : "you",
    when,
    integrations,
  };
}

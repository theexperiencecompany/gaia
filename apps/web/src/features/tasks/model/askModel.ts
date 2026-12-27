import type { AskFact, AskGroup, AskOption } from "@shared/api/generated";
import { format, isToday, parseISO } from "date-fns";

import type {
  AskGroupView,
  AskItem,
  AskingTask,
  AskNotice,
  AskWords,
  DueWords,
  QuickReplies,
  TextPart,
} from "@/features/tasks/model/askModel.types";
import type { Task, TaskWhen } from "@/features/tasks/model/taskModel.types";
import { onDate } from "@/features/tasks/model/whenModel";

export const isAsking = (task: Task): task is AskingTask =>
  task.ask !== undefined;

/** What there is to do, in the order the list shows it. */
const GROUPS: { key: AskGroup; title: string }[] = [
  { key: "decide", title: "Decide" },
  { key: "reply", title: "Reply" },
  { key: "fix", title: "Fix" },
  { key: "follow_up", title: "Follow up" },
  { key: "look", title: "Have a look" },
  { key: "missed", title: "You missed these" },
];

/** What there is to do about an ask, as the list says it. */
export const groupTitle = ({ ask }: AskingTask): string =>
  GROUPS.find(({ key }) => key === ask.group)?.title ?? "Needs you";

/** The date a task must be done by, whichever of its Whens says so. */
/** When it must be answered by: until when the answer is of use, else when the task is due. */
function dueOf(task: Task): TaskWhen | undefined {
  const until = task.ask?.answer_by && parseISO(task.ask.answer_by);
  if (until) return onDate(until, format(until, "HH:mm"));
  return [task.when, ...task.others].find(
    (when) => when.kind === "at" && when.date && !when.triggerId,
  );
}

const nearestFirst = (a: Task, b: Task) =>
  (dueOf(a)?.order ?? Number.POSITIVE_INFINITY) -
    (dueOf(b)?.order ?? Number.POSITIVE_INFINITY) || 0;

export const isQuickReplies = (item: AskItem): item is QuickReplies =>
  "replies" in item;

export const QUICK_REPLIES_ID = "quick-replies";
/** Fewer than this are as quick to answer one at a time. */
const QUICK_FROM = 3;
const QUICK_MAX_CHARS = 280;

/** Nothing in it binds you, needs explaining or has a deadline, and it is read at a glance. */
const isQuick = (task: AskingTask) =>
  task.ask.group === "reply" &&
  !task.ask.problem &&
  !task.ask.because &&
  !dueOf(task) &&
  (task.ask.draft?.body.length ?? Number.POSITIVE_INFINITY) <= QUICK_MAX_CHARS;

/** The asks under what there is to do about them, nearest deadline first; an empty group is left out. */
export function groupsOf(tasks: AskingTask[]): AskGroupView[] {
  const quick = tasks.filter(isQuick).sort(nearestFirst);
  const together: QuickReplies[] =
    quick.length < QUICK_FROM ? [] : [{ id: QUICK_REPLIES_ID, replies: quick }];
  const alone = tasks.filter((task) => !together[0]?.replies.includes(task));
  return GROUPS.map(({ key, title }) => {
    const own: AskItem[] = alone
      .filter((task) => task.ask.group === key)
      .sort(nearestFirst);
    return { key, title, items: key === "reply" ? [...own, ...together] : own };
  }).filter((group) => group.items.length > 0);
}

/** A sentence as a heading: without its full stop, unless that ends an abbreviation such as p.m. */
const asHeading = (sentence: string) =>
  sentence.replace(/(?<![\s.]\p{L})\.$/u, "");

/**
 * An ask in the order it is read: what it is about, then what is asked. What somebody else wants is
 * what it is about; of a task you gave GAIA, that is the name you know it by.
 */
export function wordsOf(item: AskItem): AskWords {
  if (isQuickReplies(item)) return quickWords(item);
  const { title, ask } = item;
  const { happened, prompt: question } = ask;
  if (happened && (ask.mail || ask.draft))
    return { about: asHeading(happened), question };
  // Which mails reached nobody is the news; where they go now is on the card.
  if (happened && ask.mails.length > 0)
    return { about: title, happened, question, line: happened };
  // Its name stands right above, so the sentence does not say it again.
  const said = happened?.replace(`“${title}”`, "This");
  return { about: title, happened: said, question };
}

/** It waits for an app you have to sign in to, which its card shows. */
export const isMissingApp = ({ ask }: AskingTask) =>
  (ask.kind === "connect" || ask.kind === "reconnect") && Boolean(ask.connects);

/** An ask as the title over its card, which says the question itself when an app is missing. */
export function titleOf(task: AskingTask): AskWords {
  const words = wordsOf(task);
  return isMissingApp(task) && words.happened
    ? { about: words.about, question: words.happened }
    : words;
}

/** "You never answered. It was for Friday.": what a row says of a question whose time went by. */
export function missedLine({ ask }: AskingTask): string {
  const said = "You never answered.";
  if (!ask.answer_by) return said;
  const by = parseISO(ask.answer_by);
  const day = isToday(by) ? "today" : format(by, "EEEE, MMMM d");
  return `${said} It was for ${day}.`;
}

/** What a row says under its name: more than this is read on its card. */
const LINE_MAX_CHARS = 60;

/** What is asked, short enough for one line of a list: what came up goes first when it is long. */
export function lineOf({ happened, question, line }: AskWords): string {
  if (line) return line;
  const whole = [happened, question].filter(Boolean).join(" ");
  return whole.length > LINE_MAX_CHARS ? question : whole;
}

/** Names said out before the rest become a count. */
const NAMES_SAID = 3;

function quickWords({ replies }: QuickReplies): AskWords {
  const names = replies.map(({ ask }) => ask.draft?.call_name ?? "");
  const said = names.slice(0, NAMES_SAID);
  const left = names.length - said.length;
  return {
    about: `${replies.length} people need a short answer`,
    happened: `${said.join(", ")}${left > 0 ? ` and ${left} more` : ""}.`,
    question: "Read what I wrote?",
  };
}

/** What there is to pick from; facts are there only when GAIA compared them. */
export const optionsOf = ({ ask }: AskingTask): AskOption[] =>
  ask.options && ask.options.length > 0
    ? ask.options
    : ask.choices.map((name) => ({ name, facts: [] }));

const YES_NO = ["yes", "no"];

/** A question a yes or a no answers, which are buttons and not something to pick from, unless its time went by. */
export const isYesNo = (task: AskingTask) => {
  if (task.ask.is_missed) return false;
  const answers = optionsOf(task).map(({ name }) => name.toLowerCase());
  return (
    answers.length === YES_NO.length &&
    YES_NO.every((answer) => answers.includes(answer))
  );
};

/** "Today by 12 PM", "By Friday", "By January 5", or that the time for an answer went by; unset when nothing is due. */
export function dueWords(task: Task): DueWords | undefined {
  if (task.ask?.is_missed)
    return { text: "You never answered", isPressing: true };
  const due = dueOf(task);
  if (!due?.date) return undefined;
  const day = parseISO(due.date);
  const away = due.order ?? 0;
  const time = due.time && parseISO(`${due.date}T${due.time}`);
  const clock =
    time && format(time, time.getMinutes() === 0 ? "h a" : "h:mm a");
  if (away < 0) return { text: "Overdue", isPressing: true };
  if (away === 0)
    return { text: clock ? `Today by ${clock}` : "Today", isPressing: true };
  const on =
    away === 1 ? "tomorrow" : format(day, away < 7 ? "EEEE" : "MMMM d");
  return {
    text: [`By ${on}`, clock].filter(Boolean).join(", "),
    isPressing: false,
  };
}

/** What is said straight under an ask's title: what went wrong with it before, then when it is due. */
export function noticesOf(task: AskingTask): AskNotice[] {
  const { problem } = task.ask;
  const due = dueWords(task);
  return [
    ...(problem
      ? [{ kind: "problem", text: problem, isPressing: true } as const]
      : []),
    ...(due ? [{ kind: "due", ...due } as const] : []),
  ];
}

/** Cuts a sentence at the facts in it, so each can show where it comes from. */
export function cutAtFacts(text: string, facts: AskFact[]): TextPart[] {
  const found = facts
    .map((fact) => ({
      fact,
      at: text.toLowerCase().indexOf(fact.text.toLowerCase()),
    }))
    .filter(({ at }) => at !== -1)
    .sort((a, b) => a.at - b.at);
  const parts: TextPart[] = [];
  let read = 0;
  for (const { fact, at } of found) {
    // Two facts on the same words: the first one has them.
    if (at < read) continue;
    if (at > read) parts.push({ text: text.slice(read, at) });
    read = at + fact.text.length;
    parts.push({ text: text.slice(at, read), fact });
  }
  if (read < text.length) parts.push({ text: text.slice(read) });
  return parts;
}

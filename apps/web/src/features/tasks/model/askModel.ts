import type { AskFact, AskGroup } from "@shared/api/generated";
import { format, parseISO } from "date-fns";

import type {
  AskGroupView,
  AskItem,
  AskingTask,
  DueWords,
  QuickReplies,
  TextPart,
} from "@/features/tasks/model/askModel.types";
import type { Task, TaskWhen } from "@/features/tasks/model/taskModel.types";

export const isAsking = (task: Task): task is AskingTask =>
  task.ask !== undefined;

/** What there is to do, in the order the list shows it. */
const GROUPS: { key: AskGroup; title: string }[] = [
  { key: "decide", title: "Decide" },
  { key: "reply", title: "Reply" },
  { key: "fix", title: "Fix" },
  { key: "follow_up", title: "Follow up" },
  { key: "look", title: "Have a look" },
];

/** The date a task must be done by, whichever of its Whens says so. */
const dueOf = (task: Task): TaskWhen | undefined =>
  [task.when, ...task.others].find(
    (when) => when.kind === "at" && when.date && !when.triggerId,
  );

const nearestFirst = (a: Task, b: Task) =>
  (dueOf(a)?.order ?? Number.POSITIVE_INFINITY) -
    (dueOf(b)?.order ?? Number.POSITIVE_INFINITY) || 0;

/** The one text a yes puts in front of somebody, as GAIA wrote it: yours to change first. */
export const writtenText = ({ ask }: AskingTask): string | undefined => {
  if (ask.draft) return ask.draft.body;
  if (ask.actions.length !== 1) return undefined;
  const texts = ask.actions[0].details.flatMap(({ written }) => written ?? []);
  return texts.length === 1 ? texts[0] : undefined;
};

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

export const quickRepliesLine = ({ replies }: QuickReplies) =>
  `${replies.length} people need a short answer.`;
export const QUICK_REPLIES_QUESTION = "Read what I wrote?";

export const sendLabel = (ticked: number, all: number) =>
  ticked === all ? `Send all ${all}` : `Send ${ticked}`;

/** "Today by 12 PM", "By Friday", "By January 5"; unset when nothing is due. */
export function dueWords(task: Task): DueWords | undefined {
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
  if (away === 1) return { text: "By tomorrow", isPressing: false };
  return {
    text: `By ${format(day, away < 7 ? "EEEE" : "MMMM d")}`,
    isPressing: false,
  };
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

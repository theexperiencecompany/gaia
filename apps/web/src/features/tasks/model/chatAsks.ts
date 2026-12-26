import type { AskStep } from "@shared/api/generated";
import { SCREEN_ITEM_KIND, type ScreenItem } from "@shared/conversation";

import { isAsking } from "@/features/tasks/model/askModel";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import {
  answeredStep,
  askedStep,
  askedToDoStep,
  decisionSteps,
  droppedStep,
} from "@/features/tasks/model/chatAskSteps";
import type {
  ChatAsk,
  ChatAsks,
  ChatItem,
  ChatNow,
  GivenAnswer,
} from "@/features/tasks/model/chatAsks.types";
import {
  type ChatRun,
  isAnswer,
  NOTICE,
  noticeIn,
  resultIn,
  runsOf,
  type StoppedWork,
  stoppedIn,
} from "@/features/tasks/model/chatRuns";

/** The row of an ask no message holds. */
export const LAST_ASK_ID = "ask";

type Places = Map<string, ChatAsk>;

const isSince = (at: string, before: string) =>
  Date.parse(at) >= Date.parse(before);

/** How something asked then ended, before the chat itself says so; unset while nobody can tell. */
function endingSoFar(
  askedAt: string,
  { task, readAt, given }: ChatNow,
): AskStep | undefined {
  if (given && isSince(given.step.at, askedAt)) return given.step;
  // A task read before it was asked says nothing of how that ended.
  if (!task || readAt < Date.parse(askedAt)) return undefined;
  return task.state === "running" ? answeredStep(null) : undefined;
}

/** How a question ended by what the chat holds since; words you typed in the chat stand there already. */
function endingIn(since: ScreenItem[], next: ChatRun["next"]) {
  const answer = since.find(isAnswer);
  if (answer) return answeredStep(null, answer.at);
  if (!next) return undefined;
  const { wake, at } = next;
  if (wake.kind !== "answer" || !wake.answered) return droppedStep(at);
  const words = wake.answered;
  const isTyped = since.some(
    (item) =>
      item.kind === SCREEN_ITEM_KIND.USER && item.message.text.includes(words),
  );
  return answeredStep(isTyped ? null : words, at);
}

/** The question a run ended on: the card while it waits, then what was asked and what you said. */
function questionAsk(
  notice: ChatItem<"notice">,
  { items, next }: ChatRun,
  waits: AskingTask | undefined,
  now: ChatNow,
): ChatAsk {
  const ended = endingIn(items.slice(items.indexOf(notice) + 1), next);
  const isOpen =
    waits?.ask.kind === "question" || waits?.ask.kind === "connect";
  if (!ended && isOpen) return { open: waits, steps: [] };
  // The server puts what GAIA has first and the question last (ask_user).
  const found = notice.bubbles.join("\n\n").split("\n\n");
  const question = found.pop() ?? "";
  const asked = askedStep(question, {
    text: found.join("\n\n") || null,
    at: notice.at,
  });
  const ending = ended ?? endingSoFar(notice.at, now);
  return { steps: ending ? [asked, ending] : [asked] };
}

function placeQuestions(
  places: Places,
  runs: ChatRun[],
  waits: AskingTask | undefined,
  now: ChatNow,
) {
  for (const run of runs) {
    const notice = noticeIn(run, NOTICE.asked);
    if (notice) places.set(notice.id, questionAsk(notice, run, waits, now));
  }
}

/** What a run stopped at: the card while any of it waits, then what you said. */
function approvalAsk(
  { run: { next }, approvals, reports }: StoppedWork,
  open: AskingTask | undefined,
  now: ChatNow,
): ChatAsk {
  const told =
    reports.flatMap(({ bubbles }) => bubbles).join("\n\n") || undefined;
  const asked = askedToDoStep(approvals, told);
  const waiting = approvals.filter(({ status }) => status === "waiting");
  const isHeld = waiting.some(
    ({ approval_id }) =>
      !open?.ask.actions.some(({ id }) => id === approval_id),
  );
  const held = isHeld && asked.at ? endingSoFar(asked.at, now) : undefined;
  const steps = decisionSteps(approvals, next?.at);
  if (held) steps.push(held);
  if (open) return { open, told, steps };
  if (steps.length === 0 && waiting.length === 0) steps.push(droppedStep());
  return { steps: [asked, ...steps] };
}

/** One card asks for all that waits, where GAIA stopped last. */
function placeApprovals(
  places: Places,
  stopped: StoppedWork[],
  waits: AskingTask | undefined,
  now: ChatNow,
) {
  const asks = new Set(waits?.ask.actions.map(({ id }) => id));
  const isAsked = ({ approvals }: StoppedWork) =>
    approvals.some(({ approval_id }) => asks.has(approval_id));
  const newest = stopped.findLast(isAsked);
  for (const each of stopped)
    if (each === newest || !isAsked(each))
      places.set(
        each.work.id,
        approvalAsk(each, each === newest ? waits : undefined, now),
      );
}

/** An ask nothing in the chat asked by name stands with the result to read, or the news it came with. */
function placeWithMessage(places: Places, open: AskingTask, run: ChatRun) {
  if (open.ask.kind === "read") {
    const result = resultIn(run);
    if (result)
      places.set(result.id, { open, steps: [], isUnderMessage: true });
    return;
  }
  const news = noticeIn(run, NOTICE.news);
  if (news)
    places.set(news.id, { open, told: news.bubbles.join("\n\n"), steps: [] });
}

/** Whether the chat holds the ask you just answered, so the answer belongs there. */
const isInChat = (
  { askId, asked }: GivenAnswer,
  runs: ChatRun[],
  stopped: StoppedWork[],
) =>
  runs.some((run) =>
    noticeIn(run, NOTICE.asked)?.bubbles.some((text) => text.includes(asked)),
  ) ||
  stopped.some(({ approvals }) =>
    approvals.some(({ approval_id }) => approval_id === askId),
  );

/** What stands after all messages: an ask none of them holds, or what you just answered to one. */
function lastOf(
  places: Places,
  waits: AskingTask | undefined,
  given: GivenAnswer | undefined,
  { items, isWorking }: ChatNow,
): ChatAsk | undefined {
  if (waits)
    return isWorking || [...places.values()].some(({ open }) => open)
      ? undefined
      : { open: waits, steps: [] };
  const isNewest = items.every(({ at }) => given && isSince(given.step.at, at));
  return given && isNewest
    ? { steps: [askedStep(given.asked), given.step] }
    : undefined;
}

/** The rows that only say again what a card says: GAIA's report of what it asks, and that you answered it. */
function hiddenBy(runs: ChatRun[], stopped: StoppedWork[]): Set<string> {
  const reports = stopped.flatMap((each) => each.reports.map(({ id }) => id));
  const answers = runs.flatMap((run) => {
    const isShown =
      run.next?.wake.kind === "answer"
        ? noticeIn(run, NOTICE.asked)
        : run.next?.wake.kind === "approval" &&
          stopped.some((each) => each.run === run);
    return run.next && isShown ? [run.next.id] : [];
  });
  return new Set([...reports, ...answers]);
}

function endsOn(
  places: Places,
  last: ChatAsk | undefined,
  items: readonly ScreenItem[],
): string | undefined {
  if (last) return last.open && LAST_ASK_ID;
  const end = items.at(-1);
  // Work has more on its row than its card.
  if (!end || end.kind === SCREEN_ITEM_KIND.WORK) return undefined;
  const ask = places.get(end.id);
  return ask?.open && !ask.isUnderMessage ? end.id : undefined;
}

/** What a task's chat shows of what GAIA asked: where each card stands, and which rows it makes needless. */
export function chatAsksOf(now: ChatNow): ChatAsks {
  const { items, task } = now;
  const waits = task && isAsking(task) ? task : undefined;
  const runs = runsOf(items);
  const stopped = stoppedIn(runs);
  const places: Places = new Map();
  placeApprovals(places, stopped, waits, now);
  placeQuestions(places, runs, waits, now);
  if (waits && ![...places.values()].some(({ open }) => open))
    placeWithMessage(places, waits, runs[runs.length - 1]);
  const loose =
    now.given && !isInChat(now.given, runs, stopped) ? now.given : undefined;
  const last = lastOf(places, waits, loose, now);
  return {
    byRow: places,
    hidden: hiddenBy(runs, stopped),
    last,
    endsOn: endsOn(places, last, items),
  };
}

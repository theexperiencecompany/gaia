import type { AskStep, LastAnswer, TaskNeed } from "@shared/api/generated";

import { BOT_PLATFORM_LABELS, isBotPlatform } from "@/config/botPlatforms";
import type { ShownTicks } from "@/features/tasks/model/askEdits.types";
import { isYesNo, optionsOf } from "@/features/tasks/model/askModel";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import { stepOf } from "@/features/tasks/model/chatAskSteps";
import type { Task } from "@/features/tasks/model/taskModel.types";

/** How an ask ended while its page was open, as that page shows it. */
export interface AskEnding {
  /** Where it was answered, or that nobody has to any more. */
  said: string;
  isAnswered: boolean;
  /** The answer in words, where nothing on the page shows it. */
  step?: AskStep;
  /** GAIA works on what you said right now; its chat, once it has one, shows how. */
  working?: { chatId?: string };
  /** What the ask's content takes: the option that was picked and what it was for, only to be read. */
  fields: { picked?: string; ticks: ShownTicks };
}

const OVER = "GAIA no longer needs this";
const NO_TICKS: ShownTicks = { ticked: [], isTicked: () => undefined };

/** Words to one of these are no answer to it: they give GAIA something to do, and it comes back with that. */
const SETS_TO_WORK: TaskNeed[] = ["read", "connect", "reconnect"];
export const setsToWork = (kind: TaskNeed) => SETS_TO_WORK.includes(kind);

/** How long before it was seen to end the answer to an ask can have been given, where nobody noted when it was asked. */
const JUST_BEFORE_MS = 60_000;

/** The task's last answer, when that was to this very ask and not to one before it. */
function answerTo(
  { id, ask }: AskingTask,
  last: LastAnswer | undefined,
  endedAt: number,
): LastAnswer | undefined {
  const { asked_at: askedAt, actions } = ask;
  const since = askedAt ? Date.parse(askedAt) : endedAt - JUST_BEFORE_MS;
  if (!last || Date.parse(last.at) < since) return undefined;
  const ids = [id, ask.id, ...actions.map((action) => action.id)];
  return last.about.some((each) => ids.includes(each)) ? last : undefined;
}

function placeOf({ given_in: chat }: LastAnswer): string {
  if (!chat) return "";
  return isBotPlatform(chat)
    ? ` in ${BOT_PLATFORM_LABELS[chat]}`
    : " in a chat";
}

/** The answer as the chat about the task says it; a yes opens to what they changed first. */
function stepWith(
  { answer, words, about, at }: LastAnswer,
  task: AskingTask,
): AskStep | undefined {
  const step = stepOf(task, {
    answer,
    words,
    approval_ids: task.ask.actions
      .map(({ id }) => id)
      .filter((id) => about.includes(id)),
  });
  return step && { ...step, at, text: answer === "yes" ? words : step.text };
}

/** What became of an ask that no longer waits, from the task as the server has it now. */
export function endingOf(
  task: AskingTask,
  now: Task | undefined,
  /** When it was seen to wait no more (epoch ms). */
  endedAt: number,
): AskEnding {
  const { connects, kind } = task.ask;
  const last = answerTo(task, now?.lastAnswer, endedAt);
  if (!last) {
    const isConnected = now?.apps.some(
      (app) => app.id === connects && app.isConnected,
    );
    return {
      said: isConnected ? "Connected" : OVER,
      isAnswered: Boolean(isConnected),
      fields: { ticks: NO_TICKS },
    };
  }
  const { answer, words, about } = last;
  // A yes or a no was a button, which is not on the page any more.
  const picked =
    answer === "say" && !isYesNo(task)
      ? optionsOf(task).find(({ name }) => name === words)?.name
      : undefined;
  const isWorking =
    answer === "say" && setsToWork(kind) && now?.state === "running";
  return {
    said: isWorking
      ? "GAIA is on it"
      : `${kind === "read" ? "Read" : "Answered"}${placeOf(last)}`,
    isAnswered: true,
    step: picked ? undefined : stepWith(last, task),
    working: isWorking ? { chatId: now.chatId } : undefined,
    fields: {
      picked,
      ticks: { ticked: about, isTicked: (id) => about.includes(id) },
    },
  };
}

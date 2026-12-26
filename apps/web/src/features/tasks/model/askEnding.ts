import type { AskStep, LastAnswer } from "@shared/api/generated";

import { BOT_PLATFORM_LABELS, isBotPlatform } from "@/config/botPlatforms";
import type { ShownTicks } from "@/features/tasks/model/askEdits";
import { isYesNo, optionsOf } from "@/features/tasks/model/askModel";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import {
  answeredStep,
  putOffStep,
  saidStep,
} from "@/features/tasks/model/chatAskSteps";
import type { Task } from "@/features/tasks/model/taskModel.types";

/** How an ask ended while its page was open, as that page shows it. */
export interface AskEnding {
  /** Where it was answered, or that nobody has to any more. */
  said: string;
  isAnswered: boolean;
  /** The option on the page that was picked. */
  picked?: string;
  /** The answer in words, where no option on the page shows it. */
  step?: AskStep;
  /** What of several things it was for, to be read and not changed. */
  ticks: ShownTicks;
}

const OVER = "GAIA no longer needs this";

/** The task's last answer, when that was to this very ask and not to one before it. */
function answerTo(
  { id, ask }: AskingTask,
  last: LastAnswer | undefined,
): LastAnswer | undefined {
  const { asked_at: askedAt, actions } = ask;
  if (!last || !askedAt || Date.parse(last.at) < Date.parse(askedAt))
    return undefined;
  const ids = [id, ask.id, ...actions.map((action) => action.id)];
  return last.about.some((each) => ids.includes(each)) ? last : undefined;
}

function placeOf({ given_in: chat }: LastAnswer): string {
  if (!chat) return "";
  return isBotPlatform(chat)
    ? ` in ${BOT_PLATFORM_LABELS[chat]}`
    : " in a chat";
}

/** The answer as the chat about the task says it. */
function stepOf(
  { way, words, about, at }: LastAnswer,
  { ask }: AskingTask,
): AskStep | undefined {
  switch (way) {
    case "words":
      return answeredStep(words, at);
    case "later":
      return putOffStep(at);
    case "read":
      return undefined;
    case "yes":
    case "no": {
      const of = ask.actions.length || 1;
      return saidStep(way, Math.min(about.length, of), of, { text: words, at });
    }
  }
}

const NO_TICKS: ShownTicks = { ticked: [], isTicked: () => undefined };

/** What became of an ask that no longer waits, from the task as the server has it now. */
export function endingOf(task: AskingTask, now: Task | undefined): AskEnding {
  const { connects } = task.ask;
  const answer = answerTo(task, now?.lastAnswer);
  if (!answer) {
    const isConnected = now?.apps.some(
      (app) => app.id === connects && app.isConnected,
    );
    return {
      said: isConnected ? "Connected" : OVER,
      isAnswered: Boolean(isConnected),
      ticks: NO_TICKS,
    };
  }
  const { way, words, about } = answer;
  // A yes or a no was a button, which is not on the page any more.
  const picked =
    way === "words" && !isYesNo(task)
      ? optionsOf(task).find(({ name }) => name === words)?.name
      : undefined;
  return {
    said: `${way === "read" ? "Read" : "Answered"}${placeOf(answer)}`,
    isAnswered: true,
    picked,
    step: picked ? undefined : stepOf(answer, task),
    ticks: { ticked: about, isTicked: (id) => about.includes(id) },
  };
}

import type { LinkAnswerRequest } from "@shared/api/generated";

import { taskPath } from "@/features/tasks/constants";
import { canWait } from "@/features/tasks/model/askButtons";
import {
  groupsOf,
  isAsking,
  isQuickReplies,
} from "@/features/tasks/model/askModel";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import type { Task } from "@/features/tasks/model/taskModel.types";

/** Right does it, left leaves it for later. */
export type Way = "yes" | "later";

/** What throwing a card one way comes to. */
export interface Throw {
  label: string;
  /** What GAIA is told; unset when nothing is, and the card only steps aside. */
  body?: LinkAnswerRequest;
  /** Said with an Undo beside it, for what can be taken back. */
  undoable?: string;
  /** Put right in GAIA itself, on this page of it. */
  opens?: string;
}

/** What the user did to a card before they threw it. */
export interface CardEdits {
  /** The mail or message in their own words. */
  words?: string;
  /** The offered answer they picked. */
  picked?: string;
  /** The approvals still ticked. */
  ticked: string[];
}

/** Everything that waits, one card each, in the order the list shows it. */
export const cardsOf = (tasks: Task[]): AskingTask[] =>
  groupsOf(tasks.filter(isAsking))
    .flatMap((group) => group.items)
    .flatMap((item) => (isQuickReplies(item) ? item.replies : [item]));

const howMany = (word: string, ticked: number, all: number) => {
  if (all < 2) return word;
  return ticked === all ? `${word} to all ${all}` : `${word} to ${ticked}`;
};

/** What a throw to the right does; unset while the card still needs words or a pick. */
export function yesOf(
  { id, ask }: AskingTask,
  { words, picked, ticked }: CardEdits,
): Throw | undefined {
  switch (ask.kind) {
    case "draft": {
      const them = ask.draft?.call_name ?? "them";
      return {
        label: `Send to ${them}`,
        body: { answer: "yes", words },
        undoable: `Sending to ${them}`,
      };
    }
    case "approval":
      if (ticked.length === 0) return undefined;
      return {
        label: howMany("Yes", ticked.length, ask.actions.length),
        body: { answer: "yes", approval_ids: ticked, words },
        undoable: "Going ahead",
      };
    case "question":
      return picked === undefined
        ? undefined
        : { label: picked, body: { answer: "say", words: picked } };
    case "read":
      return { label: "Got it", body: { answer: "yes" } };
    case "connect":
    case "reconnect":
      if (ask.connects)
        return {
          label: ask.kind === "connect" ? "Connect" : "Sign in",
          opens: `/integrations?connect=${encodeURIComponent(ask.connects)}`,
        };
      return { label: "Fix it", opens: taskPath(id) };
    default:
      return { label: "Fix it", opens: taskPath(id) };
  }
}

/** The no to what GAIA wants to do; unset when there is nothing to refuse. */
export const noOf = (
  { ask }: AskingTask,
  { ticked }: CardEdits,
): Throw | undefined =>
  ask.kind === "approval" && ticked.length > 0
    ? {
        label: howMany("No", ticked.length, ask.actions.length),
        body: { answer: "no", approval_ids: ticked },
        undoable: "Left undone",
      }
    : undefined;

/** A throw to the left: put off until tomorrow, or simply left where it was. */
export const laterOf = (task: AskingTask): Throw =>
  canWait(task)
    ? { label: "Tomorrow", body: { answer: "later" } }
    : { label: "Later" };

/** What words to GAIA are for on this card; unset where it has nothing to do with them. */
export const sayingOf = (
  { ask }: AskingTask,
  { ticked }: CardEdits,
): string | undefined => {
  if (ask.kind === "question") return "Your answer";
  const isChangeable =
    ask.kind === "draft" || (ask.kind === "approval" && ticked.length > 0);
  return isChangeable ? "What should change?" : undefined;
};

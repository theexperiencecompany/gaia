import type { LinkAnswerRequest } from "@shared/api/generated";
import {
  ASK_AGAIN,
  CHANGE_OR_INSTEAD,
  DROP_IT,
  INSTEAD,
  NAME_A_PLACE,
  ON_IT,
  STOP_WATCHING,
  taskPath,
} from "@/features/tasks/constants";
import { writtenOf } from "@/features/tasks/model/actionModel";
import {
  canWait,
  decideLabel,
  isLost,
  isSecondTry,
  leaveOutLabel,
  watchLabel,
} from "@/features/tasks/model/askButtons";
import {
  groupsOf,
  isAsking,
  isQuickReplies,
  isYesNo,
  optionsOf,
} from "@/features/tasks/model/askModel";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import type {
  CardEdits,
  Saying,
  Throw,
} from "@/features/tasks/model/deckModel.types";
import { isRepeating } from "@/features/tasks/model/taskModel";
import type { Task } from "@/features/tasks/model/taskModel.types";
import type { Changeable } from "@/features/tasks/stores/askEditsStore";

/** Everything that waits, one card each, in the order the list shows it. */
export const cardsOf = (tasks: Task[]): AskingTask[] =>
  groupsOf(tasks.filter(isAsking))
    .flatMap((group) => group.items)
    .flatMap((item) => (isQuickReplies(item) ? item.replies : [item]));

/** An answer in words, as a button of its own. */
const saying = (words: string): Throw => ({
  label: words,
  body: { answer: "say", words },
  undoable: ON_IT,
});

/** What the user changed in what they say yes to: one text by itself, several by what each is for. */
function ownWords(
  ticked: string[],
  own: CardEdits["own"],
): Pick<LinkAnswerRequest, "words" | "words_for"> {
  if (ticked.length === 1) return { words: own[ticked[0]] };
  const changed = ticked.filter((id) => own[id] !== undefined);
  return { words_for: Object.fromEntries(changed.map((id) => [id, own[id]])) };
}

/** What a throw to the right does; unset while the card still needs words or a pick. */
export function yesOf(
  task: AskingTask,
  { words, own, picked, ticked }: CardEdits,
): Throw | undefined {
  const { id, ask } = task;
  if (ask.asked_back) return undefined;
  if (isLost(task)) {
    if (!ask.elsewhere) return undefined;
    return { label: watchLabel(ask.elsewhere), body: { answer: "yes" } };
  }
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
        label: isSecondTry(task)
          ? "Send again"
          : decideLabel("yes", task, ticked.length),
        body: {
          answer: "yes",
          approval_ids: ticked,
          ...ownWords(ticked, own),
        },
        undoable: "Going ahead",
      };
    case "question":
      if (isYesNo(task)) return saying("Yes");
      if (ask.is_missed && picked === undefined)
        return { label: ASK_AGAIN, body: { answer: "again" } };
      return picked === undefined ? undefined : saying(picked);
    case "undelivered": {
      const [again] = ask.choices;
      return again === undefined
        ? undefined
        : { label: again, body: { answer: "say", words: again } };
    }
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

/** What a card still needs before it can go to the right; unset when only words will do, or nothing is missing. */
export function neededOf(
  task: AskingTask,
  { picked, ticked }: CardEdits,
): string | undefined {
  const { ask } = task;
  if (ask.asked_back) return undefined;
  if (ask.kind === "approval" && ticked.length === 0)
    return decideLabel("yes", task, 0);
  const isUnpicked =
    ask.kind === "question" && !isYesNo(task) && picked === undefined;
  return isUnpicked && optionsOf(task).length > 0 ? "Choose one" : undefined;
}

/** The no to what GAIA wants to do or was asked; unset when there is nothing to refuse. */
export function noOf(
  task: AskingTask,
  { ticked }: CardEdits,
): Throw | undefined {
  if (task.ask.asked_back) return undefined;
  if (task.ask.is_missed && !isRepeating(task.when))
    return { label: DROP_IT, body: { answer: "drop" } };
  if (isLost(task)) return { label: STOP_WATCHING, body: { answer: "drop" } };
  if (task.ask.kind === "question" && isYesNo(task)) return saying("No");
  if (task.ask.kind === "undelivered")
    return { label: leaveOutLabel(task), body: { answer: "no" } };
  if (task.ask.kind !== "approval" || ticked.length === 0) return undefined;
  return {
    label: isSecondTry(task)
      ? leaveOutLabel(task)
      : decideLabel("no", task, ticked.length),
    body: { answer: "no", approval_ids: ticked },
    undoable: "Left undone",
  };
}

/** A throw to the left: put off until tomorrow, or simply left where it was. */
export const laterOf = (task: AskingTask): Throw =>
  canWait(task)
    ? { label: "Tomorrow", body: { answer: "later" } }
    : { label: "Later" };

/** What a yes would send, as it reads now; unset when some of it has no text to change. */
function textsOf(
  { id, ask: { draft, actions } }: AskingTask,
  { words, own, ticked }: CardEdits,
): Changeable[] | undefined {
  if (draft) return [{ id, now: words ?? draft.body, to: draft.to_name }];
  const chosen = actions.filter((action) => ticked.includes(action.id));
  const texts = chosen.flatMap((action) => {
    const written = writtenOf(action);
    if (!written) return [];
    const to = action.to ?? undefined;
    return [{ id: action.id, now: own[action.id] ?? written, to }];
  });
  return texts.length === chosen.length ? texts : undefined;
}

/** What words to GAIA are for on this card; unset where it has nothing to do with them. */
export function sayingOf(
  task: AskingTask,
  edits: CardEdits,
): Saying | undefined {
  const { kind, asked_back } = task.ask;
  if (asked_back) return undefined;
  if (kind === "question") return { label: "Answer in your own words" };
  if (isLost(task)) return { label: NAME_A_PLACE };
  if (kind === "undelivered") return { label: "Or give another address" };
  if (kind !== "draft" && (kind !== "approval" || edits.ticked.length === 0))
    return undefined;
  const texts = textsOf(task, edits);
  if (!texts) return { label: INSTEAD };
  return {
    label:
      texts.length === 1
        ? CHANGE_OR_INSTEAD
        : `Change all ${texts.length}, or say what to do instead`,
    texts,
  };
}

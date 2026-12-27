import type { AskButton } from "@shared/api/generated";

import { CHANGE_OR_INSTEAD, taskPath } from "@/features/tasks/constants";
import { writtenOf } from "@/features/tasks/model/actionModel";
import {
  groupsOf,
  isAsking,
  isQuickReplies,
} from "@/features/tasks/model/askModel";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import { buttonsOf, requestOf } from "@/features/tasks/model/askWays";
import type {
  AskEdits,
  LaterTime,
  ShownButton,
} from "@/features/tasks/model/askWays.types";
import type { Saying, Throw } from "@/features/tasks/model/deckModel.types";
import type { Task } from "@/features/tasks/model/taskModel.types";
import type { Changeable } from "@/features/tasks/stores/askEditsStore";

/** Everything that waits, one card each, in the order the list shows it. */
export const cardsOf = (tasks: Task[]): AskingTask[] =>
  groupsOf(tasks.filter(isAsking))
    .flatMap((group) => group.items)
    .flatMap((item) => (isQuickReplies(item) ? item.replies : [item]));

/** The page of GAIA where a button is pressed for real: the phone page is signed in to nothing. */
function opensAt(
  { id, ask: { connects } }: AskingTask,
  { opens }: AskButton,
): string | undefined {
  if (!opens) return undefined;
  return opens === "sign_in" && connects
    ? `/integrations?connect=${encodeURIComponent(connects)}`
    : taskPath(id);
}

/** What each button under a card does, for a press or a throw. */
export function throwsOf(task: AskingTask, edits: AskEdits) {
  const asThrow = (shown: ShownButton | undefined): Throw | undefined => {
    if (!shown) return undefined;
    const { button, short, isReady } = shown;
    return {
      label: short,
      isReady,
      request: requestOf(task, button, edits),
      undoable: button.is_undoable ? (button.said ?? undefined) : undefined,
      opens: opensAt(task, button),
    };
  };
  const { main, other } = buttonsOf(task, edits);
  return { yes: asThrow(main), no: asThrow(other) };
}

/** A throw to the left: put off until a time you choose, or simply left where it was. */
export const laterOf = ({ ask: { ways } }: AskingTask): Throw => ({
  label: "Later",
  isReady: true,
  asksWhen: ways.later.length > 0,
});

/** The throw to the left once you said when. */
export const laterAt = ({ at, said }: LaterTime): Throw => ({
  label: "Later",
  isReady: true,
  request: { answer: "later", at },
  undoable: said,
});

/** What a yes would send, as it reads now; unset when some of it has no text to change. */
function textsOf(
  { id, ask: { draft, actions } }: AskingTask,
  { words, own, ticked }: AskEdits,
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
  edits: AskEdits,
): Saying | undefined {
  const { draft, actions, ways } = task.ask;
  if (!draft && actions.length === 0) return ways.field ?? undefined;
  if (!draft && edits.ticked.length === 0) return undefined;
  const texts = textsOf(task, edits);
  if (!texts) return ways.field ?? undefined;
  return {
    label:
      texts.length === 1
        ? CHANGE_OR_INSTEAD
        : `Change all ${texts.length}, or say what to do instead`,
    texts,
  };
}

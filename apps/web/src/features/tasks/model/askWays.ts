import type { AskButton, LinkAnswerRequest } from "@shared/api/generated";

import type { AskingTask } from "@/features/tasks/model/askModel.types";
import type {
  AskEdits,
  ShownButton,
} from "@/features/tasks/model/askWays.types";

/** Where what you picked, or how many you ticked, stands in a label the server wrote. */
const CHOSEN = "{chosen}";

/** A label longer than this is cut on a phone's button, where what you picked says enough. */
const SHORT_LABEL_CHARS = 24;

const fill = (label: string, chosen: string | number) =>
  label.replace(CHOSEN, () => `${chosen}`);

/** One button as it stands with what you did on the ask so far; unset while it is not offered. */
function shownNow(
  button: AskButton,
  { actions }: AskingTask["ask"],
  { picked, ticked }: AskEdits,
): ShownButton | undefined {
  const { label, short, needs, label_until, label_chosen } = button;
  const isMissing =
    (needs === "pick" && picked === undefined) ||
    (needs === "ticks" && ticked.length === 0);
  if (isMissing)
    return label_until
      ? { button, label: label_until, short: label_until, isReady: false }
      : undefined;
  const isPart = needs === "ticks" && ticked.length < actions.length;
  if (label_chosen && (needs === "pick" || isPart)) {
    const filled = fill(label_chosen, picked ?? ticked.length);
    const isLong = picked && filled.length > SHORT_LABEL_CHARS;
    return {
      button,
      label: filled,
      short: isLong ? picked : filled,
      isReady: true,
    };
  }
  return { button, label, short: short ?? label, isReady: true };
}

/** The button that does what is asked and the no beside it, as they stand now. */
export function buttonsOf({ ask }: AskingTask, edits: AskEdits) {
  const shown = ask.ways.buttons.flatMap(
    (button) => shownNow(button, ask, edits) ?? [],
  );
  const mains = shown.filter(({ button }) => button.is_main);
  const main = mains.find(({ isReady }) => isReady) ?? mains.at(0);
  return {
    // GAIA is changing a text of it, so what would go out is not what you asked for yet.
    main: main && { ...main, isReady: main.isReady && !edits.isChanging },
    other: shown.find(({ button }) => !button.is_main),
  };
}

/** What you changed in what you say yes to: one text by itself, several by what each is for. */
function ownWords(
  ticked: string[],
  own: AskEdits["own"],
): Pick<LinkAnswerRequest, "words" | "words_for"> {
  if (ticked.length === 1) return { words: own[ticked[0]] };
  const changed = ticked.filter((id) => own[id] !== undefined);
  return { words_for: Object.fromEntries(changed.map((id) => [id, own[id]])) };
}

/** The files that stay behind, of those on the ticked actions. */
function leftOut(
  { actions }: AskingTask["ask"],
  { ticked, filesOut = [] }: AskEdits,
): Pick<LinkAnswerRequest, "without_files"> {
  const out = actions
    .filter(({ id }) => ticked.includes(id))
    .flatMap(({ files }) => files.map(({ id }) => id))
    .filter((id) => filesOut.includes(id));
  return out.length > 0 ? { without_files: out } : {};
}

/** What pressing a button tells GAIA; unset when it opens something instead. */
export function requestOf(
  { ask }: AskingTask,
  { answer, needs, words }: AskButton,
  edits: AskEdits,
): LinkAnswerRequest | undefined {
  const { words: draft, own, picked, ticked } = edits;
  if (!answer) return undefined;
  if (answer === "say")
    return { answer, words: needs === "pick" ? picked : words };
  if (ask.actions.length === 0)
    return answer === "yes" ? { answer, words: draft } : { answer };
  return {
    answer,
    approval_ids: ticked,
    ...(answer === "yes" && {
      ...ownWords(ticked, own),
      ...leftOut(ask, edits),
    }),
  };
}

/** Only its settings put it right, so its card has no page of its own to open. */
export const isFixedInSettings = ({ ask }: AskingTask) =>
  ask.ways.buttons.some(
    ({ opens }) => opens === "settings" || opens === "start",
  );

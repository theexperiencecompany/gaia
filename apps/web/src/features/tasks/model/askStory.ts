import type { AskStep, TaskNeed } from "@shared/api/generated";

import { LOOKING_INTO_IT } from "@/features/tasks/constants";
import { areMessages } from "@/features/tasks/model/actionModel";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import { isOneParagraph, plainText } from "@/features/tasks/model/plainText";

/** Where an ask stands now: what GAIA says of it, and what it has to show for it. */
export interface GaiaPart {
  /** GAIA's own words; unset when it said none. */
  line?: string;
  /** When it said them, when that was before it asked. */
  at?: string | null;
  /** What GAIA did, for when there are none. */
  did: string;
  /** It is doing that right now. */
  isBusy?: boolean;
  /** A second paragraph under the line. */
  note?: string;
  /** The rest of what GAIA told you when it got here, as markdown. */
  more?: string;
  /** What it found, too long or too structured to be said in a line, as markdown. */
  found?: string;
}

/** A paragraph longer than this is something to read, not something said. */
const SAID_MAX_CHARS = 480;

const DID: Record<Exclude<TaskNeed, "approval">, string> = {
  question: "needs your answer",
  draft: "wrote this",
  read: "finished this",
  blind: "is still trying",
  broken_link: "doesn't know when to start",
  connect: "needs your sign-in",
  reconnect: "needs your sign-in",
  undelivered: "couldn't deliver this",
};

function didOf({ ask: { kind, actions } }: AskingTask): string {
  if (kind !== "approval") return DID[kind];
  if (areMessages(actions))
    return actions.length > 1 ? "wrote these" : "wrote this";
  return actions.length > 1 ? "is ready to do these" : "is ready to do this";
}

/** What GAIA made stays that once you answered; anything else was only asked. */
const isMade = ({ ask: { kind, actions } }: AskingTask) =>
  kind === "draft" ||
  kind === "read" ||
  kind === "undelivered" ||
  (kind === "approval" && areMessages(actions));

/** GAIA's part of an ask nobody has to answer any more. */
export const pastPart = (part: GaiaPart, task: AskingTask): GaiaPart => ({
  ...part,
  did: isMade(task) ? part.did : "asked you this",
  isBusy: false,
});

/** The first line of what GAIA told you, whole, and the rest of it. */
function toldIn({ did, text }: AskStep): { line: string; more?: string } {
  const [line = did, ...rest] = (text ?? did).split("\n");
  return { line, more: rest.join("\n").trim() || undefined };
}

/** What a card in the list has room for: what began it, and what was said since GAIA asked. */
export function inShort(before: AskStep[]): AskStep[] {
  const [first, ...since] = before;
  if (!first) return [];
  const talk = since.findLastIndex(({ is_talk }) => !is_talk) + 1;
  return [first, ...since.slice(talk)];
}

/**
 * What led to an ask, and where GAIA stands now. The last thing GAIA told you is what it says now
 * when it added nothing since, so its part is never an empty name.
 */
export function storyOf(
  task: AskingTask,
  /** What GAIA wrote in the chat as it asked, which mostly says again what the card does. */
  told?: string,
): {
  before: AskStep[];
  now: GaiaPart;
} {
  const { story = [], because, found, asked_back } = task.ask;
  if (asked_back)
    return { before: story, now: { did: LOOKING_INTO_IT, isBusy: true } };
  const did = didOf(task);
  if (task.ask.result)
    // The run's own last words say again what the result does.
    return {
      before: story.at(-1)?.by === "gaia" ? story.slice(0, -1) : story,
      now: { did },
    };
  const isSaid =
    found && found.length <= SAID_MAX_CHARS && isOneParagraph(found);
  const said = isSaid ? plainText(found) : undefined;
  const shown = said ? undefined : (found ?? undefined);
  const last = story.at(-1);
  // What you asked back is replied to first, and the rest of what it has comes after.
  if (last?.is_talk && last.by === "gaia")
    return {
      before: story.slice(0, -1),
      now: {
        ...toldIn(last),
        at: last.at,
        did,
        note: because ?? said,
        found: shown,
      },
    };
  if (because)
    return {
      before: story,
      now: { line: because, did, note: said, found: shown, more: told },
    };
  if (told) return { before: story, now: { did, found: shown, more: told } };
  if (said) return { before: story, now: { line: said, did } };
  if (last?.by !== "gaia") return { before: story, now: { did, found: shown } };
  return {
    before: story.slice(0, -1),
    now: { ...toldIn(last), at: last.at, did, found: shown },
  };
}

import type { AskStep, TaskNeed } from "@shared/api/generated";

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

/** The first line of what GAIA told you, whole, and the rest of it. */
function toldIn({ did, text }: AskStep): { line: string; more?: string } {
  const [line = did, ...rest] = (text ?? did).split("\n");
  return { line, more: rest.join("\n").trim() || undefined };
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
  const { story = [], because, found } = task.ask;
  const did = didOf(task);
  const isSaid =
    found && found.length <= SAID_MAX_CHARS && isOneParagraph(found);
  const said = isSaid ? plainText(found) : undefined;
  const shown = said ? undefined : (found ?? undefined);
  if (because)
    return {
      before: story,
      now: { line: because, did, note: said, found: shown, more: told },
    };
  if (told) return { before: story, now: { did, found: shown, more: told } };
  if (said) return { before: story, now: { line: said, did } };
  const last = story.at(-1);
  if (last?.by !== "gaia") return { before: story, now: { did, found: shown } };
  return {
    before: story.slice(0, -1),
    now: { ...toldIn(last), at: last.at, did, found: shown },
  };
}

import type { AskAction } from "@shared/api/generated";

import { type IsShared, ownPart } from "@/features/tasks/model/ownParts";

/** The text one action puts in front of somebody; unset when it writes nothing. */
export const writtenOf = ({ details }: AskAction): string | undefined =>
  details.find(({ written }) => written)?.written ?? undefined;

/** What there is to know of an action beside that text. */
export const factsOf = ({ details }: AskAction) =>
  details.filter(({ written }) => !written);

/** Every one of them is a message to somebody, so a yes sends them. */
export const areMessages = (actions: AskAction[]) =>
  actions.length > 0 &&
  actions.every((action) => action.to && writtenOf(action));

/** An action as its row is headed. */
export interface ActionHeading {
  title: string;
  about?: string;
  /** The address behind the name, which tells two people of one name apart. */
  aside?: string;
}

/** "Hi Rohan," at the top of a letter: the name it greets, in the languages GAIA writes in most. */
const GREETING =
  /^\s*(?:hi|hey|hello|dear|good (?:morning|afternoon|evening)|hallo|liebe[rs]?|guten (?:tag|morgen)|hola|bonjour|salut|cher|chère|ciao|olá|caro|cara|hej|namaste)\s+(\p{Lu}[\p{L}'’.-]*(?: \p{Lu}[\p{L}'’.-]*){0,2})\s*[,!.\n]/iu;

/** Who a letter is to, by the name it greets them with; unset when it greets nobody by name. */
const greetedIn = (text: string): string | undefined =>
  GREETING.exec(text)?.[1];

/**
 * How each of several actions is headed: messages by who gets them and what tells one from the next,
 * anything else by what it does. isShared is what the messages all say, unset when they are not all messages.
 */
export function headingOf(
  { to, about, headline }: AskAction,
  text: string,
  { isShared, isSameSubject }: { isShared?: IsShared; isSameSubject: boolean },
): ActionHeading {
  if (!isShared || !to) return { title: headline };
  const own = isSameSubject ? ownPart(text, isShared) : undefined;
  const name = greetedIn(text);
  return {
    title: name ?? to,
    about: own ?? about ?? undefined,
    aside: name && to,
  };
}

/** They are all about the same, so their subjects do not tell them apart. */
export const areSameSubject = (actions: AskAction[]) =>
  new Set(actions.map(({ about }) => about)).size === 1;

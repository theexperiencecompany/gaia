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
}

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
  return { title: to, about: own ?? about ?? undefined };
}

/** They are all about the same, so their subjects do not tell them apart. */
export const areSameSubject = (actions: AskAction[]) =>
  new Set(actions.map(({ about }) => about)).size === 1;

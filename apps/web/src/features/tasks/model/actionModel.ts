import type { AskAction, AskSentMail } from "@shared/api/generated";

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

/** Mails you said yes to, by whether anybody has them. */
export const mailsBy = (mails: AskSentMail[]) => ({
  lost: mails.filter(({ fate }) => fate !== "went_out"),
  arrived: mails.filter(({ fate }) => fate === "went_out"),
});

/** Said of a mail nobody gave a reason for. */
const NO_REASON = "They never got it";
/** A mail's reason said of whoever it was for, so the same trouble is one reason: "Their inbox is full". */
const reasonOf = ({ trouble, to }: AskSentMail): string =>
  trouble
    ?.replace(to, "their address")
    .replace(/^The (.+?) of their address/, "Their $1")
    .replace(/^their/, "Their") ?? NO_REASON;

/** Mails by why nobody has them, the commonest reason first. */
export function byTrouble(
  mails: AskSentMail[],
): { why: string; mails: AskSentMail[] }[] {
  const groups = new Map<string, AskSentMail[]>();
  for (const mail of mails) {
    const why = reasonOf(mail);
    groups.set(why, [...(groups.get(why) ?? []), mail]);
  }
  return [...groups]
    .map(([why, same]) => ({ why, mails: same }))
    .toSorted((a, b) => b.mails.length - a.mails.length);
}

/** An action as its row is headed. */
export interface ActionHeading {
  title: string;
  about?: string;
  /** The address behind the name, which tells two people of one name apart. */
  aside?: string;
}

/**
 * How each of several actions is headed: messages by who gets them and what tells one from the next,
 * anything else by what it does. isShared is what the messages all say, unset when they are not all messages.
 */
export function headingOf(
  { to, name, about, headline }: AskAction,
  text: string,
  { isShared, isSameSubject }: { isShared?: IsShared; isSameSubject: boolean },
): ActionHeading {
  if (!isShared || !to) return { title: headline };
  const own = isSameSubject ? ownPart(text, isShared) : undefined;
  return {
    title: name ?? to,
    about: own ?? about ?? undefined,
    aside: name ? to : undefined,
  };
}

/** They are all about the same, so their subjects do not tell them apart. */
export const areSameSubject = (actions: AskAction[]) =>
  new Set(actions.map(({ about }) => about)).size === 1;

import type { TaskAskResponse } from "@shared/api/generated";

import { mailsBy } from "@/features/tasks/model/actionModel";

/** How words read that may name another address: ready to send to, not yet, or something to tell GAIA. */
export interface AddressReading {
  isReady: boolean;
  /** What is off about it so far. */
  problem?: string;
  /** Words with no address in them, which GAIA takes as they are. */
  isWords: boolean;
}

const WHOLE = /^[^\s@,;]+@[^\s@,;]+\.[a-z]{2,}$/i;

/** Looks over what is typed before it can be sent. */
export type ReadWords = (text: string) => AddressReading;

/** What looks over the words to an ask that wants another address; unset for any other. */
export function addressReaderOf({
  ways,
  mails,
}: TaskAskResponse): ReadWords | undefined {
  if (ways.field?.takes !== "address") return undefined;
  const lost = mailsBy(mails).lost.map(({ to }) => to);
  return (text) => readAddress(text, lost);
}

/** Reads what was typed where a new address goes; lost are those that failed before. */
export function readAddress(text: string, lost: string[]): AddressReading {
  const parts = text.split(/[\s,;]+/).filter((part) => part.includes("@"));
  if (parts.length === 0) return { isReady: true, isWords: true };
  const again = parts.find((part) =>
    lost.some((address) => address.toLowerCase() === part.toLowerCase()),
  );
  if (again)
    return {
      isReady: false,
      isWords: false,
      problem: "That's the one that came back",
    };
  if (!parts.every((part) => WHOLE.test(part)))
    return {
      isReady: false,
      isWords: false,
      problem: "That isn't a whole address yet",
    };
  return { isReady: true, isWords: false };
}

"use client";

import { useState } from "react";

import { isQuickReplies } from "@/features/tasks/model/askModel";
import type {
  AskItem,
  AskingTask,
} from "@/features/tasks/model/askModel.types";
import { placeAmong, placeLeft } from "@/features/tasks/model/askPlace";

/** An ask on its page. */
interface OpenAsk {
  task: AskingTask;
  /** Where it stands, or last stood, in the list. */
  at: number;
  /** When the page began to show it, by the list it was read from (epoch ms). */
  since: number;
  /** When a list first came without it; it stays as it was until the reader moves on. */
  endedAt?: number;
}

/** Whether a task still asks the same: the same question, or what is left of the same approvals. */
const isSameAsk = ({ ask: before }: AskingTask, { ask: now }: AskingTask) =>
  before.kind === now.kind &&
  (before.id === now.id ||
    before.actions.some(({ id }) =>
      now.actions.some((each) => each.id === id),
    ));

/** Follows the open ask while it waits, and holds it as it was last seen once it does not. */
function follow(
  seen: OpenAsk | undefined,
  now: AskingTask | undefined,
  at: number,
  readAt: number,
): OpenAsk | undefined {
  if (now && (!seen || isSameAsk(seen.task, now))) {
    const isAsItWas =
      seen?.task === now && seen.at === at && seen.endedAt === undefined;
    return isAsItWas ? seen : { task: now, at, since: seen?.since ?? readAt };
  }
  return seen && seen.endedAt === undefined
    ? { ...seen, endedAt: readAt }
    : seen;
}

/** Whether a line is this task, or the short replies it is one of. */
const isIn = (item: AskItem, taskId: string) =>
  item.id === taskId ||
  (isQuickReplies(item) && item.replies.some(({ id }) => id === taskId));

/** The ask open on its page. One answered or dropped elsewhere stays there until you move on. */
export function useOpenAsk(
  openId: string | null,
  asks: AskItem[],
  /** When that list was read (epoch ms). */
  readAt: number,
  onOpen: (task: { id: string }) => void,
) {
  const [seen, setSeen] = useState<OpenAsk>();
  const held = seen?.task.id === openId ? seen : undefined;
  const at = asks.findIndex((item) => openId !== null && isIn(item, openId));
  const item: AskItem | undefined = asks[at];
  const quick = item && isQuickReplies(item) ? item : undefined;
  // The one you are reading stays on its page when the short replies become enough to read together.
  const now = quick
    ? held && quick.replies.find(({ id }) => id === openId)
    : (item as AskingTask | undefined);
  const ask = follow(held, now, at, readAt);
  if (ask !== seen) setSeen(ask);
  const isOver = ask?.endedAt !== undefined;
  return {
    ask,
    quick: ask ? undefined : quick,
    place: isOver
      ? placeLeft(asks, ask.at, onOpen, now && (() => setSeen(undefined)))
      : placeAmong(asks, item?.id, onOpen),
  };
}

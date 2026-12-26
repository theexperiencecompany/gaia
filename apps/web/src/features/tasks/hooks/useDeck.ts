"use client";

import type { LinkAnswerResponse } from "@shared/api/generated";
import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { askLinkApi } from "@/features/tasks/api/askLinkApi";
import { taskKeys } from "@/features/tasks/api/queryKeys";
import { ON_IT } from "@/features/tasks/constants";
import { isLost } from "@/features/tasks/model/askButtons";
import type {
  AskingTask,
  Rewrite,
} from "@/features/tasks/model/askModel.types";
import { cardsOf } from "@/features/tasks/model/deckModel";
import type { Throw, Way } from "@/features/tasks/model/deckModel.types";
import { toTask } from "@/features/tasks/model/toTask";

const REPLY_REFETCH_MS = 2000;

/** An answer that can still be taken back. */
export interface Undoable {
  taskId: string;
  message: string;
  /** Settles once the server has the answer, true when it took it. */
  taken: Promise<boolean>;
}

/** What waits for the user as a stack of cards, and every answer to the one in front. */
export function useDeck(token: string) {
  const [gone, setGone] = useState<string[]>([]);
  const [way, setWay] = useState<Way>("yes");
  const [undoable, setUndoable] = useState<Undoable>();
  const loaded = useQuery({
    queryKey: taskKeys.askLink(token),
    queryFn: () => askLinkApi.list(token),
    retry: false,
    refetchOnWindowFocus: false,
    // What you asked back is replied to on its card.
    refetchInterval: ({ state }) =>
      state.data?.tasks.some(({ ask }) => ask?.asked_back)
        ? REPLY_REFETCH_MS
        : false,
  });
  const now = useMemo(
    () => cardsOf(loaded.data?.tasks.map((row) => toTask(row)) ?? []),
    [loaded.data],
  );
  // The stack keeps the order and the cards it opened with; only their words follow the server.
  const [opened, setOpened] = useState<AskingTask[]>();
  if (!opened && loaded.data) setOpened(now);
  const cards = (opened ?? []).map(
    (card) => now.find(({ id }) => id === card.id) ?? card,
  );
  const waiting = cards.filter(({ id }) => !gone.includes(id));

  const putBack = (taskId: string) =>
    setGone((ids) => ids.filter((id) => id !== taskId));

  /** What became of the card; unset when its answer was refused, which the API client says, and it comes back. */
  const tell = async (
    taskId: string,
    body: NonNullable<Throw["body"]>,
  ): Promise<LinkAnswerResponse | undefined> => {
    try {
      return await askLinkApi.answer(token, taskId, body);
    } catch {
      putBack(taskId);
      setUndoable((last) => (last?.taskId === taskId ? undefined : last));
      return undefined;
    }
  };
  const tellIfTaken = async (...what: Parameters<typeof tell>) =>
    (await tell(...what)) !== undefined;

  return {
    loaded,
    waiting,
    total: cards.length,
    undoable,
    /** Where the last card went. */
    way,

    /** Has GAIA change one text the way you say; it stays on its card until you say yes. */
    rewrite: async (
      taskId: string,
      ...[now, change, { to, approvalIds = [] } = {}]: Parameters<Rewrite>
    ): ReturnType<Rewrite> => {
      const { text } = await askLinkApi.rewrite(token, taskId, {
        text: now,
        change,
        to: to ?? null,
        approval_ids: approvalIds,
      });
      // It does something else now, so there is nothing left on the card to say yes to.
      if (text === null) setGone((ids) => [...ids, taskId]);
      return text;
    },

    /** Puts a card aside and tells GAIA what that means. */
    answer: (
      task: AskingTask,
      toward: Way,
      { body, undoable: message }: Throw,
    ) => {
      setWay(toward);
      setGone((ids) => [...ids, task.id]);
      if (!body) return;
      const taken = tellIfTaken(task.id, body);
      setUndoable(message ? { taskId: task.id, message, taken } : undefined);
    },

    undo: async ({ taskId, taken }: Undoable) => {
      setUndoable(undefined);
      if ((await taken) && (await tellIfTaken(taskId, { answer: "undo" })))
        putBack(taskId);
    },
    forgetUndo: () => setUndoable(undefined),

    /** Answers a card with words: what GAIA asked, or a yes with a change it makes first. */
    say: async (
      task: AskingTask,
      words: string,
      ticked: string[],
    ): Promise<boolean> => {
      const body = { answer: "say", words, approval_ids: ticked } as const;
      setWay("yes");
      if (task.ask.kind !== "question" && !isLost(task)) {
        // Under way at once, so there is nothing to take back.
        setGone((ids) => [...ids, task.id]);
        setUndoable(undefined);
        return tellIfTaken(task.id, body);
      }
      const heard = await tell(task.id, body);
      if (!heard) return false;
      if (heard.is_asked_back) {
        await loaded.refetch();
        return true;
      }
      setGone((ids) => [...ids, task.id]);
      const taken = Promise.resolve(true);
      // Where a watch looks is settled at once; only an answer is held.
      setUndoable(
        isLost(task) ? undefined : { taskId: task.id, message: ON_IT, taken },
      );
      return true;
    },
  };
}

export type Deck = ReturnType<typeof useDeck>;

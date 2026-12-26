"use client";

import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { askLinkApi } from "@/features/tasks/api/askLinkApi";
import { taskKeys } from "@/features/tasks/api/queryKeys";
import { ON_IT } from "@/features/tasks/constants";
import type {
  AskingTask,
  Rewrite,
} from "@/features/tasks/model/askModel.types";
import { cardsOf } from "@/features/tasks/model/deckModel";
import type { Throw, Way } from "@/features/tasks/model/deckModel.types";
import { toTask } from "@/features/tasks/model/toTask";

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

  /** The API client says why an answer is refused, and its card comes back. */
  const tell = async (
    taskId: string,
    body: NonNullable<Throw["body"]>,
  ): Promise<boolean> => {
    try {
      await askLinkApi.answer(token, taskId, body);
      return true;
    } catch {
      putBack(taskId);
      setUndoable((last) => (last?.taskId === taskId ? undefined : last));
      return false;
    }
  };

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
      const taken = tell(task.id, body);
      setUndoable(message ? { taskId: task.id, message, taken } : undefined);
    },

    undo: async ({ taskId, taken }: Undoable) => {
      setUndoable(undefined);
      if ((await taken) && (await tell(taskId, { answer: "undo" })))
        putBack(taskId);
    },
    forgetUndo: () => setUndoable(undefined),

    /** Answers a card with words: what GAIA asked, or a yes with a change it makes first. */
    say: (
      task: AskingTask,
      words: string,
      ticked: string[],
    ): Promise<boolean> => {
      setWay("yes");
      setGone((ids) => [...ids, task.id]);
      const taken = tell(task.id, {
        answer: "say",
        words,
        approval_ids: ticked,
      });
      // Only an answer is held; a yes with a change is under way at once.
      setUndoable(
        task.ask.kind === "question"
          ? { taskId: task.id, message: ON_IT, taken }
          : undefined,
      );
      return taken;
    },
  };
}

export type Deck = ReturnType<typeof useDeck>;

"use client";

import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";

import { askLinkApi } from "@/features/tasks/api/askLinkApi";
import { taskKeys } from "@/features/tasks/api/queryKeys";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import { cardsOf, type Throw } from "@/features/tasks/model/deckModel";
import { toTask } from "@/features/tasks/model/toTask";

/** How often a card GAIA is writing again is looked at, and for how long. */
const REWRITE_LOOK_MS = 3_000;
const REWRITE_GIVE_UP_MS = 90_000;

/** An answer that can still be taken back. */
export interface Undoable {
  taskId: string;
  message: string;
  /** Settles once the server has the answer, true when it took it. */
  taken: Promise<boolean>;
}

/** The mail GAIA was asked to write again, and how it read before. */
interface Rewrite {
  taskId: string;
  before?: string;
}

/** What waits for the user as a stack of cards, and every answer to the one in front. */
export function useDeck(token: string) {
  const [gone, setGone] = useState<string[]>([]);
  const [undoable, setUndoable] = useState<Undoable>();
  const [rewrite, setRewrite] = useState<Rewrite>();
  const loaded = useQuery({
    queryKey: taskKeys.askLink(token),
    queryFn: () => askLinkApi.list(token),
    retry: false,
    refetchOnWindowFocus: false,
    refetchInterval: rewrite ? REWRITE_LOOK_MS : false,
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

  const rewritten = cards.find(({ id }) => id === rewrite?.taskId)?.ask.draft;
  const isRewritten = Boolean(rewrite && rewritten?.body !== rewrite.before);
  if (isRewritten) setRewrite(undefined);
  useEffect(() => {
    if (!rewrite) return;
    const givingUp = setTimeout(
      () => setRewrite(undefined),
      REWRITE_GIVE_UP_MS,
    );
    return () => clearTimeout(givingUp);
  }, [rewrite]);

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
    isRewriting: (task: AskingTask) => rewrite?.taskId === task.id,

    /** Puts a card aside and tells GAIA what that means. */
    answer: (task: AskingTask, { body, undoable: message }: Throw) => {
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

    /** Words for GAIA: a draft stays while it is written again, anything else is answered with them. */
    say: async (task: AskingTask, words: string, ticked: string[]) => {
      const { draft } = task.ask;
      if (!draft) setGone((ids) => [...ids, task.id]);
      const wasTaken = await tell(task.id, {
        answer: "say",
        words,
        approval_ids: ticked,
      });
      if (draft && wasTaken)
        setRewrite({ taskId: task.id, before: draft.body });
    },
  };
}

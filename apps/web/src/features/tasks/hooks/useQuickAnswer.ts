"use client";

import { tasksApi } from "@/features/tasks/api/tasksApi";
import { ON_IT } from "@/features/tasks/constants";
import { useGiveAnswer } from "@/features/tasks/hooks/useGiveAnswer";
import { useKeptEdits } from "@/features/tasks/hooks/useKeptEdits";
import {
  during,
  keyOf,
  ownWordsOf,
  ticksOf,
} from "@/features/tasks/model/askEdits";
import { QUICK_REPLIES_ID } from "@/features/tasks/model/askModel";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import type { LaterTime } from "@/features/tasks/model/askWays.types";
import { toast } from "@/lib/toast";

/** The short replies read and sent together; one left out waits on a line of its own. */
export function useQuickAnswer(replies: AskingTask[], onAnswered?: () => void) {
  const { isBusy, give, refresh, offerUndo } = useGiveAnswer(onAnswered);
  const ids = replies.map((reply) => reply.id);
  const kept = useKeptEdits(QUICK_REPLIES_ID);
  const ticks = ticksOf(ids, kept);
  const own = ownWordsOf(kept);
  /** By the answer it changes: the next one to the same person starts as GAIA wrote it. */
  const wordsFor = (task: AskingTask) => ({
    words: own.of(keyOf(task)),
    onWords: (words?: string) => own.set(keyOf(task), words),
  });

  /** Answers every ticked one and returns those the server took; a refused one stays, with its reason. */
  const each = async (answer: (id: string) => Promise<unknown>) => {
    const answers = await Promise.allSettled(ticks.ticked.map(answer));
    await refresh();
    return ticks.ticked.filter((_, at) => answers[at].status === "fulfilled");
  };

  const takeBack = (answered: string[]) =>
    Promise.all(
      answered.map((id) => tasksApi.answerAsk(id, { answer: "undo" })),
    );

  return {
    isBusy,
    /** GAIA is changing one of them, so they don't go out yet. */
    isChanging: kept.edits.underWay > 0,
    ticks,
    wordsFor,
    rewrite: async (task: AskingTask, now: string, change: string) => {
      const to = task.ask.draft?.to_name ?? null;
      const { text } = await during(
        kept,
        tasksApi.rewrite(task.id, { text: now, change, to, approval_ids: [] }),
      );
      if (text === null) {
        toast.success(ON_IT);
        await refresh();
      }
      return text;
    },
    send: () =>
      give(async () => {
        const words = new Map(
          replies.map((task) => [task.id, wordsFor(task).words]),
        );
        const sent = await each((id) =>
          tasksApi.answerAsk(id, { answer: "yes", words: words.get(id) }),
        );
        if (sent.length > 0)
          offerUndo(`Sending ${sent.length} replies`, () => takeBack(sent));
      }),
    later: ({ at, said }: LaterTime) =>
      give(async () => {
        const left = await each((id) =>
          tasksApi.answerAsk(id, { answer: "later", at }),
        );
        if (left.length > 0) offerUndo(said, () => takeBack(left));
      }),
  };
}

export type QuickAnswer = ReturnType<typeof useQuickAnswer>;

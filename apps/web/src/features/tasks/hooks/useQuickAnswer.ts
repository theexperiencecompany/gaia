"use client";

import { tasksApi } from "@/features/tasks/api/tasksApi";
import { useGiveAnswer } from "@/features/tasks/hooks/useGiveAnswer";
import { useTicks } from "@/features/tasks/hooks/useTicks";
import type { AskingTask } from "@/features/tasks/model/askModel.types";

/** The short replies read and sent together; one left out waits on a line of its own. */
export function useQuickAnswer(replies: AskingTask[], onAnswered?: () => void) {
  const { isBusy, give, refresh, offerUndo } = useGiveAnswer(onAnswered);
  const ticks = useTicks(replies.map((reply) => reply.id));

  /** Answers every ticked one and returns those the server took; a refused one stays, with its reason. */
  const each = async (answer: (id: string) => Promise<unknown>) => {
    const answers = await Promise.allSettled(ticks.ticked.map(answer));
    await refresh();
    return ticks.ticked.filter((_, at) => answers[at].status === "fulfilled");
  };

  return {
    isBusy,
    ...ticks,
    send: () =>
      give(async () => {
        const sent = await each((id) => tasksApi.sendDraft(id));
        if (sent.length > 0)
          offerUndo(`Sending ${sent.length} replies`, () =>
            Promise.all(sent.map(tasksApi.takeBack)),
          );
      }),
    tomorrow: () => give(() => each(tasksApi.askTomorrow)),
  };
}

export type QuickAnswer = ReturnType<typeof useQuickAnswer>;

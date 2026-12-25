"use client";

import { useState } from "react";

import { tasksApi } from "@/features/tasks/api/tasksApi";
import { useGiveAnswer } from "@/features/tasks/hooks/useGiveAnswer";
import type { AskingTask } from "@/features/tasks/model/askModel.types";

/** The short replies read and sent together; one left out waits on a line of its own. */
export function useQuickAnswer(replies: AskingTask[], onAnswered?: () => void) {
  const { isBusy, give, refresh, offerUndo } = useGiveAnswer(onAnswered);
  const [leftOut, setLeftOut] = useState<ReadonlySet<string>>(new Set());
  const ticked = replies.filter((reply) => !leftOut.has(reply.id));

  /** Answers every ticked one and returns those the server took; a refused one stays, with its reason. */
  const each = async (answer: (id: string) => Promise<unknown>) => {
    const answers = await Promise.allSettled(
      ticked.map((reply) => answer(reply.id)),
    );
    await refresh();
    return ticked
      .filter((_, at) => answers[at].status === "fulfilled")
      .map((reply) => reply.id);
  };

  return {
    isBusy,
    ticked,
    isTicked: (id: string) => !leftOut.has(id),
    toggle: (id: string) => {
      const next = new Set(leftOut);
      if (!next.delete(id)) next.add(id);
      setLeftOut(next);
    },
    send: () =>
      give(async () => {
        const sent = await each((id) => tasksApi.sendDraft(id));
        if (sent.length > 0) offerUndo(`Sending ${sent.length} replies`, sent);
      }),
    tomorrow: () => give(() => each(tasksApi.askTomorrow)),
  };
}

export type QuickAnswer = ReturnType<typeof useQuickAnswer>;

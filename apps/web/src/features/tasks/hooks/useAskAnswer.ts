"use client";

import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { tasksApi } from "@/features/tasks/api/tasksApi";
import { useGiveAnswer } from "@/features/tasks/hooks/useGiveAnswer";
import { useTicks } from "@/features/tasks/hooks/useTicks";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import { toast } from "@/lib/toast";

/** The server takes this many decisions at a time. */
const DECIDED_AT_ONCE = 25;

/** Every answer an ask can take. onAnswered runs once the server has it, so the next one can be shown. */
export function useAskAnswer(task: AskingTask, onAnswered?: () => void) {
  const { isBusy, give, keep, refresh, offerUndo } = useGiveAnswer(onAnswered);
  const { connectIntegration } = useIntegrations();
  const ticks = useTicks(task.ask.actions.map((action) => action.id));

  const decideMany = async (ids: string[], decision: "approve" | "deny") => {
    let missed = 0;
    for (let at = 0; at < ids.length; at += DECIDED_AT_ONCE) {
      const { outcomes } = await tasksApi.decideMany(
        ids.slice(at, at + DECIDED_AT_ONCE),
        decision,
      );
      missed += outcomes.filter((outcome) => !outcome.resolved).length;
    }
    if (missed > 0) toast.error(`${missed} of ${ids.length} didn't go through`);
  };

  return {
    isBusy,
    ticks,
    send: (words?: string) =>
      give(async () => {
        keep(await tasksApi.sendDraft(task.id, words));
        offerUndo(`Sending to ${task.ask.draft?.call_name ?? "them"}`, [
          task.id,
        ]);
      }),
    reply: (text: string) =>
      give(async () => keep(await tasksApi.answer(task.id, text))),
    decide: (decision: "approve" | "deny") =>
      give(async () => {
        const [id, ...more] = ticks.ticked;
        if (more.length > 0) await decideMany(ticks.ticked, decision);
        else if (id) await tasksApi.decide(id, decision);
        await refresh();
      }),
    markRead: () => give(async () => keep(await tasksApi.markRead(task.id))),
    tomorrow: () => give(async () => keep(await tasksApi.askTomorrow(task.id))),
    signIn: () => {
      if (task.ask.connects) void connectIntegration(task.ask.connects);
    },
  };
}

export type AskAnswer = ReturnType<typeof useAskAnswer>;

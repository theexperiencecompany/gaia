"use client";

import type { TaskDecideRequest } from "@shared/api/generated";

import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { tasksApi } from "@/features/tasks/api/tasksApi";
import { useGiveAnswer } from "@/features/tasks/hooks/useGiveAnswer";
import { useTicks } from "@/features/tasks/hooks/useTicks";
import type { AskingTask } from "@/features/tasks/model/askModel.types";

/** Every answer an ask can take. onAnswered runs once the server has it, so the next one can be shown. */
export function useAskAnswer(task: AskingTask, onAnswered?: () => void) {
  const { isBusy, give, keep, offerUndo } = useGiveAnswer(onAnswered);
  const { connectIntegration } = useIntegrations();
  const ticks = useTicks(task.ask.actions.map((action) => action.id));

  return {
    isBusy,
    ticks,
    send: (words?: string) =>
      give(async () => {
        keep(await tasksApi.sendDraft(task.id, words));
        offerUndo(
          `Sending to ${task.ask.draft?.call_name ?? "them"}`,
          async () => [await tasksApi.takeBack(task.id)],
        );
      }),
    reply: (text: string) =>
      give(async () => keep(await tasksApi.answer(task.id, text))),
    decide: (decision: TaskDecideRequest["decision"], words?: string) =>
      give(async () => {
        keep(
          await tasksApi.decide(task.id, {
            approval_ids: ticks.ticked,
            decision,
            words,
          }),
        );
        offerUndo(
          decision === "approve" ? "Going ahead" : "Left undone",
          async () => [await tasksApi.takeBackDecision(task.id)],
        );
      }),
    markRead: () => give(async () => keep(await tasksApi.markRead(task.id))),
    tomorrow: () => give(async () => keep(await tasksApi.askTomorrow(task.id))),
    signIn: () => {
      if (task.ask.connects) void connectIntegration(task.ask.connects);
    },
  };
}

export type AskAnswer = ReturnType<typeof useAskAnswer>;

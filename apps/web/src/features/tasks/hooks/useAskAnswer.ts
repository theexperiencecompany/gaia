"use client";

import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { tasksApi } from "@/features/tasks/api/tasksApi";
import { useGiveAnswer } from "@/features/tasks/hooks/useGiveAnswer";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import { missingApps } from "@/features/tasks/model/taskModel";

/** Every answer an ask can take. onAnswered runs once the server has it, so the next one can be shown. */
export function useAskAnswer(task: AskingTask, onAnswered?: () => void) {
  const { isBusy, give, keep, refresh, offerUndo } = useGiveAnswer(onAnswered);
  const { connectIntegration } = useIntegrations();

  return {
    isBusy,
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
        await tasksApi.decide(task.ask.id, decision);
        await refresh();
      }),
    tomorrow: () => give(async () => keep(await tasksApi.askTomorrow(task.id))),
    signIn: () => {
      const [app] = missingApps(task);
      if (app) void connectIntegration(app.id);
    },
  };
}

export type AskAnswer = ReturnType<typeof useAskAnswer>;

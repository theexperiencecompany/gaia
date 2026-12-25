"use client";

import { useState } from "react";

import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { tasksApi } from "@/features/tasks/api/tasksApi";
import { useKeepTask, useTaskActions } from "@/features/tasks/hooks/useTasks";
import type { AskingTask } from "@/features/tasks/model/askModel";
import { missingApps } from "@/features/tasks/model/taskModel";
import { toast } from "@/lib/toast";

/** A mail you said yes to is held this long, as the server holds it, so you can take it back. */
const HOLD_MS = 8_000;

/** Every answer an ask can take. onAnswered runs once the server has it, so the next one can be shown. */
export function useAskAnswer(task: AskingTask, onAnswered?: () => void) {
  const keep = useKeepTask();
  const { refresh } = useTaskActions();
  const { connectIntegration } = useIntegrations();
  const [isBusy, setIsBusy] = useState(false);

  /** One answer at a time; the API client says why one is refused, and the ask shows what is true. */
  const give = async (answer: () => Promise<unknown>) => {
    if (isBusy) return;
    setIsBusy(true);
    try {
      await answer();
      onAnswered?.();
    } catch {
      await refresh();
    } finally {
      setIsBusy(false);
    }
  };

  const undo = async () => {
    try {
      keep(await tasksApi.takeBack(task.id));
    } catch {
      await refresh();
    }
  };

  return {
    isBusy,
    send: (words?: string) =>
      give(async () => {
        keep(await tasksApi.sendDraft(task.id, words));
        toast.success(`Sending to ${task.ask.draft?.call_name ?? "them"}`, {
          duration: HOLD_MS,
          isExpanded: true,
          dismissible: false,
          action: { label: "Undo", onClick: () => void undo() },
        });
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

"use client";

import type { TaskDecideRequest } from "@shared/api/generated";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { tasksApi } from "@/features/tasks/api/tasksApi";
import { ON_IT } from "@/features/tasks/constants";
import { useGiveAnswer } from "@/features/tasks/hooks/useGiveAnswer";
import { useGivenAnswer } from "@/features/tasks/hooks/useGivenAnswer";
import type { Kept } from "@/features/tasks/hooks/useKeptEdits";
import { useTaskChat } from "@/features/tasks/hooks/useTaskChat";
import { ticksOf } from "@/features/tasks/model/askEdits";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import {
  answeredStep,
  putOffStep,
  saidStep,
} from "@/features/tasks/model/chatAskSteps";
import { toast } from "@/lib/toast";

/** Every answer an ask can take. onAnswered runs once the server has it, so the next one can be shown. */
export function useAskAnswer(
  task: AskingTask,
  kept: Kept,
  onAnswered?: () => void,
) {
  const { isBusy, give, keep, refresh, offerUndo } = useGiveAnswer(onAnswered);
  const { connectIntegration } = useIntegrations();
  const openChat = useTaskChat();
  const { remember, orForget } = useGivenAnswer(task);
  const ticks = ticksOf(
    task.ask.actions.map((action) => action.id),
    kept,
  );

  return {
    isBusy,
    ticks,
    send: (words?: string) =>
      give(async () => {
        keep(await tasksApi.sendDraft(task.id, words));
        remember(saidStep("yes", 1, 1));
        offerUndo(
          `Sending to ${task.ask.draft?.call_name ?? "them"}`,
          orForget(() => tasksApi.takeBack(task.id)),
        );
      }),
    reply: (text: string) =>
      give(async () => {
        keep(await tasksApi.answer(task.id, text));
        remember(answeredStep(text));
        offerUndo(
          ON_IT,
          orForget(() => tasksApi.takeBackAnswer(task.id)),
        );
      }),
    rewrite: async (now: string, change: string, to?: string) => {
      const { text } = await tasksApi.rewrite(task.id, {
        text: now,
        change,
        to: to ?? null,
      });
      return text;
    },
    decide: (
      decision: TaskDecideRequest["decision"],
      /** What you changed, by the approval it is for. */
      own: Readonly<Record<string, string>> = {},
    ) =>
      give(async () => {
        const { ticked } = ticks;
        const changed = ticked.flatMap((id) =>
          decision === "approve" && own[id] !== undefined
            ? [[id, own[id]] as const]
            : [],
        );
        keep(
          await tasksApi.decide(task.id, {
            approval_ids: ticked,
            decision,
            // The server reads a lone approval's words from here, and words_for only for several.
            ...(ticked.length === 1
              ? { words: changed[0]?.[1] }
              : { words_for: Object.fromEntries(changed) }),
          }),
        );
        remember(
          saidStep(
            decision === "approve" ? "yes" : "no",
            ticked.length,
            task.ask.actions.length,
          ),
        );
        offerUndo(
          decision === "approve" ? "Going ahead" : "Left undone",
          orForget(() => tasksApi.takeBackDecision(task.id)),
        );
      }),
    /** Yes to one action, but with a change; the others still wait. */
    allowWithChange: (id: string, change: string) =>
      give(
        async () => {
          await tasksApi.allowWithChange(id, change);
          toast.success("GAIA is making the change");
          await refresh();
        },
        { isAll: task.ask.actions.length === 1 },
      ),
    /** Says it in the chat about it, and opens that. */
    talk: async (text: string): Promise<boolean> => {
      try {
        await openChat(task, text);
        return true;
      } catch {
        // The API client has said why; the words stay where they were typed.
        return false;
      }
    },
    markRead: () => give(async () => keep(await tasksApi.markRead(task.id))),
    tomorrow: () =>
      give(async () => {
        keep(await tasksApi.askTomorrow(task.id));
        remember(putOffStep());
      }),
    /** It goes no further, and asks for nothing until you resume it. */
    stop: () =>
      give(async () => {
        keep(await tasksApi.update(task.id, { is_paused: true }));
        offerUndo("Stopped", async () => [
          await tasksApi.update(task.id, { is_paused: false }),
        ]);
      }),
    signIn: () => {
      if (task.ask.connects) void connectIntegration(task.ask.connects);
    },
  };
}

export type AskAnswer = ReturnType<typeof useAskAnswer>;

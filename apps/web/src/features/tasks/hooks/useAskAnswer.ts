"use client";

import type { AskButton, LinkAnswerRequest } from "@shared/api/generated";

import { tasksApi } from "@/features/tasks/api/tasksApi";
import { ON_IT } from "@/features/tasks/constants";
import { useGiveAnswer } from "@/features/tasks/hooks/useGiveAnswer";
import { useGivenAnswer } from "@/features/tasks/hooks/useGivenAnswer";
import { setsToWork } from "@/features/tasks/model/askEnding";
import type {
  AskingTask,
  Rewrite,
} from "@/features/tasks/model/askModel.types";
import { stepOf } from "@/features/tasks/model/chatAskSteps";
import { toast } from "@/lib/toast";

/** Gives an ask its answer. onAnswered runs once the server has it, so the next one can be shown. */
export function useAskAnswer(task: AskingTask, onAnswered?: () => void) {
  const { isBusy, give, keep, refresh, offerUndo } = useGiveAnswer(onAnswered);
  const { remember, orForget } = useGivenAnswer(task);

  /** What you wrote was no change to a text: GAIA does that now, and those stop waiting for you. */
  const wentElsewhere = async (count: number) => {
    toast.success(ON_IT);
    await refresh();
    if (count === task.ask.actions.length) onAnswered?.();
  };

  return {
    isBusy,
    answer: (
      request: LinkAnswerRequest,
      { said, is_undoable }: Pick<AskButton, "said" | "is_undoable">,
    ) =>
      give(async () => {
        const told = await tasksApi.answerAsk(task.id, request);
        keep(told);
        // What you asked is answered on the card, so the card stays.
        const isAnswered = (told.ask?.talk.length ?? 0) > task.ask.talk.length;
        if (told.ask?.asked_back || isAnswered) return false;
        // Words are for one thing at a time; what else it asks still waits.
        const isOver = request.answer !== "say" || !told.ask;
        const step = isOver ? stepOf(task, request) : undefined;
        if (step) remember(step);
        // What GAIA does about it shows right here, so the page stays.
        if (request.answer === "say" && setsToWork(task.ask.kind)) return false;
        if (said && is_undoable)
          offerUndo(
            said,
            orForget(() => tasksApi.answerAsk(task.id, { answer: "undo" })),
          );
        else if (said) toast.success(said);
        return isOver;
      }),
    rewrite: (async (now, change, about) => {
      const approvalIds = about?.approvalIds ?? [];
      const { text, is_answered } = await tasksApi.rewrite(task.id, {
        text: now,
        change,
        to: about?.to ?? null,
        approval_ids: approvalIds,
      });
      if (is_answered) await refresh();
      else if (text === null) await wentElsewhere(approvalIds.length);
      return text;
    }) satisfies Rewrite,
  };
}

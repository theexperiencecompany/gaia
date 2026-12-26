"use client";

import type { AskStep, TaskDetailResponse } from "@shared/api/generated";

import type { AskingTask } from "@/features/tasks/model/askModel.types";
import { useGivenAnswersStore } from "@/features/tasks/stores/givenAnswersStore";

/** Remembers what you answered an ask, so its chat can show it at once. */
export function useGivenAnswer({ id, ask }: AskingTask) {
  const give = useGivenAnswersStore((state) => state.give);
  const forget = useGivenAnswersStore((state) => state.forget);
  return {
    remember: (step: AskStep) =>
      give(id, {
        askId: ask.id,
        asked: ask.prompt,
        step: { ...step, at: new Date().toISOString() },
      }),
    /** An undo that also forgets it. */
    orForget: (takeBack: () => Promise<TaskDetailResponse>) => async () => {
      const task = await takeBack();
      forget(id);
      return [task];
    },
  };
}

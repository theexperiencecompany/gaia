import { create } from "zustand";
import { createJSONStorage, devtools, persist } from "zustand/middleware";

import type { GivenAnswer } from "@/features/tasks/model/chatAsks.types";

interface GivenAnswersState {
  byTask: Readonly<Record<string, GivenAnswer>>;
  give: (taskId: string, answer: GivenAnswer) => void;
  /** It was taken back. */
  forget: (taskId: string) => void;
}

/** The last answer you gave each task: its chat can say so before the server's log does, a reload included. */
export const useGivenAnswersStore = create<GivenAnswersState>()(
  devtools(
    persist(
      (set) => ({
        byTask: {},
        give: (taskId, answer) =>
          set(
            ({ byTask }) => ({ byTask: { ...byTask, [taskId]: answer } }),
            false,
            "givenAnswers/give",
          ),
        forget: (taskId) =>
          set(
            ({ byTask: { [taskId]: _taken, ...byTask } }) => ({ byTask }),
            false,
            "givenAnswers/forget",
          ),
      }),
      {
        name: "given-answers",
        // Of this tab alone, and gone with it: they are the user's own words.
        storage: createJSONStorage(() => sessionStorage),
        partialize: ({ byTask }) => ({ byTask }),
      },
    ),
    { name: "givenAnswers-store" },
  ),
);

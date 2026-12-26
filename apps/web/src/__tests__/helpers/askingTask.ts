import type { AskingTask } from "@/features/tasks/model/askModel.types";

/** A task that asks something, with only what a test is about filled in. */
export const askingTask = (ask: Partial<AskingTask["ask"]>): AskingTask =>
  ({
    id: "t1",
    when: { kind: "at" },
    ask: {
      kind: "question",
      actions: [],
      mails: [],
      choices: [],
      files: [],
      ...ask,
    },
  }) as unknown as AskingTask;

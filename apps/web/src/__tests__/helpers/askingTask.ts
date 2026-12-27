import type { AskButton, AskField } from "@shared/api/generated";

import type { AskingTask } from "@/features/tasks/model/askModel.types";

type Ask = AskingTask["ask"];

/** A task that asks something, with only what a test is about filled in. */
export const askingTask = ({
  ways,
  ...ask
}: Partial<Omit<Ask, "ways">> & { ways?: Partial<Ask["ways"]> }): AskingTask =>
  ({
    id: "t1",
    when: { kind: "at" },
    ask: {
      kind: "question",
      actions: [],
      mails: [],
      talk: [],
      choices: [],
      files: [],
      ways: { buttons: [], field: null, later: [], ...ways },
      ...ask,
    },
  }) as unknown as AskingTask;

/** A button the server sent, doing what is asked unless said otherwise. */
export const askButton = (button: Partial<AskButton>): AskButton => ({
  label: "Yes",
  short: null,
  is_main: true,
  answer: "yes",
  words: null,
  opens: null,
  needs: null,
  label_until: null,
  label_chosen: null,
  said: null,
  is_undoable: false,
  ...button,
});

export const askField = (field: Partial<AskField>): AskField => ({
  label: "Answer in your own words",
  send: "Answer",
  takes: null,
  said: null,
  is_undoable: false,
  ...field,
});

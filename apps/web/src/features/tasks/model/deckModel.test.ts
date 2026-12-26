import type { AskAction } from "@shared/api/generated";
import { describe, expect, it } from "vitest";

import { askingTask } from "@/__tests__/helpers/askingTask";
import { sayingOf, yesOf } from "@/features/tasks/model/deckModel";
import type { CardEdits } from "@/features/tasks/model/deckModel.types";

const mail = (id: string, written: string | null = `Hi ${id}`): AskAction => ({
  id,
  headline: `Email ${id}`,
  app: "gmail",
  to: `${id}@x.co`,
  about: "Seed round",
  details: [{ label: "Says", value: written ?? "2 PM", written }],
});

const edits = (ticked: string[], own: CardEdits["own"] = {}): CardEdits => ({
  ticked,
  own,
});

describe("a yes from the phone", () => {
  const three = askingTask({
    kind: "approval",
    actions: ["ana", "ben", "cleo"].map((id) => mail(id)),
  });

  it("sends the words of each one you changed, and of no unticked one", () => {
    const own = { ana: "Hello Ana", cleo: "Hello Cleo" };
    expect(yesOf(three, edits(["ana", "ben"], own))?.body).toEqual({
      answer: "yes",
      approval_ids: ["ana", "ben"],
      words_for: { ana: "Hello Ana" },
    });
  });

  it("sends the words by themselves when only one is left", () => {
    const { body } = yesOf(three, edits(["ana"], { ana: "Hello Ana" })) ?? {};
    expect(body).toEqual({
      answer: "yes",
      approval_ids: ["ana"],
      words: "Hello Ana",
    });
  });
});

describe("the line under a card", () => {
  const two = [mail("ana"), mail("ben")];

  it("changes what the ticked ones say now", () => {
    const task = askingTask({ kind: "approval", actions: two });
    expect(sayingOf(task, edits(["ana", "ben"], { ben: "Hey Ben" }))).toEqual({
      label: "Change all 2, or say what to do instead",
      texts: [
        { id: "ana", now: "Hi ana", to: "ana@x.co" },
        { id: "ben", now: "Hey Ben", to: "ben@x.co" },
      ],
    });
  });

  it("asks what to do instead where there is no text to change", () => {
    const actions = [mail("ana"), mail("dinner", null)];
    const task = askingTask({ kind: "approval", actions });
    expect(sayingOf(task, edits(["ana", "dinner"]))).toEqual({
      label: "Say what to do instead",
    });
    expect(sayingOf(task, edits([]))).toBeUndefined();
  });
});

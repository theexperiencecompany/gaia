import type { AskAction } from "@shared/api/generated";
import { describe, expect, it } from "vitest";

import { askingTask } from "@/__tests__/helpers/askingTask";
import {
  laterOf,
  neededOf,
  noOf,
  sayingOf,
  yesOf,
} from "@/features/tasks/model/deckModel";
import type { CardEdits } from "@/features/tasks/model/deckModel.types";

const mail = (id: string, written: string | null = `Hi ${id}`): AskAction => ({
  id,
  headline: `Email ${id}`,
  app: "gmail",
  name: null,
  to: `${id}@x.co`,
  about: "Seed round",
  files: [],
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

describe("a question whose time went by", () => {
  const missed = askingTask({
    kind: "question",
    choices: ["Yes", "No"],
    is_missed: true,
  });

  it("is asked again or dropped, and a pick still answers it", () => {
    expect(yesOf(missed, edits([]))?.body).toEqual({ answer: "again" });
    expect(noOf(missed, edits([]))?.body).toEqual({ answer: "drop" });
    expect(yesOf(missed, { ...edits([]), picked: "Yes" })?.body).toEqual({
      answer: "say",
      words: "Yes",
    });
    expect(laterOf(missed)).toEqual({ label: "Later" });
  });
});

describe("a question you asked something back on", () => {
  it("takes no answer until GAIA replied", () => {
    const task = askingTask({
      kind: "question",
      choices: ["Yes", "No"],
      asked_back: "Why?",
    });
    expect(yesOf(task, edits([]))).toBeUndefined();
    expect(noOf(task, edits([]))).toBeUndefined();
    expect(neededOf(task, edits([]))).toBeUndefined();
    expect(sayingOf(task, edits([]))).toBeUndefined();
  });
});

describe("a watch that lost its page", () => {
  const lost = askingTask({ kind: "blind" });

  it("takes the place GAIA found, or one you name", () => {
    const elsewhere = {
      site: "LinkedIn",
      url: "https://linkedin.example",
      reads: "3 there now",
    };
    const found = askingTask({ kind: "blind", elsewhere });
    expect(yesOf(found, edits([]))).toEqual({
      label: "Watch LinkedIn",
      body: { answer: "yes" },
    });
    expect(yesOf(lost, edits([]))).toBeUndefined();
    expect(sayingOf(lost, edits([]))).toEqual({
      label: "Paste a link or name a site",
    });
    expect(noOf(lost, edits([]))?.body).toEqual({ answer: "drop" });
  });
});

describe("mails that reached nobody, on the phone", () => {
  const lost = (id: string, name: string | null, again_id: string | null) => ({
    id,
    name,
    to: `${id}@x.co`,
    sent_at: null,
    trouble: `${id}@x.co doesn't exist`,
    fate: "refused" as const,
    again_id,
  });

  it("sends one again to the address GAIA found, or leaves that person out", () => {
    const task = askingTask({
      kind: "approval",
      actions: [mail("jonas")],
      mails: [lost("old", "Jonas", "jonas")],
    });
    expect(yesOf(task, edits(["jonas"]))).toMatchObject({
      label: "Send again",
      body: { answer: "yes", approval_ids: ["jonas"] },
    });
    expect(noOf(task, edits(["jonas"]))).toMatchObject({
      label: "Leave Jonas out",
      body: { answer: "no", approval_ids: ["jonas"] },
    });
  });

  it("takes an address in words, and offers to send again only where that helps", () => {
    const wrong = askingTask({
      kind: "undelivered",
      mails: [lost("old", null, null)],
    });
    expect(yesOf(wrong, edits([]))).toBeUndefined();
    expect(sayingOf(wrong, edits([]))?.texts).toBeUndefined();
    expect(noOf(wrong, edits([]))).toEqual({
      label: "Leave it out",
      body: { answer: "no" },
    });
    const full = askingTask({
      kind: "undelivered",
      choices: ["Send again"],
      mails: [lost("a", "Ana", null), lost("b", "Ben", null)],
    });
    expect(yesOf(full, edits([]))?.body).toEqual({
      answer: "say",
      words: "Send again",
    });
    expect(noOf(full, edits([]))?.label).toBe("Leave them out");
  });
});

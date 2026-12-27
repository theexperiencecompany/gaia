import type { AskAction } from "@shared/api/generated";
import { describe, expect, it } from "vitest";

import {
  askButton,
  askField,
  askingTask,
} from "@/__tests__/helpers/askingTask";
import type { AskEdits } from "@/features/tasks/model/askWays.types";
import {
  laterAt,
  laterOf,
  sayingOf,
  throwsOf,
} from "@/features/tasks/model/deckModel";

const mail = (id: string, written: string | null = `Hi ${id}`): AskAction => ({
  id,
  headline: `Email ${id}`,
  app: "gmail",
  name: null,
  to: `${id}@x.co`,
  about: "Seed round",
  files: [],
  cost: null,
  details: [{ label: "Says", value: written ?? "2 PM", written }],
});

const edits = (ticked: string[], more: Partial<AskEdits> = {}): AskEdits => ({
  ticked,
  own: {},
  ...more,
});

const SEND = askButton({
  label: "Send all 3",
  label_chosen: "Send {chosen}",
  label_until: "Tick what to send",
  needs: "ticks",
  said: "Going ahead",
  is_undoable: true,
});
const DONT = askButton({
  label: "Don't send",
  label_chosen: "Don't send {chosen}",
  needs: "ticks",
  is_main: false,
  answer: "no",
});

describe("a yes to several", () => {
  const three = askingTask({
    kind: "approval",
    actions: ["ana", "ben", "cleo"].map((id) => mail(id)),
    ways: { buttons: [SEND, DONT] },
  });

  it("sends the words of each one you changed, and of no unticked one", () => {
    const own = { ana: "Hello Ana", cleo: "Hello Cleo" };
    const { yes, no } = throwsOf(three, edits(["ana", "ben"], { own }));
    expect(yes).toMatchObject({
      label: "Send 2",
      isReady: true,
      undoable: "Going ahead",
      request: {
        answer: "yes",
        approval_ids: ["ana", "ben"],
        words_for: { ana: "Hello Ana" },
      },
    });
    expect(no).toMatchObject({
      label: "Don't send 2",
      request: { answer: "no", approval_ids: ["ana", "ben"] },
    });
    expect(no?.request).not.toHaveProperty("words_for");
  });

  it("sends the words by themselves when only one is left", () => {
    const own = { ana: "Hello Ana" };
    expect(throwsOf(three, edits(["ana"], { own })).yes?.request).toEqual({
      answer: "yes",
      approval_ids: ["ana"],
      words: "Hello Ana",
    });
  });

  it("says what is missing while none is ticked, and offers no no", () => {
    const { yes, no } = throwsOf(three, edits([]));
    expect(yes).toMatchObject({ label: "Tick what to send", isReady: false });
    expect(no).toBeUndefined();
  });

  it("waits while GAIA changes a text", () => {
    const all = edits(["ana", "ben", "cleo"], { isChanging: true });
    expect(throwsOf(three, all).yes).toMatchObject({
      label: "Send all 3",
      isReady: false,
    });
  });
});

describe("the line under a card", () => {
  const INSTEAD = askField({ label: "Say what to do instead" });

  it("changes what the ticked ones say now", () => {
    const task = askingTask({
      kind: "approval",
      actions: [mail("ana"), mail("ben")],
      ways: { field: INSTEAD },
    });
    const own = { ben: "Hey Ben" };
    expect(sayingOf(task, edits(["ana", "ben"], { own }))).toEqual({
      label: "Change all 2, or say what to do instead",
      texts: [
        { id: "ana", now: "Hi ana", to: "ana@x.co" },
        { id: "ben", now: "Hey Ben", to: "ben@x.co" },
      ],
    });
  });

  it("asks what the server says where there is no text to change", () => {
    const actions = [mail("ana"), mail("dinner", null)];
    const task = askingTask({
      kind: "approval",
      actions,
      ways: { field: INSTEAD },
    });
    expect(sayingOf(task, edits(["ana", "dinner"]))?.label).toBe(INSTEAD.label);
    expect(sayingOf(task, edits([]))).toBeUndefined();
    expect(sayingOf(askingTask({}), edits([]))).toBeUndefined();
  });
});

describe("something to pick", () => {
  const PICK = askButton({
    label: "Choose one",
    label_until: "Choose one",
    label_chosen: "Answer: {chosen}",
    answer: "say",
    needs: "pick",
  });
  const AGAIN = askButton({ label: "Ask me again", answer: "again" });

  it("is answered with what you picked, once you did", () => {
    const task = askingTask({ ways: { buttons: [PICK] } });
    expect(throwsOf(task, edits([])).yes).toMatchObject({
      label: "Choose one",
      isReady: false,
    });
    const picked = throwsOf(task, edits([], { picked: "Costs $& more" }));
    expect(picked.yes).toMatchObject({
      label: "Answer: Costs $& more",
      isReady: true,
      request: { answer: "say", words: "Costs $& more" },
    });
  });

  it("shows the first button that can be pressed", () => {
    const missed = askingTask({ ways: { buttons: [PICK, AGAIN] } });
    expect(throwsOf(missed, edits([])).yes?.request).toEqual({
      answer: "again",
    });
    expect(throwsOf(missed, edits([], { picked: "Yes" })).yes?.request).toEqual(
      { answer: "say", words: "Yes" },
    );
  });
});

describe("what a card cannot do itself", () => {
  it("opens the page of GAIA that can", () => {
    const signIn = askButton({ opens: "sign_in", answer: null });
    const settings = askButton({ opens: "settings", answer: null });
    const connect = askingTask({
      connects: "google drive",
      ways: { buttons: [signIn] },
    });
    expect(throwsOf(connect, edits([])).yes).toMatchObject({
      opens: "/integrations?connect=google%20drive",
      request: undefined,
    });
    const fix = askingTask({ ways: { buttons: [settings] } });
    expect(throwsOf(fix, edits([])).yes?.opens).toBe("/tasks/t1");
  });

  it("is only put aside when it cannot wait, else once you said when", () => {
    expect(laterOf(askingTask({}))).toMatchObject({ asksWhen: false });
    const tonight = {
      label: "Tonight",
      at: "2027-01-06T20:00:00Z",
      when: "8 PM",
      said: "Back tonight at 8 PM",
    };
    const waits = laterOf(askingTask({ ways: { later: [tonight] } }));
    expect(waits.asksWhen).toBe(true);
    expect(waits.request).toBeUndefined();
    expect(laterAt(tonight)).toMatchObject({
      request: { answer: "later", at: tonight.at },
      undoable: "Back tonight at 8 PM",
    });
  });
});

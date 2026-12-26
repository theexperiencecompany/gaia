import type { ApprovalRequestData } from "@shared/chat";
import type { ScreenItem } from "@shared/conversation";
import {
  groupedTimeline,
  noticeItem,
  replyItem,
  userItem,
  wokeItem,
  workItem,
} from "@shared/conversation/testing";
import { describe, expect, it } from "vitest";
import { answeredStep } from "@/features/tasks/model/chatAskSteps";
import { chatAsksOf } from "@/features/tasks/model/chatAsks";
import type { ChatAsk, ChatNow } from "@/features/tasks/model/chatAsks.types";
import { toTask } from "@/features/tasks/model/toTask";

import { STORED_TASK } from "../../../__tests__/helpers/storedTask";

const LATER = Date.parse("2026-11-12T10:05:00Z");

const asking = (ask: object) =>
  toTask({
    ...STORED_TASK,
    state: "waiting",
    ask: { kind: "question", actions: [], choices: [], ...ask } as never,
  });
const running = toTask({ ...STORED_TASK, state: "running" });

const chat = (items: ScreenItem[], now: Partial<ChatNow> = {}) =>
  chatAsksOf({ items, readAt: LATER, isWorking: false, ...now });

/** What a card that no longer waits says, a line a step. */
const linesOf = (ask?: ChatAsk) =>
  ask?.open ? "still open" : ask?.steps.map(({ by, did }) => `${by} ${did}`);

const started = wokeItem("todo:r1", 1);
const asked = noticeItem("asked:r1", 2, "Both are free.\n\nRed or blue?");

describe("a question in a task's chat", () => {
  it("is a card in place of GAIA's message while it waits", () => {
    const { byRow, last, endsOn } = chat([started, asked], {
      task: asking({}),
    });
    expect(byRow.get(asked.id)?.open).toBeDefined();
    expect(endsOn).toBe(asked.id);
    expect(last).toBeUndefined();
  });

  it("then says what was asked and answered, and the answer has no row of its own", () => {
    const answer = wokeItem("todo:r2", 3, { kind: "answer", answered: "Red" });
    const { byRow, hidden } = chat([started, asked, answer], { task: running });
    expect(linesOf(byRow.get(asked.id))).toEqual([
      "gaia asked “Red or blue?”",
      "you answered “Red”",
    ]);
    expect(byRow.get(asked.id)?.steps[0].text).toBe("Both are free.");
    expect([...hidden]).toEqual([answer.id]);
  });

  it("does not repeat an answer typed in the chat", () => {
    const typed = userItem("m1", 3, "red please");
    const woke = wokeItem("todo:r2", 4, {
      kind: "answer",
      answered: "red please",
    });
    const handed = {
      ...workItem("w2", 4, "running"),
      handoff: {
        tool_name: "tool_calls_data",
        data: { inputs: { answer_words: "red please" } },
      },
    } as unknown as ScreenItem;
    for (const next of [woke, handed]) {
      const { byRow } = chat([started, asked, typed, next], { task: running });
      expect(linesOf(byRow.get(asked.id))?.[1]).toBe("you answered");
    }
  });

  it("is over once answered somewhere else, before the chat says so", () => {
    const { byRow } = chat([started, asked], { task: running });
    expect(linesOf(byRow.get(asked.id))?.[1]).toBe("you answered");
  });

  it("claims no answer from a task read before it was asked", () => {
    const { byRow } = chat([started, asked], { task: running, readAt: 0 });
    expect(linesOf(byRow.get(asked.id))).toHaveLength(1);
  });

  it("was dropped when GAIA went on without an answer", () => {
    const { byRow, hidden } = chat([started, asked, wokeItem("todo:r2", 3)]);
    expect(linesOf(byRow.get(asked.id))?.[1]).toBe("gaia no longer needs this");
    expect(hidden.size).toBe(0);
  });

  it("does not take the answer of the question before it", () => {
    const given = {
      askId: "q0",
      asked: "Red or blue?",
      step: { ...answeredStep("Red"), at: "2026-11-12T09:00:00Z" },
    };
    const { byRow } = chat([started, asked], { given });
    expect(linesOf(byRow.get(asked.id))).toHaveLength(1);
  });
});

const approval = (id: string, status: string, to = `${id}@x.example`) =>
  ({
    tool_name: "approval_request",
    data: {
      approval_id: id,
      status,
      integration_name: "GMAIL",
      feedback: null,
      args_preview: {},
      asked_at: "2026-11-12T10:00:00Z",
      description: { headline: `Email ${id}`, to, details: [] },
    } as unknown as ApprovalRequestData,
  }) as const;

const stopped = (...approvals: ReturnType<typeof approval>[]): ScreenItem => ({
  ...workItem("w1", 2, "done"),
  timeline: groupedTimeline(approvals),
});
const report = {
  ...replyItem("rep", 4, "Two emails are drafted.", "answered"),
  narrates: ["w1"],
};
const waitsFor = (...ids: string[]) =>
  asking({ kind: "approval", actions: ids.map((id) => ({ id })) });

describe("what a run stopped at for a yes", () => {
  it("is one card, with GAIA's own report of it folded in", () => {
    const { byRow, hidden } = chat(
      [started, stopped(approval("ana", "waiting")), report],
      { task: waitsFor("ana") },
    );
    expect(byRow.get("work:w1")).toMatchObject({
      told: "Two emails are drafted.",
      steps: [],
    });
    expect(hidden.has(report.id)).toBe(true);
  });

  it("keeps GAIA's answer to a message of yours", () => {
    const { hidden } = chat(
      [
        started,
        stopped(approval("ana", "waiting")),
        userItem("m1", 3, "how far are you?"),
        report,
      ],
      { task: waitsFor("ana") },
    );
    expect(hidden.size).toBe(0);
  });

  it("stays open for the one left, and says how many you allowed", () => {
    const { byRow } = chat(
      [
        started,
        stopped(approval("ana", "approved"), approval("ben", "waiting")),
      ],
      { task: waitsFor("ben") },
    );
    const card = byRow.get("work:w1");
    expect(card?.open).toBeDefined();
    expect(card?.steps).toMatchObject([
      { did: "said yes to 1", text: "Email ana" },
    ]);
  });

  it("then says what you allowed and refused", () => {
    const { byRow } = chat(
      [
        started,
        stopped(approval("ana", "approved"), approval("ben", "denied")),
      ],
      { task: running },
    );
    expect(linesOf(byRow.get("work:w1"))).toEqual([
      "gaia asked to send 2 emails",
      "you said yes to 1",
      "you said no to 1",
    ]);
  });
});

describe("an ask no message in the chat holds", () => {
  it("stands last, but not while GAIA is still at work", () => {
    const task = asking({ kind: "draft" });
    expect(chat([], { task }).last?.open).toBeDefined();
    expect(chat([started], { task, isWorking: true }).last).toBeUndefined();
  });

  it("then shows your answer there, until the chat goes on", () => {
    const at = "2026-11-12T11:00:00Z";
    const given = {
      askId: "t1",
      asked: "Send this yes?",
      step: { ...answeredStep("Yes"), at },
    };
    expect(linesOf(chat([started], { given }).last)).toEqual([
      "gaia asked “Send this yes?”",
      "you answered “Yes”",
    ]);
    const since = { ...userItem("m1", 2), at: "2026-11-12T11:30:00Z" };
    expect(chat([started, since], { given }).last).toBeUndefined();
  });

  it("only offers the answers under a result GAIA already told", () => {
    const { byRow, last } = chat([started, workItem("w1", 2, "done"), report], {
      task: asking({ kind: "read" }),
    });
    expect(byRow.get(report.id)?.isUnderMessage).toBe(true);
    expect(last).toBeUndefined();
  });
});

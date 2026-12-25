import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../api/apiError";
import type { PushData } from "../api/generated";
import { APPROVAL_COPY } from "../chat/approvalCopy";
import type { ApprovalRequestData } from "../chat/approvals";
import {
  createPushActions,
  PUSH_ACTION,
  PUSH_COPY,
  type PushActionPorts,
} from "./pushActions";

const NOW = new Date("2027-01-04T10:00:00Z");
const push: PushData = {
  notification_id: "n1",
  user_id: "me",
  kind: "approval",
  opens: "chat",
  conversation_id: "c1",
  approval_id: "a1",
  reminder_id: "r1",
};
const waiting: ApprovalRequestData = {
  approval_id: "a1",
  tool_call_id: "t1",
  gated_tool_name: "GMAIL_SEND_EMAIL",
  integration_name: "Gmail",
  description: { action: "Send email", headline: "Send it?", details: [] },
  args_preview: {},
  status: "waiting",
  outcome: null,
  feedback: null,
  auto_reason: null,
  asked_at: "2027-01-04T09:59:00Z",
};

function setUp(overrides: Partial<PushActionPorts> = {}) {
  const ports = {
    open: vi.fn(async () => true),
    readApproval: vi.fn(async () => waiting),
    decide: vi.fn(async () => ({ success: true })),
    send: vi.fn(async () => undefined),
    keepDraft: vi.fn(),
    snooze: vi.fn(async () => ({ scheduled_at: "2027-01-04T11:00:00Z" })),
    say: vi.fn(),
    sayFailed: vi.fn(),
    onError: vi.fn(),
    ...overrides,
  };
  const act = createPushActions(ports);
  const press = (action: string, text?: string, on: PushData = push) =>
    act(on, { action, text }, "me");
  return { ports, press };
}

beforeEach(() => vi.useFakeTimers({ now: NOW }));
afterEach(() => vi.useRealTimers());

describe("a press on a notification", () => {
  it("does nothing for a person it was not sent to", async () => {
    const { ports, press } = setUp();
    for (const action of [...Object.values(PUSH_ACTION), "tap"])
      await press(action, "hi", { ...push, user_id: "someone-else" });
    expect(ports.open).not.toHaveBeenCalled();
    expect(ports.decide).not.toHaveBeenCalled();
    expect(ports.send).not.toHaveBeenCalled();
    expect(ports.snooze).not.toHaveBeenCalled();
    expect(ports.say).toHaveBeenLastCalledWith(PUSH_COPY.otherAccount);
  });

  it("only opens on a plain tap", async () => {
    const { ports, press } = setUp();
    await press("expo.modules.notifications.actions.DEFAULT");
    expect(ports.open).toHaveBeenCalledExactlyOnceWith(push);
    expect(ports.decide).not.toHaveBeenCalled();
    expect(ports.snooze).not.toHaveBeenCalled();
  });
});

describe("Approve and Deny", () => {
  it.each([
    [PUSH_ACTION.APPROVE, "approve", "You approved this"],
    [PUSH_ACTION.DENY, "deny", "You declined this"],
  ])(
    "%s decides this call once and says so",
    async (action, decision, said) => {
      const { ports, press } = setUp();
      await press(action);
      expect(ports.open).toHaveBeenCalledWith(push);
      expect(ports.readApproval).toHaveBeenCalledWith("c1", "a1");
      expect(ports.decide).toHaveBeenCalledExactlyOnceWith("a1", {
        decision,
        scope: "once",
      });
      expect(ports.say).toHaveBeenCalledExactlyOnceWith(said);
    },
  );

  it("decides once when pressed twice at once", async () => {
    const { ports, press } = setUp();
    await Promise.all([press("approve"), press("approve"), press("deny")]);
    expect(ports.decide).toHaveBeenCalledOnce();
  });

  it("can be pressed again after a failure", async () => {
    const decide = vi
      .fn<PushActionPorts["decide"]>()
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValueOnce({ success: true });
    const { ports, press } = setUp({ decide });
    await press("approve");
    expect(ports.sayFailed).toHaveBeenCalledWith(APPROVAL_COPY.submitFailed);
    expect(ports.onError).toHaveBeenCalledExactlyOnceWith(
      "an approval was not decided",
      new Error("offline"),
    );
    await press("approve");
    expect(ports.say).toHaveBeenCalledWith("You approved this");
  });

  it("decides nothing for one already settled, and says how it ended", async () => {
    const { ports, press } = setUp({
      readApproval: async () => ({ ...waiting, status: "expired" }),
    });
    await press("approve");
    expect(ports.decide).not.toHaveBeenCalled();
    expect(ports.say).toHaveBeenCalledWith("Expired without a response");
  });

  it("says how it ended when another device decided first", async () => {
    const { ports, press } = setUp({
      decide: async () => ({ success: false, outcome: "denied" }),
    });
    await press("approve");
    expect(ports.say).toHaveBeenCalledWith("You declined this");
  });

  it("leaves an approval asked a day ago to its card, but lets it be denied", async () => {
    const { ports, press } = setUp({
      readApproval: async () => ({
        ...waiting,
        asked_at: "2027-01-03T10:00:00Z",
      }),
    });
    await press("approve");
    expect(ports.decide).not.toHaveBeenCalled();
    expect(ports.say).toHaveBeenCalledWith(PUSH_COPY.askedLongAgo);
    await press("deny");
    expect(ports.decide).toHaveBeenCalledOnce();
  });

  it.each([
    ["its card is not in the chat", { readApproval: async () => null }],
    ["its chat cannot be shown", { open: async () => false }],
    [
      "the chat cannot be read",
      { readApproval: () => Promise.reject(new Error("offline")) },
    ],
  ])("decides nothing when %s", async (_why, overrides) => {
    const { ports, press } = setUp(overrides);
    await press("approve");
    expect(ports.decide).not.toHaveBeenCalled();
  });

  it("decides nothing for a push that names no approval", async () => {
    const { ports, press } = setUp();
    await press("approve", undefined, { ...push, approval_id: null });
    expect(ports.open).toHaveBeenCalledOnce();
    expect(ports.decide).not.toHaveBeenCalled();
  });
});

describe("Reply", () => {
  it("sends the words into the chat it opens", async () => {
    const { ports, press } = setUp();
    await press("reply", "  yes, Tuesday ");
    expect(ports.open).toHaveBeenCalledBefore(ports.send);
    expect(ports.send).toHaveBeenCalledExactlyOnceWith("c1", "yes, Tuesday");
    expect(ports.keepDraft).not.toHaveBeenCalled();
  });

  it("keeps the words when the chat cannot be shown", async () => {
    const { ports, press } = setUp({ open: async () => false });
    await press("reply", "yes");
    expect(ports.send).not.toHaveBeenCalled();
    expect(ports.keepDraft).toHaveBeenCalledExactlyOnceWith("yes");
  });

  it.each([
    ["the chat could not be opened", "open"],
    ["they could not be sent", "send"],
  ])("keeps the words when %s", async (_why, step) => {
    const offline = new Error("offline");
    const { ports, press } = setUp({
      [step]: () => Promise.reject(offline),
    });
    await press("reply", "yes");
    expect(ports.keepDraft).toHaveBeenCalledExactlyOnceWith("yes");
    expect(ports.onError).toHaveBeenCalledExactlyOnceWith(
      "a reply was not sent",
      offline,
    );
  });

  it("only opens the chat when nothing was typed", async () => {
    const { ports, press } = setUp();
    await press("reply", "  ");
    expect(ports.open).toHaveBeenCalledOnce();
    expect(ports.send).not.toHaveBeenCalled();
    expect(ports.keepDraft).not.toHaveBeenCalled();
  });
});

describe("Snooze", () => {
  const at = new Date("2027-01-04T11:00:00Z").toLocaleTimeString([], {
    hour: "numeric",
    minute: "2-digit",
  });

  it("puts off this firing and says when it comes back", async () => {
    const { ports, press } = setUp();
    await press("snooze");
    expect(ports.snooze).toHaveBeenCalledExactlyOnceWith("r1", "n1");
    expect(ports.say).toHaveBeenCalledWith(PUSH_COPY.snoozedUntil(at));
    expect(ports.open).not.toHaveBeenCalled();
  });

  it.each([
    [new ApiError("gone", 404), PUSH_COPY.notSnoozable],
    [new ApiError("down", 503), PUSH_COPY.snoozeFailed],
    [new Error("offline"), PUSH_COPY.snoozeFailed],
  ])("says why it could not (%s)", async (error, said) => {
    const { ports, press } = setUp({ snooze: () => Promise.reject(error) });
    await press("snooze");
    expect(ports.say).not.toHaveBeenCalled();
    expect(ports.sayFailed).toHaveBeenCalledExactlyOnceWith(said);
    expect(ports.onError).toHaveBeenCalledExactlyOnceWith(
      "a reminder was not snoozed",
      error,
    );
  });
});

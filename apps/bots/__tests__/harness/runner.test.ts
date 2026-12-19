/**
 * Unit tests for the scenario runner's turn delivery and transcript assertions,
 * against hand-recorded transcripts and a fake adapter (no API).
 */

import { describe, expect, it, vi } from "vitest";
import type { HarnessAdapter } from "../../harness/src/adapter";
import {
  deliverTurn,
  evaluateAssertion,
  linkDevUser,
  settleScenarioTurn,
} from "../../harness/src/runner";
import { TranscriptRecorder } from "../../harness/src/transcript";
import type { TranscriptEventInput } from "../../harness/src/transcript.types";

function transcript(...inputs: TranscriptEventInput[]) {
  const recorder = new TranscriptRecorder("telegram");
  for (const input of inputs) recorder.record(input);
  return recorder.getEvents();
}

const inbound = (messageId: string, text: string): TranscriptEventInput => ({
  type: "inbound",
  userId: "u",
  channelId: "u",
  messageId,
  text,
});
const send = (messageId: string, text: string): TranscriptEventInput => ({
  type: "send",
  channelId: "u",
  messageId,
  text,
  length: text.length,
});
const edit = (messageId: string, text: string): TranscriptEventInput => ({
  type: "edit",
  channelId: "u",
  messageId,
  text,
  length: text.length,
});

describe("evaluateAssertion — delivered", () => {
  const events = transcript(
    inbound("in1", "first"),
    send("m1", "Work"),
    send("m2", "Quick answer"),
    edit("m1", "Working on it"),
    { type: "outbound-delivery", destinationId: "u", text: "All done" },
  );

  it("holds for each message's final text in first-appearance order", () => {
    expect(
      evaluateAssertion(events, {
        delivered: ["Working on", "Quick", "All done"],
      }),
    ).toEqual([]);
  });

  it("fails on the same messages in another order", () => {
    expect(
      evaluateAssertion(events, {
        delivered: ["Quick", "Working on", "All done"],
      }),
    ).toHaveLength(1);
  });

  it("fails when a message is missing from the expectation", () => {
    expect(
      evaluateAssertion(events, { delivered: ["Working on", "Quick"] }),
    ).toEqual([
      'expected delivered ["Working on","Quick"], got ["Working on it","Quick answer","All done"]',
    ]);
  });

  it("bubbles leaves the proactive delivery out of the order", () => {
    expect(
      evaluateAssertion(events, { bubbles: ["Working on", "Quick"] }),
    ).toEqual([]);
    expect(
      evaluateAssertion(events, {
        bubbles: ["Working on", "Quick", "All done"],
      }),
    ).toHaveLength(1);
  });

  it("checks a bubble's last edit, not its first text", () => {
    const edited = transcript(send("m1", "Draft"), edit("m1", "Final"));
    expect(evaluateAssertion(edited, { delivered: ["Final"] })).toEqual([]);
    expect(evaluateAssertion(edited, { delivered: ["Draft"] })).toHaveLength(1);
  });
});

describe("evaluateAssertion — cards", () => {
  const events = transcript(
    inbound("in1", "add it"),
    { type: "card", title: "Add it", text: "Want me to add it?" },
    send("m1", "Done."),
  );

  it("counts a card as a bubble the user was shown, in order", () => {
    expect(
      evaluateAssertion(events, {
        bubbles: ["Want me to add it?", "Done."],
        bubbleCount: 2,
        contains: "Want me to add it?",
      }),
    ).toEqual([]);
  });

  it("counts only text replies in replyCount, whatever cards the tools posted", () => {
    expect(evaluateAssertion(events, { replyCount: 1 })).toEqual([]);
    expect(evaluateAssertion(events, { replyCount: 2 })).toEqual([
      "expected 2 text reply bubble(s), got 1",
    ]);
  });

  it("checks excluded text against a card too", () => {
    expect(
      evaluateAssertion(events, { excludes: ["Want me to"] }),
    ).toHaveLength(1);
  });
});

describe("evaluateAssertion — reactedTo", () => {
  const events = transcript(
    inbound("in1", "one"),
    inbound("in2", "two"),
    inbound("in3", "three"),
    {
      type: "reaction",
      destinationId: "u",
      targetMessageId: "in2",
      emoji: "👍",
      replaces: null,
    },
  );

  it("names the reacted message by its position in the turn", () => {
    expect(evaluateAssertion(events, { reactedTo: [2] })).toEqual([]);
  });

  it("fails when the reaction is on another message", () => {
    expect(evaluateAssertion(events, { reactedTo: [1] })).toEqual([
      "expected reactions on inbound [1], got [2]",
    ]);
  });

  it("asserts no reactions with an empty list", () => {
    expect(evaluateAssertion(events, { reactedTo: [] })).toHaveLength(1);
    expect(
      evaluateAssertion(transcript(inbound("in1", "one")), { reactedTo: [] }),
    ).toEqual([]);
  });
});

describe("deliverTurn", () => {
  function recordingAdapter() {
    const arrivals: Array<{ text: string; at: number }> = [];
    const started = Date.now();
    let releaseIdle: () => void = () => undefined;
    const idle = new Promise<void>((resolve) => {
      releaseIdle = resolve;
    });
    const adapter = {
      simulateMessage: (_user: string, text: string) => {
        arrivals.push({ text, at: Date.now() - started });
        return new Promise<void>((resolve) => setTimeout(resolve, 50));
      },
      settleTurn: () => idle,
    } as unknown as HarnessAdapter;
    return { adapter, arrivals, releaseIdle };
  }

  it("resolves only once every followed conversation is idle", async () => {
    const { adapter, releaseIdle } = recordingAdapter();
    let delivered = false;
    const turn = deliverTurn(adapter, "u", { send: "one" }).then(() => {
      delivered = true;
    });

    await new Promise((resolve) => setTimeout(resolve, 80));
    expect(delivered).toBe(false);

    releaseIdle();
    await turn;
    expect(delivered).toBe(true);
  });

  it("sends a burst at its gaps without waiting for the replies", async () => {
    vi.useFakeTimers();
    try {
      const { adapter, arrivals, releaseIdle } = recordingAdapter();
      releaseIdle();
      const turn = deliverTurn(adapter, "u", {
        burst: [
          { send: "one" },
          { send: "two", afterMs: 10 },
          { send: "three", afterMs: 10 },
        ],
      });
      await vi.runAllTimersAsync();
      await turn;
      // Each reply takes 50ms, so a send gated on the previous reply lands at 60 and 120.
      expect(arrivals).toEqual([
        { text: "one", at: 0 },
        { text: "two", at: 10 },
        { text: "three", at: 20 },
      ]);
    } finally {
      vi.useRealTimers();
    }
  });

  it("rejects a turn that sets both send and burst, or neither", async () => {
    const { adapter } = recordingAdapter();
    await expect(
      deliverTurn(adapter, "u", { send: "x", burst: [{ send: "y" }] }),
    ).rejects.toThrow("exactly one of `send` and `burst`");
    await expect(deliverTurn(adapter, "u", {})).rejects.toThrow(
      "exactly one of `send` and `burst`",
    );
    await expect(deliverTurn(adapter, "u", { burst: [] })).rejects.toThrow(
      "at least one message",
    );
  });
});

describe("linkDevUser", () => {
  // Regression (live test): scenario users were seeded free, so every reply was the paywall.
  it("seeds the scenario user with Pro, since every bot reply is paid-only", async () => {
    const bodies: Record<string, unknown> = {};
    const fetchStub = vi.fn(async (url: string, init: RequestInit) => {
      bodies[new URL(url).pathname] = JSON.parse(String(init.body));
      const reply = url.endsWith("/seed")
        ? { platform_user_ids: { telegram: "dev-telegram-u1" } }
        : { id: "u1", email: "s@gaia.local", name: "S" };
      return new Response(JSON.stringify(reply), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchStub);
    try {
      await linkDevUser("http://api.test", "s@gaia.local", "telegram");
    } finally {
      vi.unstubAllGlobals();
    }
    expect(bodies["/api/v1/dev/seed"]).toMatchObject({ pro: true });
  });
});

describe("settleScenarioTurn", () => {
  const never = new Promise<void>(() => undefined);

  async function settledAfter(
    recorder: TranscriptRecorder,
    settling: Promise<void>,
    ms: number,
  ): Promise<boolean> {
    let settled = false;
    void settling.then(() => {
      settled = true;
    });
    await vi.advanceTimersByTimeAsync(ms);
    return settled;
  }

  it("ends once the turn's expected deliveries arrived and it went quiet, not at its bound", async () => {
    vi.useFakeTimers();
    try {
      const recorder = new TranscriptRecorder("telegram");
      const settling = settleScenarioTurn(
        recorder,
        0,
        { send: "x", expect: [{ delivered: ["Done."] }], quietMs: 1_000 },
        60_000,
        never,
      );
      expect(await settledAfter(recorder, settling, 5_000)).toBe(false);
      recorder.record(send("m1", "Done."));
      expect(await settledAfter(recorder, settling, 999)).toBe(false);
      expect(await settledAfter(recorder, settling, 1)).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it("restarts the quiet window on each late event", async () => {
    vi.useFakeTimers();
    try {
      const recorder = new TranscriptRecorder("telegram");
      recorder.record(send("m1", "Done."));
      const settling = settleScenarioTurn(
        recorder,
        0,
        { send: "x", expect: [{ contains: "Done." }], quietMs: 1_000 },
        60_000,
        never,
      );
      expect(await settledAfter(recorder, settling, 900)).toBe(false);
      recorder.record(send("m2", "Also this."));
      expect(await settledAfter(recorder, settling, 999)).toBe(false);
      expect(await settledAfter(recorder, settling, 1)).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it("sees an excluded text that lands inside the quiet window", async () => {
    vi.useFakeTimers();
    try {
      const recorder = new TranscriptRecorder("telegram");
      recorder.record(send("m1", "Done."));
      const excluded = { excludes: ["Again."] };
      const settling = settleScenarioTurn(
        recorder,
        0,
        {
          send: "x",
          expect: [{ bubbles: ["Done."] }, excluded],
          quietMs: 1_000,
        },
        60_000,
        never,
      );
      await vi.advanceTimersByTimeAsync(900);
      recorder.record(send("m2", "Again."));
      await vi.advanceTimersByTimeAsync(60_000);
      await settling;
      expect(evaluateAssertion(recorder.getEvents(), excluded)).toEqual([
        'delivered text contains "Again.": "Again."',
      ]);
    } finally {
      vi.useRealTimers();
    }
  });

  it("gives up at its bound when the expectations never hold, leaving the assertions to fail", async () => {
    vi.useFakeTimers();
    try {
      const recorder = new TranscriptRecorder("telegram");
      const settling = settleScenarioTurn(
        recorder,
        0,
        { send: "x", expect: [{ delivered: ["Never."] }] },
        10_000,
        never,
      );
      expect(await settledAfter(recorder, settling, 9_999)).toBe(false);
      expect(await settledAfter(recorder, settling, 1)).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it("does not wait at all with a bound of 0", async () => {
    const recorder = new TranscriptRecorder("telegram");
    await settleScenarioTurn(recorder, 0, { send: "x" }, 0, never);
  });
});

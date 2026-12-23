/**
 * A platform send that rejects (Telegram's 400 "chat not found" for a stale chat
 * link) ends that one follow, and never escapes as an unhandled rejection that
 * kills the bot process for every other conversation.
 *
 * The followers, the follower and the delivery machine are real; the events
 * stream is scripted and the platform is a recorder whose stale chat rejects.
 */
import {
  type ConversationEventSource,
  ConversationFollowers,
  type DeliveryRecorder,
  type FollowSurface,
  neverReopened,
  REACTION_OUTCOME,
  type StreamingOptions,
} from "@gaia/shared/bots";
import { HttpError } from "grammy";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { retryTransientPlatformCall } from "../../../../../libs/shared/ts/src/bots/utils/delivery-errors";
import {
  insertFrame,
  replyDelta,
  replyItem,
  screenFrame,
  stateFrame,
  updateFrame,
  userItemWith,
} from "../../../../../libs/shared/ts/src/conversation/testing";
import type { ConversationFrame } from "../../../../../libs/shared/ts/src/conversation/types";
import { RETRY_POLICY } from "../../../../../libs/shared/ts/src/retry";

// A live preview goes out on the edit timer, after the frame that scheduled it rendered.
const EDIT_INTERVAL_MS = 5;
const TELEGRAM: StreamingOptions = {
  editIntervalMs: EDIT_INTERVAL_MS,
  streaming: true,
  platform: "telegram",
};
const NOT_KEPT: DeliveryRecorder = async () => undefined;

/** grammY's GrammyError: Telegram's status in error_code, its reason in description. */
function grammyError(status: number, description: string): Error {
  return Object.assign(
    new Error(`Call to 'sendMessage' failed! (${status}: ${description})`),
    { name: "GrammyError", error_code: status, description },
  );
}
const chatNotFound = () => grammyError(400, "Bad Request: chat not found");
const rateLimited = () =>
  Object.assign(grammyError(429, "Too Many Requests: retry after 5"), {
    parameters: { retry_after: 5 },
  });

function surface(sent: string[], refuse: (() => Error) | null): FollowSurface {
  return {
    sendNotice: async () => undefined,
    sendPhoto: async () => undefined,
    windowClosed: async () => false,
    links: {
      pricing: "https://gaia.test/pricing",
    },
    requester: {
      sendNotice: async () => undefined,
      sendPhoto: async () => undefined,
    },
    sendFile: async () => undefined,
    send: async (text) => {
      if (refuse) throw refuse();
      sent.push(text);
      return {
        id: `m${sent.length}`,
        edit: async (updated) => {
          sent.push(updated);
        },
      };
    },
    reopen: neverReopened("telegram"),
    react: async () => REACTION_OUTCOME.ATTACHED,
    startTyping: () => () => undefined,
  };
}

const pause = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/** A reply that streams, then goes quiet past the edit timer while the model thinks, then settles. */
async function* conversation(
  replyId: string,
  text: string,
): AsyncGenerator<ConversationFrame> {
  const attempt = `a-${replyId}`;
  yield screenFrame([
    userItemWith("u1", 1, { surface: "telegram", platform_message_id: "11" }),
  ]);
  yield stateFrame(1, "thinking");
  yield insertFrame(replyItem(replyId, 2, text.slice(0, 4)));
  yield replyDelta(attempt, replyId, 0, text.slice(0, 4));
  await pause(EDIT_INTERVAL_MS * 10);
  yield replyDelta(attempt, replyId, 1, text.slice(4));
  yield updateFrame(replyItem(replyId, 2, text, "answered"));
  yield stateFrame(2, "idle");
}

const flushTimers = () => pause(EDIT_INTERVAL_MS * 4);

describe("a send to a chat that no longer exists", () => {
  const unhandled: unknown[] = [];
  const onUnhandled = (reason: unknown) => unhandled.push(reason);
  beforeEach(() => {
    unhandled.length = 0;
    process.on("unhandledRejection", onUnhandled);
  });
  afterEach(() => {
    process.off("unhandledRejection", onUnhandled);
  });

  it("ends that follow without an unhandled rejection, and the other conversation still delivers", async () => {
    const source: ConversationEventSource = async function* (
      _ctx,
      conversationId,
    ) {
      yield* conversation(
        conversationId === "stale" ? "r-stale" : "r-live",
        conversationId === "stale"
          ? "Reminder: call mom."
          : "Your flight is booked.",
      );
    };
    const followers = new ConversationFollowers(source, TELEGRAM, NOT_KEPT);
    const staleSent: string[] = [];
    const liveSent: string[] = [];

    followers.follow(
      { platform: "telegram", platformUserId: "1" },
      "stale",
      1,
      { delivered_seq: 0, partial_reply: null, owed_reactions: [] },
      surface(staleSent, chatNotFound),
    );
    followers.follow(
      { platform: "telegram", platformUserId: "2" },
      "live",
      1,
      { delivered_seq: 0, partial_reply: null, owed_reactions: [] },
      surface(liveSent, null),
    );
    await followers.idle();
    await flushTimers();

    expect(unhandled).toEqual([]);
    expect(staleSent).toEqual([]);
    expect(liveSent.at(-1)).toBe("Your flight is booked.");
  });

  it("reports a permanently refused send as a lost reply", async () => {
    const reported: Array<{ kind: string; destination_id?: string }> = [];
    const source: ConversationEventSource = async function* () {
      yield* conversation("r1", "Reminder: call mom.");
    };
    const followers = new ConversationFollowers(
      source,
      TELEGRAM,
      NOT_KEPT,
      (failure) => {
        reported.push(failure);
      },
    );

    followers.follow(
      { platform: "telegram", platformUserId: "1" },
      "stale",
      1,
      { delivered_seq: 0, partial_reply: null, owed_reactions: [] },
      surface([], chatNotFound),
    );
    await followers.idle();
    await flushTimers();

    expect(unhandled).toEqual([]);
    expect(reported).toHaveLength(1);
    expect(reported[0].kind).toBe("reply_failed");
    expect(reported[0].destination_id).toBe("1");
  });

  it("ends the follow on a send the platform refuses for good, instead of reopening the stream into a closed follow", async () => {
    let opened = 0;
    const source: ConversationEventSource = async function* () {
      opened += 1;
      yield* conversation("r1", "Reminder: call mom.");
    };
    const followers = new ConversationFollowers(source, TELEGRAM, NOT_KEPT);

    followers.follow(
      { platform: "telegram", platformUserId: "1" },
      "stale",
      1,
      { delivered_seq: 0, partial_reply: null, owed_reactions: [] },
      surface([], () => grammyError(400, "Bad Request: message is too long")),
    );
    const ended = await Promise.race([
      followers.idle().then(() => true),
      pause(EDIT_INTERVAL_MS * 40).then(() => false),
    ]);
    await followers.stopAll();

    expect(unhandled).toEqual([]);
    expect(ended).toBe(true);
    expect(opened).toBe(1);
  });
});

describe("a platform outage mid-reply", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("keeps retrying through a rate limit and five bad gateways, then delivers the reply in order", async () => {
    vi.useFakeTimers();
    const outage = [
      rateLimited,
      ...Array(5).fill(() => grammyError(502, "Bad Gateway")),
    ];
    const tried: number[] = [];
    const sent: string[] = [];
    const platform = surface(sent, null);
    const send: FollowSurface["send"] = (text, replyTo) =>
      retryTransientPlatformCall(async () => {
        tried.push(Date.now());
        const failure = outage.shift();
        if (failure) throw failure();
        return platform.send(text, replyTo);
      });
    const source: ConversationEventSource = async function* () {
      yield* conversation("r1", "Your flight is booked.");
    };
    const followers = new ConversationFollowers(source, TELEGRAM, NOT_KEPT);

    followers.follow(
      { platform: "telegram", platformUserId: "1" },
      "c1",
      1,
      { delivered_seq: 0, partial_reply: null, owed_reactions: [] },
      {
        ...platform,
        send,
      },
    );
    let ended = false;
    void followers.idle().then(() => {
      ended = true;
    });
    for (let tick = 0; tick < 120 && !ended; tick += 1) {
      await vi.advanceTimersByTimeAsync(1_000);
    }

    expect(ended).toBe(true);
    expect(tried).toHaveLength(7);
    // The platform's retry_after is honoured before the first retry.
    expect(tried[1] - tried[0]).toBeGreaterThanOrEqual(5_000);
    expect(sent.at(-1)).toBe("Your flight is booked.");
    expect(sent[0]).toBe("Your");
  });
});

describe("a send whose connection to Telegram fails", () => {
  it("is tried again, since grammY words it as its own error, not the socket's", async () => {
    const send = vi
      .fn()
      .mockRejectedValueOnce(
        new HttpError(
          "Network request for 'sendMessage' failed!",
          new Error("getaddrinfo EAI_AGAIN api.telegram.org"),
        ),
      )
      .mockResolvedValue("sent");

    await expect(
      retryTransientPlatformCall(send, {
        retries: 1,
        minTimeout: 1,
        maxTimeout: 1,
      }),
    ).resolves.toBe("sent");
    expect(send).toHaveBeenCalledTimes(2);
  });
});

describe("an edit during a platform outage", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("keeps retrying the edit, so the finished text replaces the preview", async () => {
    vi.useFakeTimers();
    const outage = Array.from(
      { length: 5 },
      () => () => grammyError(502, "Bad Gateway"),
    );
    const sent: string[] = [];
    const platform = surface(sent, null);
    const send: FollowSurface["send"] = async (text, replyTo) => {
      const message = await platform.send(text, replyTo);
      return {
        ...message,
        edit: async (updated: string) => {
          const failure = outage.shift();
          if (failure) throw failure();
          await message.edit(updated);
        },
      };
    };
    const source: ConversationEventSource = async function* () {
      yield* conversation("r1", "Your flight is booked.");
    };
    const followers = new ConversationFollowers(source, TELEGRAM, NOT_KEPT);

    followers.follow(
      { platform: "telegram", platformUserId: "1" },
      "c1",
      1,
      { delivered_seq: 0, partial_reply: null, owed_reactions: [] },
      {
        ...platform,
        send,
      },
    );
    let ended = false;
    void followers.idle().then(() => {
      ended = true;
    });
    for (let tick = 0; tick < 120 && !ended; tick += 1) {
      await vi.advanceTimersByTimeAsync(1_000);
    }

    expect(ended).toBe(true);
    expect(outage).toEqual([]);
    expect(sent.at(-1)).toBe("Your flight is booked.");
  });
});

describe("an events stream the API answers with a 4xx", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  async function followThrough(status: number): Promise<{
    opened: number;
    sent: string[];
  }> {
    vi.useFakeTimers();
    let opened = 0;
    const source: ConversationEventSource = async function* () {
      opened += 1;
      if (opened === 1) {
        throw Object.assign(new Error(`stream refused (${status})`), {
          response: { status },
        });
      }
      yield* conversation("r1", "Your flight is booked.");
    };
    const sent: string[] = [];
    const followers = new ConversationFollowers(source, TELEGRAM, NOT_KEPT);
    followers.follow(
      { platform: "telegram", platformUserId: "1" },
      "c1",
      1,
      { delivered_seq: 0, partial_reply: null, owed_reactions: [] },
      surface(sent, null),
    );
    let ended = false;
    void followers.idle().then(() => {
      ended = true;
    });
    for (let tick = 0; tick < 60 && !ended; tick += 1) {
      await vi.advanceTimersByTimeAsync(1_000);
    }
    return { opened, sent };
  }

  it("reconnects after a rate limit, which can pass", async () => {
    const { opened, sent } = await followThrough(429);

    expect(opened).toBe(2);
    expect(sent.at(-1)).toBe("Your flight is booked.");
  });

  it("reconnects after the log head its screen reached, having opened on the whole screen", async () => {
    vi.useFakeTimers();
    const asked: (number | null)[] = [];
    const source: ConversationEventSource = async function* (
      _ctx,
      _conversationId,
      _signal,
      after,
    ) {
      asked.push(after);
      if (asked.length === 1) {
        yield screenFrame([
          userItemWith("u1", 1, {
            surface: "telegram",
            platform_message_id: "11",
          }),
        ]);
        yield insertFrame(replyItem("r1", 2, "Your"));
        throw Object.assign(new Error("stream dropped"), {
          response: { status: 502 },
        });
      }
      yield screenFrame([replyItem("r1", 2, "Your flight", "answered")], 3);
      yield stateFrame(3, "idle");
    };
    const sent: string[] = [];
    const followers = new ConversationFollowers(source, TELEGRAM, NOT_KEPT);
    followers.follow(
      { platform: "telegram", platformUserId: "1" },
      "c1",
      1,
      { delivered_seq: 0, partial_reply: null, owed_reactions: [] },
      surface(sent, null),
    );
    let ended = false;
    void followers.idle().then(() => {
      ended = true;
    });
    for (let tick = 0; tick < 60 && !ended; tick += 1) {
      await vi.advanceTimersByTimeAsync(1_000);
    }

    expect(asked).toEqual([null, 2]);
    expect(sent.at(-1)).toBe("Your flight");
  });

  it("ends the follow on a refusal, which fails the same way every time", async () => {
    const { opened, sent } = await followThrough(401);

    expect(opened).toBe(1);
    expect(sent).toEqual([]);
  });
});

describe("a platform outage longer than one send's retries", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("starts the follow again from its cursor until the reply lands, sent once", async () => {
    vi.useFakeTimers();
    // Three times PLATFORM_SEND's budget: every follow's send gives up at least twice.
    let outage = 3 * (RETRY_POLICY.PLATFORM_SEND.retries + 1);
    const sent: string[] = [];
    const platform = surface(sent, null);
    const send: FollowSurface["send"] = (text, replyTo) =>
      retryTransientPlatformCall(async () => {
        if (outage > 0) {
          outage -= 1;
          throw grammyError(502, "Bad Gateway");
        }
        return platform.send(text, replyTo);
      });
    const source: ConversationEventSource = async function* () {
      yield* conversation("r1", "Your flight is booked.");
    };
    const followers = new ConversationFollowers(source, TELEGRAM, NOT_KEPT);

    followers.follow(
      { platform: "telegram", platformUserId: "1" },
      "c1",
      1,
      { delivered_seq: 0, partial_reply: null, owed_reactions: [] },
      { ...platform, send },
    );
    let ended = false;
    void followers.idle().then(() => {
      ended = true;
    });
    for (let tick = 0; tick < 3_600 && !ended; tick += 1) {
      await vi.advanceTimersByTimeAsync(1_000);
    }

    expect(ended).toBe(true);
    expect(outage).toBe(0);
    expect(sent.at(-1)).toBe("Your flight is booked.");
    expect(sent.filter((text) => text.startsWith("Your"))).toHaveLength(
      sent.length,
    );
  });

  it("ends without retrying when the platform says the chat is gone", async () => {
    vi.useFakeTimers();
    let tries = 0;
    const sent: string[] = [];
    const platform = surface(sent, null);
    const send: FollowSurface["send"] = () => {
      tries += 1;
      return Promise.reject(chatNotFound());
    };
    const source: ConversationEventSource = async function* () {
      yield* conversation("r1", "Your flight is booked.");
    };
    const followers = new ConversationFollowers(source, TELEGRAM, NOT_KEPT);
    followers.follow(
      { platform: "telegram", platformUserId: "1" },
      "c1",
      1,
      { delivered_seq: 0, partial_reply: null, owed_reactions: [] },
      { ...platform, send },
    );
    let ended = false;
    void followers.idle().then(() => {
      ended = true;
    });
    for (let tick = 0; tick < 120 && !ended; tick += 1) {
      await vi.advanceTimersByTimeAsync(1_000);
    }

    expect(ended).toBe(true);
    expect(tries).toBe(1);
  });
});

describe("a platform that never comes back", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("is given up on once the PLATFORM_SEND retries are spent, instead of retried forever", async () => {
    vi.useFakeTimers();
    let tries = 0;
    const call = retryTransientPlatformCall(async () => {
      tries += 1;
      throw grammyError(502, "Bad Gateway");
    });
    const settled = call.then(
      () => "sent",
      (error: unknown) => error,
    );
    await vi.advanceTimersByTimeAsync(30 * 60_000);

    await expect(settled).resolves.toMatchObject({ error_code: 502 });
    expect(tries).toBe(RETRY_POLICY.PLATFORM_SEND.retries + 1);
  });
});

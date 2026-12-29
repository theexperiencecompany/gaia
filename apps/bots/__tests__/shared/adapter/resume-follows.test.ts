/**
 * A bot follows what the server says it owes, then each conversation the server
 * wakes: a result that lands after the restart is delivered once,
 * and a reply delivered before the restart is not sent again.
 *
 * The follower, its registry and the delivery machine are real; the GAIA
 * client is a fake log that replays entries after the requested seq the way
 * the events route does, and the platform is a recorder.
 */
import {
  type ActiveBotConversation,
  BaseBotAdapter,
  type ConversationSurface,
  GaiaApiError,
  neverReopened,
  REACTION_OUTCOME,
} from "@gaia/shared/bots";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { BotToFollow } from "../../../../../libs/shared/ts/src/api/generated";
import { botRegistry } from "../../../../../libs/shared/ts/src/bots/metrics";
import {
  replyItem,
  screenFrame,
  stateFrame,
  userItemWith,
  workItem,
} from "../../../../../libs/shared/ts/src/conversation/testing";
import type {
  ConversationFrame,
  ScreenItem,
} from "../../../../../libs/shared/ts/src/conversation/types";
import { RETRY_POLICY } from "../../../../../libs/shared/ts/src/retry";

/** The conversation's screen: a request already answered "On it.", then the work's late result. */
const SCREEN: ScreenItem[] = [
  userItemWith("u1", 1, { surface: "whatsapp", platform_message_id: "11" }),
  replyItem("r1", 2, "On it.", "answered"),
  workItem("t1", 4, "done"),
  replyItem("t1", 6, "Your flight is booked.", "answered"),
];

/** Opens on the screen, then the conversation's state, as the events route does. */
async function* replay(): AsyncGenerator<ConversationFrame> {
  yield screenFrame(SCREEN);
  yield stateFrame(7, "idle");
}

class RestartedAdapter extends BaseBotAdapter {
  readonly platform = "whatsapp" as const;
  protected readonly defaultServerPort = 3203;
  readonly sent: string[] = [];
  /** Errors the platform throws for the next sends, in order. */
  readonly refusals: Error[] = [];
  sendAttempts = 0;
  readonly targets: ActiveBotConversation[] = [];

  protected async initialize(): Promise<void> {
    /* no platform client under test */
  }
  protected async registerCommands(): Promise<void> {
    /* no commands under test */
  }
  protected async registerEvents(): Promise<void> {
    /* no events under test */
  }
  protected async start(): Promise<void> {
    /* nothing to connect */
  }
  protected async stop(): Promise<void> {
    /* nothing to disconnect */
  }
  protected async sendOutboundFile(): Promise<void> {
    /* no file delivery under test */
  }
  protected async deliverOutbound(): Promise<void> {
    /* nothing is sent outside a followed chat */
  }
  protected resumeSurface(
    target: ActiveBotConversation,
  ): Promise<ConversationSurface> {
    this.targets.push(target);
    return this.openChat(target);
  }

  openChat = async (
    _target: ActiveBotConversation,
  ): Promise<ConversationSurface> => {
    return {
      send: async (text) => {
        this.sendAttempts += 1;
        const refusal = this.refusals.shift();
        if (refusal) throw refusal;
        this.sent.push(text);
        return { id: `m${this.sent.length}`, edit: async () => undefined };
      },
      reopen: neverReopened("telegram"),
      react: async () => REACTION_OUTCOME.ATTACHED,
      startTyping: () => () => undefined,
    };
  };

  /** Follows what is owed, as boot does; settles once a batch of it is being followed. */
  resume(): Promise<void> {
    const following = this.nextBatch();
    void this.followOwed();
    return following;
  }

  nextBatch(): Promise<void> {
    return new Promise((resolve) => {
      this.caughtUp = resolve;
    });
  }
}

/** One connection to the server's stream: its events in turn, then silence until the bot stops. */
const connection = (...events: BotToFollow[]) =>
  async function* (_platform: string, signal: AbortSignal, onOpen: () => void) {
    onOpen();
    yield* events;
    if (signal.aborted) return;
    await new Promise((resolve) =>
      signal.addEventListener("abort", resolve, { once: true }),
    );
  };

/** A connection the server or the network ended after its events. */
const dropped = (...events: BotToFollow[]) =>
  async function* (
    _platform: string,
    _signal: AbortSignal,
    onOpen: () => void,
  ) {
    onOpen();
    yield* events;
  };

/** A connection that never opened. */
const refusedWith = (error: Error) =>
  async function* (): AsyncGenerator<BotToFollow> {
    yield await Promise.reject<BotToFollow>(error);
  };

function restarted(active: ActiveBotConversation[]) {
  const adapter = new RestartedAdapter();
  const opened = vi.fn(replay);
  const asked = vi.fn(connection({ conversations: active }));
  const reportFailure = vi.fn();
  Object.assign(adapter, {
    reportDeliveryFailure: reportFailure,
    gaia: { conversationsToFollow: asked, conversationEvents: opened },
  });
  running.push(adapter);
  return { adapter, opened, asked, reportFailure };
}

const running: RestartedAdapter[] = [];
afterEach(async () => {
  for (const adapter of running.splice(0)) await adapter.shutdown("test");
});

const target = (afterSeq: number): ActiveBotConversation => ({
  conversation_id: "c1",
  platform_user_id: "15551234",
  channel_id: null,
  is_dm: true,
  after_seq: afterSeq,
  partial_reply: null,
});

describe("a bot restarted while work ran", () => {
  it("delivers the result that landed after the restart, once", async () => {
    const { adapter, opened, asked } = restarted([target(3)]);

    await adapter.resume();
    await adapter.conversationsIdle();

    expect(asked.mock.calls[0]?.[0]).toBe("whatsapp");
    expect(adapter.targets).toEqual([target(3)]);
    expect(opened).toHaveBeenCalledTimes(1);
    expect(adapter.sent).toEqual(["Your flight is booked."]);
  });

  it("sends nothing again when the reply was delivered before the restart", async () => {
    const { adapter, opened } = restarted([target(7)]);

    await adapter.resume();
    await adapter.conversationsIdle();

    expect(opened).toHaveBeenCalledTimes(1);
    expect(adapter.sent).toEqual([]);
  });
});

/** What axios throws when nothing listens on the API's port yet. */
const refused = () =>
  Object.assign(new Error("connect ECONNREFUSED 127.0.0.1:8000"), {
    code: "ECONNREFUSED",
  });

/** Runs the timers a resume waits on until it settles. */
async function afterWaiting(ms: number, resumed: Promise<void>): Promise<void> {
  await vi.advanceTimersByTimeAsync(ms);
  await resumed;
}

describe("a bot that boots before the API listens", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  // Regression for #2226: a bot booted during maintenance gave up and never followed again.
  it.each([
    ["is down", refused()],
    ["is in maintenance", new GaiaApiError("API error: 503", 503)],
    ["refuses its key", new GaiaApiError("API error: 401", 401)],
  ])(
    "keeps asking on a capped backoff while the API %s, then delivers",
    async (_why, error) => {
      const { adapter, asked } = restarted([target(3)]);
      for (let refusal = 0; refusal < 20; refusal += 1) {
        asked.mockImplementationOnce(refusedWith(error));
      }
      await afterWaiting(
        20 * RETRY_POLICY.STREAM_RECONNECT.maxTimeout,
        adapter.resume(),
      );
      vi.useRealTimers();
      await adapter.conversationsIdle();

      expect(asked).toHaveBeenCalledTimes(21);
      expect(adapter.sent).toEqual(["Your flight is booked."]);
    },
  );

  it("stops asking on shutdown", async () => {
    const { adapter, asked } = restarted([]);
    asked.mockImplementation(refusedWith(refused()));
    void adapter.resume();
    await vi.waitFor(() => expect(asked).toHaveBeenCalledTimes(1));

    await adapter.shutdown("SIGTERM");
    await vi.advanceTimersByTimeAsync(600_000);

    expect(asked).toHaveBeenCalledTimes(1);
  });

  it("asks again at once after a drop, however often it was refused before it connected", async () => {
    const { adapter, asked } = restarted([target(3)]);
    for (let refusal = 0; refusal < 10; refusal += 1) {
      asked.mockImplementationOnce(refusedWith(refused()));
    }
    asked.mockImplementationOnce(dropped({ conversations: [] }));
    void adapter.resume();
    while (asked.mock.calls.length < 11) {
      await vi.advanceTimersByTimeAsync(
        RETRY_POLICY.STREAM_RECONNECT.minTimeout,
      );
    }

    await vi.advanceTimersByTimeAsync(RETRY_POLICY.STREAM_RECONNECT.minTimeout);

    expect(asked).toHaveBeenCalledTimes(12);
  });
});

describe("a running bot", () => {
  it("delivers a conversation the server wakes after boot", async () => {
    const { adapter, asked } = restarted([]);
    let wake: (event: BotToFollow) => void = () => undefined;
    asked.mockImplementationOnce(async function* () {
      yield { conversations: [] };
      yield await new Promise<BotToFollow>((resolve) => {
        wake = resolve;
      });
    });
    await adapter.resume();
    expect(adapter.sent).toEqual([]);

    const woken = adapter.nextBatch();
    await vi.waitFor(() => wake({ conversations: [target(3)] }));
    await woken;
    await adapter.conversationsIdle();

    expect(adapter.sent).toEqual(["Your flight is booked."]);
  });

  it("is given what it missed when its stream drops and opens again", async () => {
    const { adapter, asked } = restarted([target(3)]);
    asked.mockImplementationOnce(dropped({ conversations: [] }));
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    try {
      await adapter.resume();
      const again = adapter.nextBatch();
      await afterWaiting(RETRY_POLICY.STREAM_RECONNECT.maxTimeout, again);
    } finally {
      vi.useRealTimers();
    }
    await adapter.conversationsIdle();

    expect(asked).toHaveBeenCalledTimes(2);
    expect(adapter.sent).toEqual(["Your flight is booked."]);
  });

  it("leaves the platform to a newer process for a minute, then asks again", async () => {
    // Asking at once would take the platform back from the bot a deploy just started.
    const { adapter, asked } = restarted([]);
    asked.mockImplementationOnce(
      dropped({ conversations: [] }, { conversations: null }),
    );
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    try {
      await adapter.resume();
      await vi.advanceTimersByTimeAsync(59_000);
      expect(asked).toHaveBeenCalledTimes(1);

      await vi.advanceTimersByTimeAsync(2_000);
      expect(asked).toHaveBeenCalledTimes(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it("alerts on a chat it cannot open, and still delivers the others", async () => {
    const { adapter, reportFailure } = restarted([
      { ...target(3), conversation_id: "blocked", channel_id: "chan-9" },
      target(3),
    ]);
    const open = adapter.openChat;
    adapter.openChat = async (asked) => {
      if (asked.conversation_id === "blocked") {
        throw grammyError(403, "Forbidden: bot was blocked by the user");
      }
      return open(asked);
    };

    await adapter.resume();
    await adapter.conversationsIdle();

    expect(adapter.sent).toEqual(["Your flight is booked."]);
    expect(reportFailure).toHaveBeenCalledTimes(1);
    expect(reportFailure).toHaveBeenCalledWith(
      expect.objectContaining({
        kind: "send_failed",
        reason: "destination_blocked",
        destination_id: "chan-9",
        is_channel: true,
      }),
    );
  });

  it("says on its metrics whether the API's stream is open", async () => {
    const { adapter } = restarted([]);
    const open = async () => {
      const metric = await botRegistry
        .getSingleMetric("gaia_bot_following")
        ?.get();
      return metric?.values.find((v) => v.labels.platform === "whatsapp")
        ?.value;
    };

    await adapter.resume();
    expect(await open()).toBe(1);
    await adapter.shutdown("SIGTERM");
    await vi.waitFor(async () => expect(await open()).toBe(0));
  });
});

/** grammY's GrammyError: Telegram's status in error_code, its reason in description. */
const grammyError = (
  status: number,
  description: string,
  parameters?: { retry_after: number },
) =>
  Object.assign(new Error(`(${status}: ${description})`), {
    name: "GrammyError",
    error_code: status,
    description,
    parameters,
  });

describe("a platform send during a follow", () => {
  it("is sent again after the platform's retry_after on a rate limit, and the replies land in order", async () => {
    const { adapter } = restarted([target(1)]);
    adapter.refusals.push(
      grammyError(429, "Too Many Requests: retry after 0", { retry_after: 0 }),
    );

    await adapter.resume();
    await adapter.conversationsIdle();

    expect(adapter.sent).toEqual(["On it.", "Your flight is booked."]);
  });

  it("is not sent again when the chat is gone, and that follow ends", async () => {
    const { adapter } = restarted([target(1)]);
    adapter.refusals.push(grammyError(400, "Bad Request: chat not found"));

    await adapter.resume();
    await adapter.conversationsIdle();

    expect(adapter.sendAttempts).toBe(1);
    expect(adapter.sent).toEqual([]);
  });
});

describe("a delivery report the API did not take", () => {
  it("is sent again until the API takes it, so nothing delivered is delivered twice", async () => {
    const { adapter, asked, opened } = restarted([target(3)]);
    const recordDelivered = vi
      .fn()
      .mockRejectedValueOnce(refused())
      .mockResolvedValue({ recorded: true });
    Object.assign(adapter, {
      gaia: {
        conversationsToFollow: asked,
        conversationEvents: opened,
        recordDelivered,
      },
    });
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    try {
      await adapter.resume();
      const idle = adapter.conversationsIdle();
      await vi.advanceTimersByTimeAsync(RETRY_POLICY.OWN_API.maxTimeout * 2);
      await idle;
    } finally {
      vi.useRealTimers();
    }

    const [first, second] = recordDelivered.mock.calls;
    expect(recordDelivered.mock.calls.length).toBeGreaterThanOrEqual(2);
    expect(second).toEqual(first);
    expect(adapter.sent).toEqual(["Your flight is booked."]);
  });
});

/**
 * Tests for the SlackAdapter.
 *
 * The SlackAdapter wraps Slack Bolt and uses Socket Mode, so a live token is
 * required for full integration testing. We isolate the adapter logic by:
 *
 * 1. Mocking @slack/bolt so no real WebSocket connection is established.
 * 2. Mocking @gaia/shared so postAndFollow records its request and surface.
 * 3. Exercising the adapter's private methods directly via TypeScript casts.
 *
 * Covered behaviors:
 * - platform property value
 * - createCommandTarget — send, sendEphemeral, sendCard, startTyping
 * - postSlackMessage — the posted request, the conversation surface (quoted
 *   replies thread and broadcast), and the account-link prompt
 * - registerCommands — ack() called immediately (Slack's 3-second rule)
 * - registerEvents — app_mention strips bot mention, skips bots/subtypes
 * - dispatchCommand — unknown command sends ephemeral error
 */

import { beforeEach, describe, expect, it, vi } from "vitest";

// ---------------------------------------------------------------------------
// Mock @slack/bolt
// ---------------------------------------------------------------------------

const RECEIVED_AT = 1_700_000_000_000;
const mockApp = {
  action: vi.fn(),
  command: vi.fn(),
  event: vi.fn(),
  message: vi.fn(),
  start: vi.fn().mockResolvedValue(undefined),
  stop: vi.fn().mockResolvedValue(undefined),
};

vi.mock("@slack/bolt", () => ({
  App: vi.fn().mockImplementation(() => mockApp),
  SocketModeReceiver: vi
    .fn()
    .mockImplementation(() => ({ client: { on: vi.fn() } })),
}));

// ---------------------------------------------------------------------------
// Mock @gaia/shared
// ---------------------------------------------------------------------------

vi.mock("@gaia/shared/bots", async () => {
  const { makeGaiaSharedMock } = await import("../shared/mocks/gaiaSharedBase");
  // The real boundary and failure recorder, so the runtime-error test reads
  // the bot_event the adapter really prints.
  const actual =
    await vi.importActual<typeof import("@gaia/shared/bots")>(
      "@gaia/shared/bots",
    );
  const base = makeGaiaSharedMock("slack", {
    streamingDefaults: {
      slack: { editIntervalMs: 1500, streaming: true, platform: "slack" },
    },
    defaultCardText: "## Rich Title\nBody text",
  });
  // The Slack adapter lifts the first token of subcommand-style commands
  // into args.subcommand; every other command gets `{}`.
  // Mirror the real extractSubcommandArgs so dispatched args match production.
  const SUBCOMMAND_COMMANDS = new Set(["todo", "workflow"]);
  return {
    ...base,
    withWideEvent: actual.withWideEvent,
    recordBotFailure: actual.recordBotFailure,
    // The real file mapping and capped download, so the inbound-file tests
    // pin what production sends the pipeline and how it fetches.
    slackMention: actual.slackMention,
    mediaKindFromMime: actual.mediaKindFromMime,
    fetchBytesCapped: actual.fetchBytesCapped,
    unfetchableMediaMessage: actual.unfetchableMediaMessage,
    extractSubcommandArgs: vi.fn(
      (commandName: string, rawText: string | undefined) => {
        if (!SUBCOMMAND_COMMANDS.has(commandName)) return {};
        const subcommand = (rawText ?? "").trim().split(/\s+/)[0] || "list";
        return { subcommand };
      },
    ),
  };
});

// ---------------------------------------------------------------------------
// Import adapter after mocks are in place
// ---------------------------------------------------------------------------

import type { OutboundFile, ReactionOutcome } from "@gaia/shared/bots";
import { SlackAdapter, type SlackInbound } from "../../slack/src/adapter";
import { renderSlackCard } from "../../slack/src/card";
import { captureBotEvents } from "../shared/helpers/capture-bot-event";
import {
  lastAuthHandler,
  lastSurface,
  postAndFollowSpy,
} from "../shared/mocks/postAndFollow";

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/** A minimal Slack Web API client mock. */
function makeSlackClient(tsOverride?: string) {
  return {
    chat: {
      postMessage: vi
        .fn()
        .mockResolvedValue({ ts: tsOverride ?? "1234567890.123456" }),
      update: vi.fn().mockResolvedValue({}),
      delete: vi.fn().mockResolvedValue({}),
      postEphemeral: vi.fn().mockResolvedValue({}),
    },
    reactions: {
      add: vi.fn().mockResolvedValue({}),
      remove: vi.fn().mockResolvedValue({}),
    },
  };
}

/** A Bolt `respond` function mock. */
function makeRespondFn() {
  return vi.fn().mockResolvedValue(undefined);
}

// ---------------------------------------------------------------------------
// platform identity
// ---------------------------------------------------------------------------

describe("SlackAdapter - platform identity", () => {
  it('reports platform as "slack"', () => {
    const adapter = new SlackAdapter();
    expect(adapter.platform).toBe("slack");
  });
});

// ---------------------------------------------------------------------------
// createCommandTarget — send
// ---------------------------------------------------------------------------

describe("SlackAdapter - createCommandTarget.send", () => {
  let adapter: SlackAdapter;

  beforeEach(() => {
    vi.clearAllMocks();
    adapter = new SlackAdapter();
  });

  it("calls postMessage with converted mrkdwn and returns editable SentMessage", async () => {
    const client = makeSlackClient("ts-abc");
    const respond = makeRespondFn();

    const target = (
      adapter as unknown as {
        createCommandTarget: (
          userId: string,
          channelId: string,
          clientParam: typeof client,
          respondParam: typeof respond,
          userName?: string,
        ) => {
          send: (
            t: string,
          ) => Promise<{ id: string; edit: (t: string) => Promise<void> }>;
          sendEphemeral: (t: string) => Promise<{ id: string }>;
          sendCard: (m: unknown) => Promise<{ id: string }>;
          startTyping: () => Promise<() => void>;
          platform: string;
          userId: string;
          channelId: string;
        };
      }
    ).createCommandTarget("U123", "C456", client, respond, "johndoe");

    const sent = await target.send("Hello world");

    // renderForPlatform is mocked as identity, so the adapter forwards raw text.
    // The real Slack conversion is covered by the shared formatters tests.
    expect(client.chat.postMessage).toHaveBeenCalledWith({
      channel: "C456",
      text: "Hello world",
    });
    expect(sent.id).toBe("ts-abc");

    // Verify edit works
    await sent.edit("Updated text");
    expect(client.chat.update).toHaveBeenCalledWith({
      channel: "C456",
      ts: "ts-abc",
      text: "Updated text",
    });
  });

  it("returns empty-string id when postMessage returns no ts", async () => {
    const client = makeSlackClient(undefined);
    // Override to return no ts
    client.chat.postMessage = vi.fn().mockResolvedValue({});
    const respond = makeRespondFn();

    const target = (
      adapter as unknown as {
        createCommandTarget: (
          u: string,
          c: string,
          cl: typeof client,
          r: typeof respond,
        ) => { send: (t: string) => Promise<{ id: string }> };
      }
    ).createCommandTarget("U123", "C456", client, respond);

    const sent = await target.send("No ts");
    expect(sent.id).toBe("");
  });
});

// ---------------------------------------------------------------------------
// createCommandTarget — sendEphemeral
// ---------------------------------------------------------------------------

describe("SlackAdapter - createCommandTarget.sendEphemeral", () => {
  it("calls respond with response_type: ephemeral", async () => {
    const adapter = new SlackAdapter();
    const client = makeSlackClient();
    const respond = makeRespondFn();

    const target = (
      adapter as unknown as {
        createCommandTarget: (
          u: string,
          c: string,
          cl: typeof client,
          r: typeof respond,
        ) => { sendEphemeral: (t: string) => Promise<{ id: string }> };
      }
    ).createCommandTarget("U123", "C456", client, respond);

    const sent = await target.sendEphemeral("Only you can see this");

    // renderForPlatform mocked as identity → adapter forwards raw text.
    expect(respond).toHaveBeenCalledWith({
      text: "Only you can see this",
      response_type: "ephemeral",
    });
    expect(sent.id).toBe("ephemeral");
  });

  it("edit on ephemeral SentMessage is a no-op", async () => {
    const adapter = new SlackAdapter();
    const client = makeSlackClient();
    const respond = makeRespondFn();

    const target = (
      adapter as unknown as {
        createCommandTarget: (
          u: string,
          c: string,
          cl: typeof client,
          r: typeof respond,
        ) => {
          sendEphemeral: (
            t: string,
          ) => Promise<{ id: string; edit: (t: string) => Promise<void> }>;
        };
      }
    ).createCommandTarget("U123", "C456", client, respond);

    const sent = await target.sendEphemeral("Ephemeral message");
    // Must not throw
    await expect(sent.edit("Cannot update ephemeral")).resolves.toBeUndefined();
    expect(client.chat.update).not.toHaveBeenCalled();
  });
});

// ---------------------------------------------------------------------------
// createCommandTarget — sendCard
// ---------------------------------------------------------------------------

describe("renderSlackCard", () => {
  it("shows a title too long for a header whole, in a section", () => {
    const title = `Send an email to ${"p".repeat(200)}@x.com`;
    const { blocks } = renderSlackCard({ title, blocks: [], actions: [] });
    expect(blocks).toEqual([
      { type: "section", text: { type: "mrkdwn", text: `**${title}**` } },
    ]);
  });
});

describe("SlackAdapter - createCommandTarget.sendCard", () => {
  it("responds ephemerally with Block Kit and a link button per action", async () => {
    const adapter = new SlackAdapter();
    const client = makeSlackClient();
    const respond = makeRespondFn();

    const target = (
      adapter as unknown as {
        createCommandTarget: (
          u: string,
          c: string,
          cl: typeof client,
          r: typeof respond,
        ) => { sendCard: (m: unknown) => Promise<{ id: string }> };
      }
    ).createCommandTarget("U123", "C456", client, respond);

    const sent = await target.sendCard({
      title: "Settings",
      blocks: [{ kind: "text", markdown: "Your settings" }],
      actions: [
        { kind: "link", label: "Manage", url: "https://gaia.test/settings" },
      ],
    });

    expect(respond).toHaveBeenCalledWith({
      text: "## Rich Title\nBody text", // renderCardText mock return value
      blocks: [
        { type: "header", text: { type: "plain_text", text: "Settings" } },
        {
          type: "section",
          text: { type: "mrkdwn", text: "Your settings" },
        },
        {
          type: "actions",
          elements: [
            {
              type: "button",
              text: { type: "plain_text", text: "Manage" },
              url: "https://gaia.test/settings",
              action_id: "gaia_card:0",
            },
          ],
        },
      ],
      response_type: "ephemeral",
    });
    expect(sent.id).toBe("ephemeral");
  });
});

// ---------------------------------------------------------------------------
// createCommandTarget — startTyping
// ---------------------------------------------------------------------------

describe("SlackAdapter - createCommandTarget.startTyping", () => {
  it("returns a no-op cleanup function (Slack has no typing API for bots)", async () => {
    const adapter = new SlackAdapter();
    const client = makeSlackClient();
    const respond = makeRespondFn();

    const target = (
      adapter as unknown as {
        createCommandTarget: (
          u: string,
          c: string,
          cl: typeof client,
          r: typeof respond,
        ) => { startTyping: () => Promise<() => void> };
      }
    ).createCommandTarget("U123", "C456", client, respond);

    const stopTyping = await target.startTyping();
    expect(typeof stopTyping).toBe("function");
    // Calling stop must not throw
    expect(() => stopTyping()).not.toThrow();
  });
});

// ---------------------------------------------------------------------------
// postSlackMessage — posts the message and follows it in the channel
// ---------------------------------------------------------------------------

type SlackPoster = {
  app: { client: ReturnType<typeof makeSlackClient> };
  postSlackMessage: (
    client: ReturnType<typeof makeSlackClient>,
    inbound: SlackInbound,
  ) => Promise<void>;
};

describe("SlackAdapter - postSlackMessage", () => {
  let adapter: SlackPoster;
  let appClient: ReturnType<typeof makeSlackClient>;
  let eventClient: ReturnType<typeof makeSlackClient>;

  beforeEach(() => {
    vi.clearAllMocks();
    adapter = new SlackAdapter() as unknown as SlackPoster;
    appClient = makeSlackClient("ts-sent");
    adapter.app = { client: appClient };
    eventClient = makeSlackClient();
  });

  it("posts the request with the inbound ts as the platform message id", async () => {
    await adapter.postSlackMessage(eventClient, {
      channelId: "D123",
      userId: "U456",
      message: "Plan my day",
      isDm: true,
      receivedAt: RECEIVED_AT,
      inboundTs: "111.222",
    });

    expect(postAndFollowSpy).toHaveBeenCalledExactlyOnceWith(
      {
        message: "Plan my day",
        platform: "slack",
        platformUserId: "U456",
        channelId: "D123",
        isDm: true,
        platformMessageId: "111.222",
        receivedAt: RECEIVED_AT,
      },
      expect.objectContaining({ send: expect.any(Function) }),
      expect.any(Function),
    );
  });

  it.each([
    { channelId: "C789", isDm: false, replyPrefix: "<@U456> " },
    { channelId: "D123", isDm: true, replyPrefix: undefined },
  ])(
    "names the asker in replies to $channelId only outside a DM",
    async ({ channelId, isDm, replyPrefix }) => {
      await adapter.postSlackMessage(eventClient, {
        channelId,
        userId: "U456",
        message: "hi",
        isDm,
        receivedAt: RECEIVED_AT,
      });

      expect(lastSurface().replyPrefix).toBe(replyPrefix);
    },
  );

  it("posts an unquoted message without threading it", async () => {
    await adapter.postSlackMessage(eventClient, {
      channelId: "C789",
      userId: "U456",
      message: "hi",
      isDm: false,
      receivedAt: RECEIVED_AT,
    });

    await lastSurface().send("the answer", null);

    expect(appClient.chat.postMessage).toHaveBeenCalledExactlyOnceWith({
      channel: "C789",
      text: "the answer",
    });
  });

  it("posts a quoted reply in the thread and broadcasts it to the channel", async () => {
    await adapter.postSlackMessage(eventClient, {
      channelId: "C789",
      userId: "U456",
      message: "hi",
      isDm: false,
      receivedAt: RECEIVED_AT,
    });

    await lastSurface().send("the answer", "111.222");

    expect(appClient.chat.postMessage).toHaveBeenCalledExactlyOnceWith({
      channel: "C789",
      text: "the answer",
      thread_ts: "111.222",
      reply_broadcast: true,
    });
  });

  it("edits the message it posted by its ts", async () => {
    await adapter.postSlackMessage(eventClient, {
      channelId: "C789",
      userId: "U456",
      message: "hi",
      isDm: false,
      receivedAt: RECEIVED_AT,
    });

    const sent = await lastSurface().send("draft", null);
    await sent.edit("final");

    expect(appClient.chat.update).toHaveBeenCalledWith({
      channel: "C789",
      ts: "ts-sent",
      text: "final",
    });
  });

  it("fails the send when Slack returns no ts", async () => {
    appClient.chat.postMessage.mockResolvedValueOnce({});
    await adapter.postSlackMessage(eventClient, {
      channelId: "C789",
      userId: "U456",
      message: "hi",
      isDm: false,
      receivedAt: RECEIVED_AT,
    });

    await expect(lastSurface().send("the answer", null)).rejects.toThrow(
      "chat.postMessage returned no ts",
    );
  });

  it("marks the user's message with eyes while a reply is prepared, and takes the mark off once GAIA stops", async () => {
    await adapter.postSlackMessage(eventClient, {
      channelId: "C789",
      userId: "U456",
      message: "hi",
      isDm: false,
      receivedAt: RECEIVED_AT,
    });

    const stopTyping = lastSurface().startTyping("111.222");
    stopTyping();

    await vi.waitFor(() =>
      expect(appClient.reactions.remove).toHaveBeenCalledExactlyOnceWith({
        channel: "C789",
        timestamp: "111.222",
        name: "eyes",
      }),
    );
    expect(appClient.reactions.add).toHaveBeenCalledExactlyOnceWith({
      channel: "C789",
      timestamp: "111.222",
      name: "eyes",
    });
    expect(appClient.chat.postMessage).not.toHaveBeenCalled();
    expect(appClient.chat.delete).not.toHaveBeenCalled();
  });

  it("shows no typing mark when there is no user message to put it on", async () => {
    await adapter.postSlackMessage(eventClient, {
      channelId: "C789",
      userId: "U456",
      message: "hi",
      isDm: false,
      receivedAt: RECEIVED_AT,
    });

    lastSurface().startTyping(null)();

    expect(appClient.reactions.add).not.toHaveBeenCalled();
    expect(appClient.chat.postMessage).not.toHaveBeenCalled();
  });

  it("reacts to a message in the conversation's channel", async () => {
    const react = vi
      .spyOn(adapter as unknown as SlackReactor, "reactToMessage")
      .mockResolvedValue("attached");
    await adapter.postSlackMessage(eventClient, {
      channelId: "D123",
      userId: "U456",
      message: "hi",
      isDm: true,
      receivedAt: RECEIVED_AT,
    });

    await expect(lastSurface().react("111.222", "👍", "🔎")).resolves.toBe(
      "attached",
    );
    expect(react).toHaveBeenCalledWith("D123", "111.222", "👍", true, "🔎");
  });

  it("sends the account link straight into a DM", async () => {
    await adapter.postSlackMessage(eventClient, {
      channelId: "D123",
      userId: "U456",
      message: "hi",
      isDm: true,
      receivedAt: RECEIVED_AT,
    });

    await lastAuthHandler()("https://gaia.test/link");

    expect(eventClient.chat.postMessage).toHaveBeenCalledExactlyOnceWith({
      channel: "D123",
      text: "Link your account to GAIA: https://gaia.test/link",
    });
    expect(eventClient.chat.postEphemeral).not.toHaveBeenCalled();
  });

  it("sends the account link as an ephemeral in a public channel", async () => {
    await adapter.postSlackMessage(eventClient, {
      channelId: "C789",
      userId: "U456",
      message: "hi",
      isDm: false,
      receivedAt: RECEIVED_AT,
    });

    await lastAuthHandler()("https://gaia.test/link");

    expect(eventClient.chat.postEphemeral).toHaveBeenCalledExactlyOnceWith({
      channel: "C789",
      user: "U456",
      text: "Link your account to GAIA: https://gaia.test/link",
    });
    expect(eventClient.chat.postMessage).not.toHaveBeenCalled();
  });
});

// ---------------------------------------------------------------------------
// ACK timing — registerCommands calls ack() immediately
// ---------------------------------------------------------------------------

describe("SlackAdapter - ACK timing in registerCommands", () => {
  it("acks immediately and dispatches the command with subcommand args", async () => {
    vi.clearAllMocks();
    const adapter = new SlackAdapter();

    // Give adapter a mock app
    (adapter as unknown as { app: typeof mockApp }).app = { ...mockApp };

    // Spy on the base dispatch so we can assert the args object that the
    // adapter derives from the raw slash-command text reaches it.
    const dispatchSpy = vi
      .spyOn(
        adapter as unknown as { dispatchCommand: () => Promise<void> },
        "dispatchCommand",
      )
      .mockResolvedValue(undefined);

    const commands = [
      {
        name: "todo",
        description: "Manage todos",
        options: [],
        execute: vi.fn().mockResolvedValue(undefined),
      },
    ];

    await (
      adapter as unknown as {
        registerCommands: (cmds: typeof commands) => Promise<void>;
      }
    ).registerCommands(commands);

    // Bolt's app.command should have been called with the slash-prefixed command name
    expect(mockApp.command).toHaveBeenCalledWith("/todo", expect.any(Function));

    // Extract and invoke the registered handler to verify ack() is called first.
    const handlerFn = vi.mocked(mockApp.command).mock.calls[0][1] as (args: {
      command: {
        user_id: string;
        channel_id: string;
        text: string;
        user_name: string;
      };
      ack: () => Promise<void>;
      respond: () => Promise<void>;
      client: ReturnType<typeof makeSlackClient>;
    }) => Promise<void>;

    const ack = vi.fn().mockResolvedValue(undefined);
    const respond = makeRespondFn();
    const client = makeSlackClient();

    await handlerFn({
      command: {
        user_id: "U1",
        channel_id: "C1",
        text: "add buy milk",
        user_name: "alice",
      },
      ack,
      respond,
      client,
    });

    // Slack's 3-second rule: ack() fires before any other work.
    expect(ack).toHaveBeenCalledOnce();

    // The first token of a subcommand command becomes args.subcommand,
    // and the raw text is forwarded so the command can parse the remainder.
    expect(dispatchSpy).toHaveBeenCalledWith(
      "todo",
      expect.objectContaining({ platform: "slack", userId: "U1" }),
      { subcommand: "add" },
      "add buy milk",
    );
  });

  it("dispatches a non-subcommand command with an empty args object", async () => {
    vi.clearAllMocks();
    const adapter = new SlackAdapter();
    (adapter as unknown as { app: typeof mockApp }).app = { ...mockApp };

    const dispatchSpy = vi
      .spyOn(
        adapter as unknown as { dispatchCommand: () => Promise<void> },
        "dispatchCommand",
      )
      .mockResolvedValue(undefined);

    const commands = [
      {
        name: "help",
        description: "Show help",
        options: [],
        execute: vi.fn().mockResolvedValue(undefined),
      },
    ];

    await (
      adapter as unknown as {
        registerCommands: (cmds: typeof commands) => Promise<void>;
      }
    ).registerCommands(commands);

    const handlerFn = vi.mocked(mockApp.command).mock.calls[0][1] as (args: {
      command: {
        user_id: string;
        channel_id: string;
        text: string;
        user_name: string;
      };
      ack: () => Promise<void>;
      respond: () => Promise<void>;
      client: ReturnType<typeof makeSlackClient>;
    }) => Promise<void>;

    await handlerFn({
      command: {
        user_id: "U1",
        channel_id: "C1",
        text: "",
        user_name: "alice",
      },
      ack: vi.fn().mockResolvedValue(undefined),
      respond: makeRespondFn(),
      client: makeSlackClient(),
    });

    // `help` is not a subcommand command, so it dispatches with empty args.
    expect(dispatchSpy).toHaveBeenCalledWith(
      "help",
      expect.objectContaining({ platform: "slack", userId: "U1" }),
      {},
      undefined,
    );
  });
});

// ---------------------------------------------------------------------------
// registerGaiaCommand — /gaia with no message sends ephemeral usage hint
// ---------------------------------------------------------------------------

describe("SlackAdapter - /gaia command with no message", () => {
  it("sends usage hint as ephemeral when /gaia is invoked with empty text", async () => {
    vi.clearAllMocks();
    const adapter = new SlackAdapter();
    (adapter as unknown as { app: typeof mockApp }).app = { ...mockApp };

    // registerGaiaCommand is invoked via registerCommands when cmd.name === "gaia"
    await (
      adapter as unknown as {
        registerGaiaCommand: () => void;
      }
    ).registerGaiaCommand();

    // Retrieve the /gaia handler registered via app.command
    const handlerFn = vi.mocked(mockApp.command).mock.calls[0][1] as (args: {
      command: { user_id: string; channel_id: string; text: string };
      ack: () => Promise<void>;
      client: ReturnType<typeof makeSlackClient>;
    }) => Promise<void>;

    const ack = vi.fn().mockResolvedValue(undefined);
    const client = makeSlackClient();

    await handlerFn({
      command: { user_id: "U1", channel_id: "C1", text: "" },
      ack,
      client,
    });

    expect(ack).toHaveBeenCalledOnce();
    expect(client.chat.postEphemeral).toHaveBeenCalledWith({
      channel: "C1",
      user: "U1",
      text: "Please provide a message. Usage: /gaia <your message>",
    });
    expect(postAndFollowSpy).not.toHaveBeenCalled();
  });
});

// ---------------------------------------------------------------------------
// registerEvents — app_mention strips bot mention, skips empty content
// ---------------------------------------------------------------------------

// Boots a SlackAdapter with a mock gaia + app and runs registerEvents so the
// event/message handlers are registered. Shared by the app_mention and DM
// describes, which differ only in which handler they pull off the mock.
async function bootSlackWithEvents() {
  vi.clearAllMocks();
  const adapter = new SlackAdapter();
  // boot() is not called in tests; inject a mock gaia so this.gaia !== undefined
  (adapter as unknown as { gaia: object }).gaia = {};

  const appMock = { ...mockApp, event: vi.fn(), message: vi.fn() };
  (adapter as unknown as { app: typeof appMock }).app = appMock;

  await (
    adapter as unknown as { registerEvents: () => Promise<void> }
  ).registerEvents();

  return { adapter, appMock };
}

describe("SlackAdapter - app_mention event handling", () => {
  let mentionHandler: (args: {
    event: { text: string; user: string; channel: string };
    client: ReturnType<typeof makeSlackClient>;
    context: { botUserId?: string };
  }) => Promise<void>;

  beforeEach(async () => {
    const booted = await bootSlackWithEvents();
    // The first event() call registers app_mention
    mentionHandler = vi.mocked(booted.appMock.event).mock
      .calls[0][1] as typeof mentionHandler;
  });

  it("strips bot mention from event text before posting", async () => {
    const client = makeSlackClient("ts-mention");

    await mentionHandler({
      event: {
        text: "<@BOTID> What should I do today?",
        user: "U999",
        channel: "C111",
      },
      client,
      context: { botUserId: "BOTID" },
    });

    expect(postAndFollowSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        message: "What should I do today?",
        platform: "slack",
        platformUserId: "U999",
        channelId: "C111",
      }),
      expect.objectContaining({ send: expect.any(Function) }),
      expect.any(Function),
    );
  });

  it("posts 'How can I help you?' when mention text is empty after stripping", async () => {
    const client = makeSlackClient();

    await mentionHandler({
      event: { text: "<@BOTID>", user: "U999", channel: "C111" },
      client,
      context: { botUserId: "BOTID" },
    });

    expect(client.chat.postMessage).toHaveBeenCalledWith({
      channel: "C111",
      text: "<@U999> How can I help you?",
    });
    expect(postAndFollowSpy).not.toHaveBeenCalled();
  });

  it("skips event when userId is missing", async () => {
    const client = makeSlackClient();

    // user is undefined → adapter should early-return
    await mentionHandler({
      // @ts-expect-error intentionally omitting user
      event: { text: "<@BOTID> hello", channel: "C111" },
      client,
      context: { botUserId: "BOTID" },
    });

    expect(postAndFollowSpy).not.toHaveBeenCalled();
    expect(client.chat.postMessage).not.toHaveBeenCalled();
  });
});

// ---------------------------------------------------------------------------
// registerEvents — DM message handler filters subtypes and non-IM channels
// ---------------------------------------------------------------------------

describe("SlackAdapter - DM message event handling", () => {
  let dmHandler: (args: {
    message: {
      text?: string;
      user?: string;
      channel?: string;
      channel_type?: string;
      subtype?: string;
    };
    client: ReturnType<typeof makeSlackClient>;
  }) => Promise<void>;

  beforeEach(async () => {
    const booted = await bootSlackWithEvents();
    // The message() call registers the DM handler
    dmHandler = vi.mocked(booted.appMock.message).mock
      .calls[0][0] as typeof dmHandler;
  });

  it("posts a valid IM message", async () => {
    const client = makeSlackClient("ts-dm");

    await dmHandler({
      message: {
        text: "Hello GAIA",
        user: "U555",
        channel: "D123",
        channel_type: "im",
      },
      client,
    });

    expect(postAndFollowSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        message: "Hello GAIA",
        platform: "slack",
        platformUserId: "U555",
        channelId: "D123",
      }),
      expect.objectContaining({ send: expect.any(Function) }),
      expect.any(Function),
    );
  });

  it("ignores message with subtype (e.g. bot_message)", async () => {
    const client = makeSlackClient();

    await dmHandler({
      message: {
        text: "Bot said something",
        user: "U555",
        channel: "D123",
        channel_type: "im",
        subtype: "bot_message",
      },
      client,
    });

    expect(postAndFollowSpy).not.toHaveBeenCalled();
  });

  it("ignores message that is not in an IM channel", async () => {
    const client = makeSlackClient();

    await dmHandler({
      message: {
        text: "Channel message",
        user: "U555",
        channel: "C999",
        channel_type: "channel",
      },
      client,
    });

    expect(postAndFollowSpy).not.toHaveBeenCalled();
  });

  it("ignores message with missing text, user, or channel", async () => {
    const client = makeSlackClient();

    await dmHandler({
      message: { channel_type: "im" },
      client,
    });

    expect(postAndFollowSpy).not.toHaveBeenCalled();
  });
});

// ---------------------------------------------------------------------------
// Inbound files — DMs with subtype file_share, and @mentions carrying files
// ---------------------------------------------------------------------------

/** A Slack file object as Bolt's FileShareMessageEvent / AppMentionEvent carry it. */
const SLACK_PDF = {
  id: "F1",
  name: "report.pdf",
  mimetype: "application/pdf",
  size: 2048,
  url_private_download: "https://files.slack.test/F1/report.pdf",
};

const UPLOADED = {
  fileId: "file-1",
  url: "https://gaia.test/file-1",
  filename: "report.pdf",
  type: "application/pdf",
};

describe("SlackAdapter - inbound files", () => {
  let adapter: SlackAdapter;
  let appMock: {
    event: ReturnType<typeof vi.fn>;
    message: ReturnType<typeof vi.fn>;
  };
  let resolveMedia: ReturnType<typeof vi.fn>;

  type FileHandler = (args: {
    message?: Record<string, unknown>;
    event?: Record<string, unknown>;
    client: ReturnType<typeof makeSlackClient>;
    context?: { botUserId?: string };
  }) => Promise<void>;

  const dm = (): FileHandler => appMock.message.mock.calls[0][0] as FileHandler;
  const mention = (): FileHandler =>
    appMock.event.mock.calls[0][1] as FileHandler;

  beforeEach(async () => {
    const booted = await bootSlackWithEvents();
    adapter = booted.adapter;
    appMock = booted.appMock;
    (adapter as unknown as { token: string }).token = "xoxb-test";
    resolveMedia = (
      adapter as unknown as { resolveIncomingMedia: ReturnType<typeof vi.fn> }
    ).resolveIncomingMedia;
    resolveMedia.mockResolvedValue({
      notice: "",
      text: "summarize this",
      attachments: [UPLOADED],
    });
  });

  it("reads a DM that carries a file instead of dropping it", async () => {
    const client = makeSlackClient("ts-file");

    await dm()({
      message: {
        type: "message",
        subtype: "file_share",
        text: "summarize this",
        user: "U555",
        channel: "D123",
        channel_type: "im",
        ts: "111.222",
        files: [SLACK_PDF],
      },
      client,
    });

    const [items, userId, channelId] = resolveMedia.mock.calls[0];
    expect(userId).toBe("U555");
    expect(channelId).toBe("D123");
    expect(items).toHaveLength(1);
    expect(items[0].media).toEqual({
      kind: "document",
      isVoiceNote: false,
      mimeType: "application/pdf",
      filename: "report.pdf",
      sizeBytes: 2048,
      caption: "summarize this",
    });
    expect(postAndFollowSpy).toHaveBeenCalledWith(
      expect.objectContaining({
        message: "summarize this",
        channelId: "D123",
        fileIds: ["file-1"],
        fileData: [UPLOADED],
      }),
      expect.objectContaining({ send: expect.any(Function) }),
      expect.any(Function),
    );
  });

  it("reads a file sent with no text", async () => {
    const client = makeSlackClient("ts-file");

    await dm()({
      message: {
        type: "message",
        subtype: "file_share",
        text: "",
        user: "U555",
        channel: "D123",
        channel_type: "im",
        ts: "111.222",
        files: [SLACK_PDF],
      },
      client,
    });

    expect(resolveMedia).toHaveBeenCalledTimes(1);
    expect(resolveMedia.mock.calls[0][0][0].media.caption).toBeUndefined();
    expect(postAndFollowSpy).toHaveBeenCalled();
  });

  it("downloads a Slack file with the bot token, since url_private needs auth", async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => ({
      ok: true,
      status: 200,
      body: new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(new Uint8Array([9, 9]));
          controller.close();
        },
      }),
    }));
    vi.stubGlobal("fetch", fetchMock);

    await dm()({
      message: {
        type: "message",
        subtype: "file_share",
        text: "",
        user: "U555",
        channel: "D123",
        channel_type: "im",
        files: [SLACK_PDF],
      },
      client: makeSlackClient(),
    });
    const bytes = await resolveMedia.mock.calls[0][0][0].download(1024);
    vi.unstubAllGlobals();

    expect(Array.from(bytes)).toEqual([9, 9]);
    expect(fetchMock.mock.calls[0][0]).toBe(SLACK_PDF.url_private_download);
    expect(
      new Headers(fetchMock.mock.calls[0][1]?.headers).get("Authorization"),
    ).toBe("Bearer xoxb-test");
  });

  it("posts the pipeline's notices, then streams what was read", async () => {
    resolveMedia.mockResolvedValueOnce({
      notice: "Up to 5 files per message. Read the first 5, skipped 1.",
      text: "summarize this",
      attachments: [UPLOADED],
    });
    const client = makeSlackClient();

    await dm()({
      message: {
        type: "message",
        subtype: "file_share",
        text: "summarize this",
        user: "U555",
        channel: "D123",
        channel_type: "im",
        files: [SLACK_PDF],
      },
      client,
    });

    expect(client.chat.postMessage).toHaveBeenCalledWith({
      channel: "D123",
      text: "Up to 5 files per message. Read the first 5, skipped 1.",
    });
    expect(postAndFollowSpy).toHaveBeenCalled();
  });

  it("reads the files on an @mention", async () => {
    await mention()({
      event: {
        type: "app_mention",
        text: "<@BOTID> what does this say?",
        user: "U999",
        channel: "C111",
        ts: "333.444",
        files: [SLACK_PDF],
      },
      client: makeSlackClient("ts-mention"),
      context: { botUserId: "BOTID" },
    });

    const [items, userId, channelId] = resolveMedia.mock.calls[0];
    expect(userId).toBe("U999");
    expect(channelId).toBe("C111");
    expect(items[0].media).toMatchObject({
      filename: "report.pdf",
      caption: "what does this say?",
    });
    expect(postAndFollowSpy).toHaveBeenCalledWith(
      expect.objectContaining({ channelId: "C111", fileIds: ["file-1"] }),
      expect.objectContaining({ send: expect.any(Function) }),
      expect.any(Function),
    );
  });
});

// ---------------------------------------------------------------------------
// dispatchCommand — unknown command sends ephemeral error
// ---------------------------------------------------------------------------

describe("SlackAdapter - dispatchCommand unknown command", () => {
  it("sends ephemeral error for unregistered command name", async () => {
    const adapter = new SlackAdapter();

    const target = {
      platform: "slack" as const,
      userId: "U123",
      channelId: "C456",
      send: vi.fn(),
      sendEphemeral: vi
        .fn()
        .mockResolvedValue({ id: "ephemeral", edit: vi.fn() }),
      sendCard: vi.fn(),
      startTyping: vi.fn(),
    };

    await (
      adapter as unknown as {
        dispatchCommand: (
          name: string,
          targetParam: typeof target,
        ) => Promise<void>;
      }
    ).dispatchCommand("mystery", target);

    expect(target.sendEphemeral).toHaveBeenCalledWith(
      "Unknown command: /mystery",
    );
  });
});

// ---------------------------------------------------------------------------
// deliverOutbound — channel vs DM routing (backend-originated proactive sends)
// ---------------------------------------------------------------------------

describe("SlackAdapter - deliverOutbound channel routing", () => {
  type Deliverer = {
    deliverOutbound: (
      destinationId: string,
      text: string,
      isChannel: boolean,
    ) => Promise<void>;
    app: unknown;
  };

  function makeApp() {
    return {
      client: {
        chat: { postMessage: vi.fn().mockResolvedValue({ ts: "1.1" }) },
        conversations: {
          open: vi.fn().mockResolvedValue({ channel: { id: "D-dm" } }),
        },
      },
    };
  }

  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("posts directly to the channel id and skips DM resolution when isChannel", async () => {
    const adapter = new SlackAdapter() as unknown as Deliverer;
    const app = makeApp();
    adapter.app = app;

    await adapter.deliverOutbound("C-group", "hi", true);

    expect(app.client.conversations.open).not.toHaveBeenCalled();
    expect(app.client.chat.postMessage).toHaveBeenCalledWith({
      channel: "C-group",
      text: "hi",
    });
  });

  it("resolves the user's DM channel before posting when not a channel", async () => {
    const adapter = new SlackAdapter() as unknown as Deliverer;
    const app = makeApp();
    adapter.app = app;

    await adapter.deliverOutbound("U-user", "hi", false);

    expect(app.client.conversations.open).toHaveBeenCalledWith({
      users: "U-user",
    });
    expect(app.client.chat.postMessage).toHaveBeenCalledWith({
      channel: "D-dm",
      text: "hi",
    });
  });
});

describe("SlackAdapter - sendOutboundFile channel routing", () => {
  type FileDeliverer = {
    sendOutboundFile: (
      destinationId: string,
      file: OutboundFile,
      isChannel: boolean,
    ) => Promise<void>;
    app: unknown;
  };

  const shot: OutboundFile = {
    data: Buffer.from("png"),
    mime: "image/png",
    filename: "browser-step-1.png",
    caption: "Step 1",
  };

  function makeAdapter() {
    const adapter = new SlackAdapter() as unknown as FileDeliverer;
    const app = {
      client: {
        files: { uploadV2: vi.fn().mockResolvedValue({}) },
        conversations: {
          open: vi.fn().mockResolvedValue({ channel: { id: "D-dm" } }),
        },
      },
    };
    adapter.app = app;
    return { adapter, app };
  }

  it("uploads a group's photo into the channel and skips DM resolution", async () => {
    const { adapter, app } = makeAdapter();

    await adapter.sendOutboundFile("C-group", shot, true);

    expect(app.client.conversations.open).not.toHaveBeenCalled();
    expect(app.client.files.uploadV2).toHaveBeenCalledWith(
      expect.objectContaining({ channel_id: "C-group" }),
    );
  });

  it("uploads a photo to the user's DM when not a channel", async () => {
    const { adapter, app } = makeAdapter();

    await adapter.sendOutboundFile("U-user", shot, false);

    expect(app.client.conversations.open).toHaveBeenCalledWith({
      users: "U-user",
    });
    expect(app.client.files.uploadV2).toHaveBeenCalledWith(
      expect.objectContaining({ channel_id: "D-dm" }),
    );
  });

  it("re-resolves the DM after an upload to a stale DM channel fails", async () => {
    const { adapter, app } = makeAdapter();
    app.client.files.uploadV2.mockRejectedValueOnce(
      new Error("channel_not_found"),
    );

    await expect(
      adapter.sendOutboundFile("U-user", shot, false),
    ).rejects.toThrow("channel_not_found");
    await adapter.sendOutboundFile("U-user", shot, false);

    expect(app.client.conversations.open).toHaveBeenCalledTimes(2);
  });
});

// ---------------------------------------------------------------------------
// app.error — Bolt's last-resort handler
// ---------------------------------------------------------------------------

// The mock above does not reach apps/bots/slack's @slack/bolt, so this is a real
// Bolt App dispatching a throwing listener into the adapter's error handler;
// app_uninstalled skips Bolt's authorize step, so no Slack API call is made.
describe("SlackAdapter - runtime errors", () => {
  interface RealBoltApp {
    event: (type: string, listener: () => Promise<void>) => void;
    processEvent: (event: {
      body: Record<string, unknown>;
      ack: () => Promise<void>;
    }) => Promise<void>;
  }

  async function bootRealApp(): Promise<RealBoltApp> {
    vi.stubEnv("SLACK_BOT_TOKEN", "xoxb-test");
    vi.stubEnv("SLACK_SIGNING_SECRET", "signing-secret");
    vi.stubEnv("SLACK_APP_TOKEN", "xapp-test");
    const adapter = new SlackAdapter();
    await (
      adapter as unknown as { initialize: () => Promise<void> }
    ).initialize();
    vi.unstubAllEnvs();
    return (adapter as unknown as { app: RealBoltApp }).app;
  }

  it("turns a listener crash into a failed bot_runtime_error event with its reason and hashed user", async () => {
    const app = await bootRealApp();
    app.event("app_uninstalled", async () => {
      throw new Error("An API error occurred: channel_not_found");
    });

    const events = await captureBotEvents("bot_runtime_error", () =>
      app.processEvent({
        body: {
          type: "event_callback",
          team_id: "T1",
          api_app_id: "A1",
          event: { type: "app_uninstalled", user: "U123" },
        },
        ack: async () => undefined,
      }),
    );

    expect(events).toHaveLength(1);
    expect(events[0]).toMatchObject({
      platform: "slack",
      outcome: "failed",
      reason: "destination_not_found",
      user_hash: "h_U123",
    });
    expect(JSON.stringify(events[0])).not.toContain('"U123"');
  });
});

// ---------------------------------------------------------------------------
// reactToMessage — the native reaction primitive, and the live turn using it
// ---------------------------------------------------------------------------

type SlackReactor = {
  reactToMessage: (
    destinationId: string,
    platformMessageId: string,
    emoji: string,
    isChannel: boolean,
    replaces: string | null,
  ) => Promise<ReactionOutcome>;
  app: unknown;
};

describe("SlackAdapter - reactToMessage", () => {
  function makeReactor(
    reactionsAdd: unknown,
    reactionsRemove: unknown = vi.fn().mockResolvedValue({}),
  ) {
    const adapter = new SlackAdapter() as unknown as SlackReactor;
    adapter.app = {
      client: {
        chat: { postMessage: vi.fn().mockResolvedValue({ ts: "1.1" }) },
        conversations: {
          open: vi.fn().mockResolvedValue({ channel: { id: "D-dm" } }),
        },
        reactions: { add: reactionsAdd, remove: reactionsRemove },
      },
    };
    return adapter;
  }

  function postMessageOf(adapter: SlackReactor) {
    return (
      adapter.app as {
        client: { chat: { postMessage: ReturnType<typeof vi.fn> } };
      }
    ).client.chat.postMessage;
  }

  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("takes GAIA's earlier reaction off before adding the new one", async () => {
    const order: string[] = [];
    const add = vi.fn(async ({ name }: { name: string }) => {
      order.push(`add ${name}`);
      return {};
    });
    const remove = vi.fn(async ({ name }: { name: string }) => {
      order.push(`remove ${name}`);
      return {};
    });
    const adapter = makeReactor(add, remove);

    const attached = await adapter.reactToMessage(
      "C-group",
      "123.456",
      "👍",
      true,
      "🔎",
    );

    expect(attached).toBe("attached");
    expect(order).toEqual(["remove mag_right", "add +1"]);
    expect(remove).toHaveBeenCalledWith({
      channel: "C-group",
      timestamp: "123.456",
      name: "mag_right",
    });
  });

  it("still adds the new reaction when the old one cannot be taken off", async () => {
    const add = vi.fn().mockResolvedValue({});
    const remove = vi.fn().mockRejectedValue(new Error("no_reaction"));
    const adapter = makeReactor(add, remove);

    const attached = await adapter.reactToMessage(
      "C-group",
      "123.456",
      "👍",
      true,
      "🔎",
    );

    expect(attached).toBe("attached");
    expect(add).toHaveBeenCalledOnce();
  });

  it("takes Slack's already_reacted as the reaction in place, so a repeat never goes out as text", async () => {
    const add = vi.fn().mockRejectedValue(
      Object.assign(new Error("An API error occurred: already_reacted"), {
        code: "slack_webapi_platform_error",
        data: { ok: false, error: "already_reacted" },
      }),
    );
    const adapter = makeReactor(add);

    await expect(
      adapter.reactToMessage("C-group", "123.456", "👍", true, null),
    ).resolves.toBe("attached");
    await expect(
      makeReactor(
        vi.fn().mockRejectedValue(
          Object.assign(new Error("An API error occurred: message_not_found"), {
            data: { ok: false, error: "message_not_found" },
          }),
        ),
      ).reactToMessage("C-group", "123.456", "👍", true, null),
    ).resolves.toBe("attach_failed");
  });

  it("attaches via reactions.add with the shortcode in a channel", async () => {
    const add = vi.fn().mockResolvedValue({});
    const adapter = makeReactor(add);

    const attached = await adapter.reactToMessage(
      "C-group",
      "123.456",
      "👍",
      true,
      null,
    );

    expect(attached).toBe("attached");
    expect(add).toHaveBeenCalledWith({
      channel: "C-group",
      timestamp: "123.456",
      name: "+1",
    });
  });

  it("resolves the DM channel for user destinations", async () => {
    const add = vi.fn().mockResolvedValue({});
    const adapter = makeReactor(add);

    await adapter.reactToMessage("U-user", "123.456", "✅", false, null);

    expect(add).toHaveBeenCalledWith({
      channel: "D-dm",
      timestamp: "123.456",
      name: "white_check_mark",
    });
  });

  it("attaches any standard emoji comms picks, not only a curated few", async () => {
    const add = vi.fn().mockResolvedValue({});
    const adapter = makeReactor(add);

    const attached = await adapter.reactToMessage(
      "C-group",
      "123.456",
      "😅",
      true,
      null,
    );

    expect(attached).toBe("attached");
    expect(add).toHaveBeenCalledWith({
      channel: "C-group",
      timestamp: "123.456",
      name: "sweat_smile",
    });
  });

  it("refuses an emoji with no known shortcode without calling Slack or sending text", async () => {
    const add = vi.fn().mockResolvedValue({});
    const adapter = makeReactor(add);

    const attached = await adapter.reactToMessage(
      "C-group",
      "123.456",
      "🫡",
      true,
      null,
    );

    expect(attached).toBe("unmapped_emoji");
    expect(add).not.toHaveBeenCalled();
    expect(postMessageOf(adapter)).not.toHaveBeenCalled();
  });

  it("refuses without sending text when attach fails", async () => {
    const add = vi.fn().mockRejectedValue(new Error("message_not_found"));
    const adapter = makeReactor(add);

    const attached = await adapter.reactToMessage(
      "C-group",
      "123.456",
      "👍",
      true,
      null,
    );

    expect(attached).toBe("attach_failed");
    expect(postMessageOf(adapter)).not.toHaveBeenCalled();
  });
});

describe("SlackAdapter - /gaia command with a message", () => {
  it("posts it without a platform message id, since a slash command has no message to react to", async () => {
    vi.clearAllMocks();
    const adapter = new SlackAdapter();
    (adapter as unknown as { app: typeof mockApp }).app = { ...mockApp };
    (
      adapter as unknown as { registerGaiaCommand: () => void }
    ).registerGaiaCommand();
    const handlerFn = vi.mocked(mockApp.command).mock.calls[0][1] as (args: {
      command: { user_id: string; channel_id: string; text: string };
      ack: () => Promise<void>;
      client: ReturnType<typeof makeSlackClient>;
    }) => Promise<void>;

    await handlerFn({
      command: { user_id: "U1", channel_id: "D42", text: "plan my day" },
      ack: vi.fn().mockResolvedValue(undefined),
      client: makeSlackClient(),
    });

    const request = postAndFollowSpy.mock.calls[0][0];
    expect(request).toMatchObject({
      message: "plan my day",
      channelId: "D42",
      isDm: true,
    });
    expect(request.platformMessageId).toBeUndefined();
  });
});

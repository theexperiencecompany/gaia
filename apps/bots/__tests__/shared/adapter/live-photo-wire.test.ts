/**
 * A browser run's live photo as each platform's API receives it: the real follower,
 * adapter, GaiaClient and platform SDK (grammY, Slack's WebClient, discord.js) over HTTP.
 * Only the far end is a stand-in: one local server that keeps each chat's messages.
 */
import { createServer, type IncomingMessage, type Server } from "node:http";
import { createRequire } from "node:module";
import type { AddressInfo } from "node:net";
import {
  type BaseBotAdapter,
  ConversationFollower,
  type ConversationSurface,
  type FollowSurface,
  type LivePhotos,
  STREAMING_DEFAULTS,
} from "@gaia/shared/bots";
import { Client, GatewayIntentBits } from "discord.js";
import { Bot } from "grammy";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { GaiaClient } from "../../../../../libs/shared/ts/src/bots/api";
import {
  groupedTimeline,
  insertFrame,
  screenFrame,
  updateFrame,
  workItem,
} from "../../../../../libs/shared/ts/src/conversation/testing";
import { DiscordAdapter } from "../../../discord/src/adapter";
import { HarnessAdapter } from "../../../harness/src/adapter";
import { resolveEmulation } from "../../../harness/src/emulation";
import { TranscriptRecorder } from "../../../harness/src/transcript";
import { ImessageAdapter } from "../../../imessage/src/adapter";
import { SlackAdapter } from "../../../slack/src/adapter";
import { TelegramAdapter } from "../../../telegram/src/adapter";
import { WhatsAppAdapter } from "../../../whatsapp/src/adapter";
import { feed, inbound, startAfter } from "../conversation/follower-platform";

const { WebClient } = createRequire(
  createRequire(
    new URL("../../../slack/package.json", import.meta.url),
  ).resolve("@slack/bolt"),
)("@slack/web-api") as {
  WebClient: new (token: string, options: Record<string, unknown>) => unknown;
};

const USER = "900000000000000001";
const DM = "900000000000000002";
const BOT = "900000000000000003";

interface Received {
  method: string;
  path: string;
  body: string;
}
/** One message as the platform holds it. */
interface Held {
  image: string;
  caption: string;
}

const PNG = (n: number) => `png-bytes-of-step-${n}`;

/** A part of a multipart body, or a field of a form or JSON one. */
function field(body: string, name: string): string | undefined {
  if (body.startsWith("{")) {
    const value: unknown = JSON.parse(body)[name];
    return typeof value === "string" ? value : value && JSON.stringify(value);
  }
  const part = body.match(
    new RegExp(
      `name="?${name.replace(/[[\]]/g, "\\$&")}"?\\r\\n(?:content-type[^\\r]*\\r\\n)?\\r\\n([\\s\\S]*?)\\r\\n--`,
      "i",
    ),
  );
  return part ? part[1] : (new URLSearchParams(body).get(name) ?? undefined);
}
const uploaded = (body: string) => body.match(/png-bytes-of-step-\d+/)?.[0];

const read = async (request: IncomingMessage): Promise<string> => {
  const chunks: Buffer[] = [];
  for await (const chunk of request) chunks.push(chunk as Buffer);
  return Buffer.concat(chunks).toString("utf8");
};

type Refusal = { status: number; body: Record<string, unknown> };

describe("a browser run's live photo on the wire", () => {
  let server: Server;
  let base: string;
  let received: Received[];
  let messages: Map<string, Held>;
  /** What the platform answers instead of doing the call. */
  let refuse: (call: Received) => Refusal | null;

  const next = () => String(messages.size + 1);

  const telegramApi = ({ path, body }: Received): Refusal | null => {
    const telegram = path.match(/^\/bot[^/]+\/(\w+)/)?.[1];
    if (telegram === "sendPhoto") {
      const id = next();
      messages.set(id, {
        image: uploaded(body) ?? field(body, "photo") ?? "",
        caption: field(body, "caption") ?? "",
      });
      return {
        status: 200,
        body: { ok: true, result: { message_id: Number(id) } },
      };
    }
    if (telegram === "editMessageMedia") {
      const id = field(body, "message_id") ?? JSON.parse(body).message_id;
      const media = JSON.parse(field(body, "media") ?? "{}");
      messages.set(String(id), {
        image: uploaded(body) ?? media.media,
        caption: media.caption ?? "",
      });
      return { status: 200, body: { ok: true, result: true } };
    }
    if (telegram === "sendMessage") {
      messages.set(next(), { image: "", caption: field(body, "text") ?? "" });
      return { status: 200, body: { ok: true, result: { message_id: 99 } } };
    }
    return null;
  };

  const slackApi = ({ path, body }: Received): Refusal | null => {
    if (path === "/slack/conversations.open")
      return { status: 200, body: { ok: true, channel: { id: DM } } };
    if (path === "/slack/chat.postMessage" || path === "/slack/chat.update") {
      const id = field(body, "ts") ?? next();
      const blocks = JSON.parse(field(body, "blocks") ?? "[]");
      messages.set(id, {
        image: blocks[0]?.image_url ?? "",
        caption: field(body, "text") ?? "",
      });
      return { status: 200, body: { ok: true, ts: id, channel: DM } };
    }
    return null;
  };

  const discordApi = ({ path, body, method }: Received): Refusal | null => {
    if (path === `/discord/v10/users/${USER}`)
      return {
        status: 200,
        body: { id: USER, username: "u", discriminator: "0" },
      };
    if (path === "/discord/v10/users/@me/channels")
      return {
        status: 200,
        body: { id: DM, type: 1, recipients: [{ id: USER, username: "u" }] },
      };
    const discord = path.match(
      /^\/discord\/v10\/channels\/\d+\/messages\/?(\d*)$/,
    );
    if (!discord) return null;
    const id = method === "PATCH" ? (discord[1] ?? "") : next();
    const payload = JSON.parse(field(body, "payload_json") ?? body);
    const kept = messages.get(id);
    // Discord keeps the old image beside the new one unless the edit names what stays.
    const stays =
      kept && (payload.attachments ?? null) === null ? [kept.image] : [];
    messages.set(id, {
      image: [...stays, uploaded(body) ?? ""].filter(Boolean).join("+"),
      caption: payload.content,
    });
    return {
      status: 200,
      body: {
        id,
        channel_id: DM,
        content: payload.content,
        attachments: [],
        embeds: [],
        type: 0,
        author: { id: BOT, username: "gaia" },
      },
    };
  };

  const apply = (call: Received): Refusal =>
    telegramApi(call) ??
    slackApi(call) ??
    discordApi(call) ?? { status: 500, body: { unexpected: call.path } };

  beforeEach(async () => {
    received = [];
    messages = new Map();
    refuse = () => null;
    server = createServer(async (request, response) => {
      const path = (request.url ?? "").split("?")[0] ?? "";
      const image = path.match(/^\/shots\/(\d+)\.png$/);
      if (image) {
        response.writeHead(200, { "content-type": "image/png" });
        response.end(PNG(Number(image[1])));
        return;
      }
      const call = {
        method: request.method ?? "",
        path,
        body: await read(request),
      };
      received.push(call);
      const answer = refuse(call) ?? apply(call);
      response.writeHead(answer.status, { "content-type": "application/json" });
      response.end(JSON.stringify(answer.body));
    });
    await new Promise<void>((resolve) =>
      server.listen(0, "127.0.0.1", resolve),
    );
    base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
  });
  afterEach(async () => {
    server.closeAllConnections();
    await new Promise((resolve) => server.close(resolve));
  });

  const connect = {
    telegram: () => {
      const adapter = new TelegramAdapter();
      Object.assign(adapter, {
        bot: new Bot("1:t", { client: { apiRoot: base } }),
      });
      return adapter;
    },
    slack: () => {
      const adapter = new SlackAdapter();
      Object.assign(adapter, {
        app: {
          client: new WebClient("xoxb-t", { slackApiUrl: `${base}/slack/` }),
        },
      });
      return adapter;
    },
    discord: () => {
      const adapter = new DiscordAdapter();
      const client = new Client({
        intents: [GatewayIntentBits.DirectMessages],
        rest: { api: `${base}/discord` },
      });
      client.rest.setToken("t");
      // READY names the bot's own user; no gateway runs here.
      Object.assign(client, { user: { id: BOT } });
      Object.assign(adapter, { client });
      return adapter;
    },
  } satisfies Record<string, () => BaseBotAdapter>;
  type Platform = keyof typeof connect;

  const step = (n: number, goal = `Step ${n}`) => ({
    tool_name: "browser_task_data",
    data: {
      kind: "step",
      index: n,
      goal,
      url: `https://example.test/${n}`,
      screenshot: `${base}/shots/${n}.png`,
      frame_digest: `f${n}`,
    },
  });

  /** Follow a run of these steps, each its own frame, in the user's DM; return what the DM was told as text. */
  async function run(
    platform: Platform,
    cards: ReturnType<typeof step>[],
    channelId: string | null = null,
  ) {
    const adapter = connect[platform]();
    Object.assign(adapter, {
      gaia: new GaiaClient(base, "bot-key", "https://app.gaia.test"),
      analytics: { capture: vi.fn(), alias: vi.fn() },
    });
    const texts: string[] = [];
    const chat = {
      send: async (text: string) => {
        texts.push(text);
        return { id: "t", edit: async () => undefined };
      },
      startTyping: () => () => undefined,
    } as unknown as ConversationSurface;
    const surface = (
      adapter as unknown as {
        followSurface: (
          surface: ConversationSurface,
          platformUserId: string,
          channelId: string | null,
        ) => FollowSurface;
      }
    ).followSurface(chat, USER, channelId);
    const follower = new ConversationFollower(
      startAfter(0),
      { ...STREAMING_DEFAULTS[platform], editIntervalMs: 0 },
      surface,
      "c1",
    );
    const work = (upTo: number) => ({
      ...workItem("t1", 2, "running"),
      timeline: groupedTimeline(cards.slice(0, upTo)),
    });
    await feed(follower, [
      screenFrame([inbound("u1", 1, "11")]),
      insertFrame(work(0)),
      ...cards.map((_, at) => updateFrame(work(at + 1))),
    ]);
    follower.close();
    return { texts, follower };
  }

  it.each<[Platform, (n: number) => string]>([
    ["telegram", (n) => `${base}/shots/${n}.png`],
    ["slack", (n) => `${base}/shots/${n}.png`],
    ["discord", PNG],
  ])(
    "%s ends a ten-step run with one message, showing the last step",
    async (platform, image) => {
      const { texts } = await run(
        platform,
        Array.from({ length: 10 }, (_, at) => step(at + 1)),
      );

      expect([...messages.values()]).toEqual([
        { image: image(10), caption: "Step 10" },
      ]);
      expect(texts).toEqual([]);
      expect(
        received.filter(({ body }) => /Step(%20|\+| )\d/.test(body)),
      ).toHaveLength(10);
    },
  );

  it("telegram shows a run asked for in a group in the requester's own chat", async () => {
    // A step can show a signed-in page.
    await run("telegram", [step(1), step(2)], "-100777");

    expect(received.map(({ body }) => String(field(body, "chat_id")))).toEqual([
      USER,
      USER,
    ]);
  });

  const telegramRefusal = (status: number, description: string): Refusal => ({
    status,
    body: { ok: false, error_code: status, description },
  });

  it("telegram uploads the image, first and later, when it cannot fetch the URL", async () => {
    refuse = ({ body }) =>
      uploaded(body)
        ? null
        : telegramRefusal(400, "Bad Request: wrong HTTP URL specified");

    await run("telegram", [step(1), step(2), step(3)]);

    expect([...messages.values()]).toEqual([
      { image: PNG(3), caption: "Step 3" },
    ]);
  });

  it("telegram escapes a caption's markup, and falls back to plain text when it is refused", async () => {
    await run("telegram", [step(1), step(2, "Buy <b>2 & 3")]);
    expect(messages.get("1")?.caption).toBe("Buy &lt;b&gt;2 &amp; 3");

    messages.clear();
    refuse = ({ body }) =>
      body.includes("parse_mode")
        ? telegramRefusal(400, "Bad Request: can't parse entities")
        : null;
    await run("telegram", [step(1), step(2, "Buy <b>2 & 3")]);
    expect([...messages.values()].map((held) => held.caption)).toEqual([
      "Buy <b>2 & 3",
    ]);
  });

  it("telegram cuts a caption over its cap instead of losing the step", async () => {
    await run("telegram", [step(1), step(2, "x".repeat(3000))]);

    expect(messages.get("1")?.caption).toBe("x".repeat(1024));
  });

  it("telegram takes an unchanged photo as shown, with no upload", async () => {
    refuse = ({ path }) =>
      path.endsWith("editMessageMedia")
        ? telegramRefusal(400, "Bad Request: message is not modified: same")
        : null;

    await run("telegram", [step(1), step(2)]);

    expect(received.map(({ path }) => path.split("/").pop())).toEqual([
      "sendPhoto",
      "editMessageMedia",
    ]);
  });

  it("telegram posts nothing new when the user deleted the photo", async () => {
    refuse = ({ path }) =>
      path.endsWith("editMessageMedia")
        ? telegramRefusal(400, "Bad Request: message to edit not found")
        : null;

    const { texts, follower } = await run("telegram", [
      step(1),
      step(2),
      step(3),
    ]);

    expect(received.map(({ path }) => path.split("/").pop())).toEqual([
      "sendPhoto",
      "editMessageMedia",
      "editMessageMedia",
    ]);
    expect(texts).toEqual([]);
    expect(follower.deliveryFailed).toBe(false);
  });

  it("slack names the image and sends no empty section for a step with no caption", async () => {
    await run("slack", [step(1, "")]);

    const post = received.find(({ path }) => path.endsWith("postMessage"));
    expect(JSON.parse(field(post?.body ?? "", "blocks") ?? "")).toEqual([
      {
        type: "image",
        image_url: `${base}/shots/1.png`,
        alt_text: "Browser screenshot",
      },
    ]);
  });

  it("slack goes on when it cannot load the image, sending no text in its place", async () => {
    refuse = ({ path }) =>
      path.includes("/chat.")
        ? { status: 200, body: { ok: false, error: "invalid_blocks" } }
        : null;

    const { texts, follower } = await run("slack", [step(1), step(2)]);

    expect(messages.size).toBe(0);
    expect(texts).toEqual([]);
    expect(follower.deliveryFailed).toBe(false);
  });
});

describe("which platforms show a live photo", () => {
  const takesPhotos = (adapter: BaseBotAdapter) =>
    (adapter as unknown as { livePhotos?: LivePhotos }).livePhotos !==
    undefined;

  it.each([
    ["telegram", TelegramAdapter, true],
    ["slack", SlackAdapter, true],
    ["discord", DiscordAdapter, true],
    ["whatsapp", WhatsAppAdapter, false],
    ["imessage", ImessageAdapter, false],
  ] as const)("%s, and its simulator the same", (platform, Adapter, shows) => {
    const simulator = new HarnessAdapter(
      resolveEmulation(platform),
      new TranscriptRecorder(platform),
    );

    expect(takesPhotos(new Adapter())).toBe(shows);
    expect(takesPhotos(simulator)).toBe(shows);
  });
});

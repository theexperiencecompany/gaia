/**
 * `gaia-sim serve`: one bot for every user of a driven stack, told what each user
 * sends over a local HTTP control port.
 *
 * A test drives a whole conversation through it the way a person drives the real
 * bot: messages arrive one at a time, between other things the person does (a
 * live page, a Done), and everything the bot shows, the follower's step photos and
 * what GAIA sends on its own included, is recorded to the transcript as it
 * happens. One process for every user, like the real bot: it is the one process
 * that follows what the platform's bot owes.
 *
 *   POST /messages {platformUserId, text, channelId?}  202 once the message is posted
 *   POST /settle                                       200 once every followed
 *                                                      conversation is idle or parked
 *                                                      on approvals it asked
 */

import {
  createServer,
  type IncomingMessage,
  type Server,
  type ServerResponse,
} from "node:http";
import type { PlatformName } from "@gaia/shared/bots";
import type { HarnessAdapter } from "./adapter";
import { bootAdapter } from "./runner";
import { TranscriptRecorder } from "./transcript";

/** One message a user sends, as the control port takes it. */
interface ServedMessage {
  platformUserId: string;
  text: string;
  channelId?: string;
}

const HTTP_ACCEPTED = 202;
const HTTP_OK = 200;
const HTTP_BAD_REQUEST = 400;
const HTTP_NOT_FOUND = 404;
const HTTP_FAILED = 500;

// Plain text, never sniffed: a body can echo the request's own URL or a parse error.
const TEXT_HEADERS = {
  "Content-Type": "text/plain; charset=utf-8",
  "X-Content-Type-Options": "nosniff",
};

function reply(response: ServerResponse, status: number, body: string): void {
  response.writeHead(status, TEXT_HEADERS).end(body);
}

async function readJson(request: IncomingMessage): Promise<unknown> {
  const chunks: Buffer[] = [];
  for await (const chunk of request) chunks.push(chunk as Buffer);
  return JSON.parse(Buffer.concat(chunks).toString("utf8"));
}

function parseMessage(body: unknown): ServedMessage {
  if (typeof body !== "object" || body === null) {
    throw new TypeError("a message is a JSON object");
  }
  const { platformUserId, text, channelId } = body as Record<string, unknown>;
  if (typeof platformUserId !== "string" || typeof text !== "string") {
    throw new TypeError("a message needs a string platformUserId and text");
  }
  if (channelId !== undefined && typeof channelId !== "string") {
    throw new TypeError("channelId, when given, is a string");
  }
  return { platformUserId, text, channelId };
}

/** Answers one control request against the booted adapter. */
async function control(
  adapter: HarnessAdapter,
  request: IncomingMessage,
): Promise<{ status: number; body: string }> {
  if (request.method === "POST" && request.url === "/messages") {
    let message: ServedMessage;
    try {
      message = parseMessage(await readJson(request));
    } catch (error) {
      return { status: HTTP_BAD_REQUEST, body: String(error) };
    }
    await adapter.simulateMessage(message.platformUserId, message.text, {
      channelId: message.channelId,
    });
    return { status: HTTP_ACCEPTED, body: "" };
  }
  if (request.method === "POST" && request.url === "/settle") {
    await adapter.settleTurn();
    return { status: HTTP_OK, body: "" };
  }
  return {
    status: HTTP_NOT_FOUND,
    body: `no ${request.method} ${request.url}`,
  };
}

function listen(server: Server, port: number): Promise<void> {
  return new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(port, "127.0.0.1", () => resolve());
  });
}

/**
 * Boots the bot, serves the control port until SIGTERM or SIGINT, then shuts the
 * bot down. Every transcript event is appended to outPath as it is recorded.
 */
export async function serve(params: {
  apiUrl: string;
  emulate: PlatformName;
  controlPort: number;
  outPath: string;
  log: (line: string) => void;
}): Promise<void> {
  const { apiUrl, emulate, controlPort, outPath, log } = params;
  const transcript = new TranscriptRecorder(emulate, outPath);
  const adapter = await bootAdapter(emulate, apiUrl, transcript);
  const server = createServer((request, response) => {
    control(adapter, request).then(
      ({ status, body }) => reply(response, status, body),
      (error: unknown) => {
        log(
          `gaia-sim serve: ${request.method} ${request.url} failed: ${error}`,
        );
        reply(response, HTTP_FAILED, String(error));
      },
    );
  });
  try {
    await listen(server, controlPort);
    log(
      `gaia-sim serve: emulating ${emulate} against ${apiUrl}, control on ${controlPort}`,
    );
    await new Promise<void>((resolve) => {
      process.once("SIGTERM", () => resolve());
      process.once("SIGINT", () => resolve());
    });
  } finally {
    server.close();
    await adapter.shutdown("harness");
  }
}

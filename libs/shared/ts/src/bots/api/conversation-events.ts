/**
 * Reads the API's SSE streams as typed events: a conversation's (`GET
 * /conversations/{id}/events`) and the conversations a bot has to follow. One call is one connection: it ends when the server closes it
 * or goes quiet past the keepalive, and the caller reconnects after the log head
 * its copy of the screen reached.
 *
 * @module
 */
import type { Readable } from "node:stream";
import { StringDecoder } from "node:string_decoder";
import type { AxiosInstance } from "axios";
import type { BotToFollow } from "../../api/generated";
import { parseConversationEvent } from "../../conversation/frames";
import type { ConversationFrame } from "../../conversation/types";
import { wideLog } from "../utils/wide-events";

/** The server sends a keepalive every 15 s; three missed means the connection is dead. */
const EVENTS_INACTIVITY_MS = 45_000;

/** The `data:` payload of one SSE event; none for a comment such as the keepalive. */
function eventData(block: string): string[] {
  const lines = block
    .split("\n")
    .filter((line) => line.startsWith("data:"))
    .map((line) => line.slice("data:".length).trimStart());
  return lines.length > 0 ? [lines.join("\n")] : [];
}

/**
 * Cuts SSE text, fed chunk by chunk, into the `data:` payload of each complete event.
 *
 * Each chunk is scanned once: an unfinished event's chunks are held apart and joined
 * when its end arrives, so an event of any size costs time in proportion to its length.
 */
function sseDataSplitter(): (text: string) => string[] {
  let held: string[] = [];
  // A line ending the chunk stopped inside: its other half may open the next chunk.
  let carry = "";
  return (text) => {
    let rest = carry + text;
    const endsCr = rest.endsWith("\r");
    if (endsCr) rest = rest.slice(0, -1);
    rest = rest.replaceAll("\r\n", "\n");
    const data: string[] = [];
    let end = rest.indexOf("\n\n");
    while (end !== -1) {
      held.push(rest.slice(0, end));
      data.push(...eventData(held.join("")));
      held = [];
      rest = rest.slice(end + 2);
      end = rest.indexOf("\n\n");
    }
    const endsLf = rest.endsWith("\n");
    held.push(endsLf ? rest.slice(0, -1) : rest);
    carry = `${endsLf ? "\n" : ""}${endsCr ? "\r" : ""}`;
    return data;
  };
}

/** One connection to an SSE route: the payload of each event, until the server closes it or goes quiet. */
async function* readSse(
  client: AxiosInstance,
  path: string,
  options: {
    headers: Record<string, string>;
    params: Record<string, string | number | undefined>;
    signal: AbortSignal;
    onOpen?: () => void;
  },
): AsyncGenerator<string> {
  const response = await client.get(path, {
    responseType: "stream",
    signal: options.signal,
    headers: { Accept: "text/event-stream", ...options.headers },
    params: options.params,
  });
  options.onOpen?.();
  const stream = response.data as Readable;
  let quiet: ReturnType<typeof setTimeout> | null = null;
  const heard = (): void => {
    if (quiet) clearTimeout(quiet);
    quiet = setTimeout(() => stream.destroy(), EVENTS_INACTIVITY_MS);
  };
  heard();
  // A character's bytes may arrive in two chunks; the decoder holds the first until the second.
  const decoder = new StringDecoder("utf8");
  const split = sseDataSplitter();
  try {
    for await (const chunk of stream) {
      heard();
      yield* split(decoder.write(chunk));
    }
  } finally {
    if (quiet) clearTimeout(quiet);
    stream.destroy();
  }
}

/**
 * Yields every frame on one connection to the conversation's events stream. It opens
 * with the whole screen, or with what changed since log head after when the caller
 * still holds the screen through it.
 */
export async function* readConversationEvents(
  client: AxiosInstance,
  headers: Record<string, string>,
  conversationId: string,
  signal: AbortSignal,
  after: number | null,
): AsyncGenerator<ConversationFrame> {
  const path = `/api/v1/conversations/${encodeURIComponent(conversationId)}/events`;
  const params = { after: after ?? undefined };
  for await (const raw of readSse(client, path, { headers, params, signal })) {
    const parsed = parseConversationEvent(raw);
    if (!parsed.ok) {
      // A frame this build cannot read is skipped, never guessed at.
      wideLog.warning("conversation_event_unparsed", {
        kind: parsed.error.kind,
        issues:
          parsed.error.kind === "invalid_frame"
            ? parsed.error.issues.join("; ")
            : undefined,
      });
      continue;
    }
    yield parsed.frame;
  }
}

/** Yields each conversation the platform's bot has to follow, on one connection; onOpen runs once it is up. */
export async function* readConversationsToFollow(
  client: AxiosInstance,
  headers: Record<string, string>,
  platform: string,
  signal: AbortSignal,
  onOpen: () => void,
): AsyncGenerator<BotToFollow> {
  const path = "/api/v1/bot/conversations/to-follow";
  const options = { headers, params: { platform }, signal, onOpen };
  for await (const raw of readSse(client, path, options)) {
    yield JSON.parse(raw) as BotToFollow;
  }
}

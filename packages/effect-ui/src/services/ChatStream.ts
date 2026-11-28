import { type Cause, Effect, Queue, Stream } from "effect";

/**
 * The plain-text slice of the `/chat-stream` SSE contract.
 *
 * apps/web reads this stream through `@microsoft/fetch-event-source` and
 * `@shared/chat` (parseChatStreamEvent + applyStreamEvent). Neither is a
 * dependency of this package, and the transcript port only renders prose, so
 * this module implements the framing and the text-relevant events. A frame
 * type that is not modelled here is dropped silently — the tool, OpenUI,
 * attachment, voice and artifact frames the page does not render yet. The
 * route report lists those as gaps.
 */

export type ChatStreamEvent =
  | { readonly type: "delta"; readonly text: string }
  | { readonly type: "boundary"; readonly discarded: boolean }
  | { readonly type: "progress"; readonly text: string }
  // The comms answer is complete; the turn may still stream an executor tail.
  | { readonly type: "main_response_complete" }
  | { readonly type: "completed" }
  | { readonly type: "error"; readonly message: string }
  | { readonly type: "malformed"; readonly raw: string }
  | { readonly type: "keepalive" }
  | {
      readonly type: "initialized";
      readonly conversationId: string | null;
      readonly botMessageId: string | null;
    };

export interface ChatStreamHistoryEntry {
  readonly role: "user" | "assistant";
  readonly content: string;
}

interface ChatStreamRequest {
  /** The host's `/api/v1` base, without a trailing slash. */
  readonly apiBaseUrl: string;
  readonly conversationId: string;
  /** Stable per SEND; doubles as the user message id and dedup key. */
  readonly turnId: string;
  readonly message: string;
  readonly history: readonly ChatStreamHistoryEntry[];
}

const isObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/**
 * One SSE `data:` payload as the events this page understands.
 *
 * `[DONE]` is the sentinel for completion. A payload that is not JSON is
 * reported as malformed instead of being rendered as text, matching the React
 * parser. An error frame wins over any content the same payload carries, as it
 * does in `TurnSession`, so a failed turn cannot keep appending prose.
 */
export const parseChatStreamData = (
  data: string,
): readonly ChatStreamEvent[] => {
  if (data === "") return [];
  if (data === "[DONE]") return [{ type: "completed" }];

  let payload: unknown;
  try {
    payload = JSON.parse(data);
  } catch {
    return [{ type: "malformed", raw: data }];
  }

  if (!isObject(payload)) return [];
  if (payload.keepalive === true) return [{ type: "keepalive" }];

  if (typeof payload.error === "string" && payload.error.length > 0) {
    return [{ type: "error", message: payload.error }];
  }

  const events: ChatStreamEvent[] = [];

  if (payload.main_response_complete === true) {
    events.push({ type: "main_response_complete" });
  }

  if (typeof payload.response === "string" && payload.response.length > 0) {
    events.push({ type: "delta", text: payload.response });
  }

  if (isObject(payload.message_boundary)) {
    const discarded = payload.message_boundary.discarded;
    if (typeof discarded === "boolean") {
      events.push({ type: "boundary", discarded });
    }
  }

  const progress = payload.progress;
  if (typeof progress === "string" && progress.length > 0) {
    events.push({ type: "progress", text: progress });
  } else if (isObject(progress) && typeof progress.message === "string") {
    events.push({ type: "progress", text: progress.message });
  }

  const conversationId = payload.conversation_id;
  const botMessageId = payload.bot_message_id;
  if (typeof conversationId === "string" || typeof botMessageId === "string") {
    events.push({
      type: "initialized",
      conversationId:
        typeof conversationId === "string" ? conversationId : null,
      botMessageId: typeof botMessageId === "string" ? botMessageId : null,
    });
  }

  return events;
};

/**
 * The `data:` payload of one SSE event block, or `undefined` for a block that
 * carries only comments/keepalives. Multiple `data:` lines join with a newline,
 * as the SSE spec says; this backend sends one.
 */
export const sseDataOf = (block: string): string | undefined => {
  const lines = block.split(/\r?\n/);
  const data: string[] = [];
  for (const line of lines) {
    if (!line.startsWith("data:")) continue;
    data.push(line.slice(5).replace(/^ /, ""));
  }
  return data.length > 0 ? data.join("\n") : undefined;
};

interface SseFramer {
  /** Complete event blocks in the chunk so far; partial blocks are retained. */
  push(chunk: string): readonly string[];
  /** The trailing block at end of stream, if it has content. */
  flush(): readonly string[];
}

/** Splits a decoded SSE byte stream into whole event blocks. */
export const createSseFramer = (): SseFramer => {
  let buffer = "";
  const separator = /\r?\n\r?\n/;

  const drain = (final: boolean): readonly string[] => {
    const blocks: string[] = [];
    let match = separator.exec(buffer);
    while (match !== null) {
      blocks.push(buffer.slice(0, match.index));
      buffer = buffer.slice(match.index + match[0].length);
      match = separator.exec(buffer);
    }
    if (final && buffer.trim().length > 0) {
      blocks.push(buffer);
      buffer = "";
    }
    return blocks;
  };

  return {
    push: (chunk) => {
      buffer += chunk;
      return drain(false);
    },
    flush: () => drain(true),
  };
};

const errorMessage = (cause: unknown): string => {
  if (cause instanceof Error) return cause.message;
  return String(cause);
};

const bodyOf = (request: ChatStreamRequest): string =>
  JSON.stringify({
    conversation_id: request.conversationId,
    turn_id: request.turnId,
    message: request.message,
    fileIds: [],
    fileData: [],
    selectedTool: null,
    toolCategory: null,
    selectedWorkflow: null,
    selectedCalendarEvent: null,
    replyToMessage: null,
    is_onboarding_demo: false,
    is_retry: false,
    use_default_models: true,
    comms_model: null,
    executor_model: null,
    messages: request.history.slice(-30),
  });

type FetchOutcome =
  | { readonly response: Response }
  | { readonly failure: string };

const readFailure = (cause: unknown, aborted: boolean): string =>
  aborted
    ? "The response was stopped."
    : `Could not reach the chat stream: ${errorMessage(cause)}`;

type StreamQueue = Queue.Queue<ChatStreamEvent, Cause.Done>;

const offer = (queue: StreamQueue, event: ChatStreamEvent): void => {
  Queue.offerUnsafe(queue, event);
};

const offerError = (queue: StreamQueue, message: string): void => {
  offer(queue, { type: "error", message });
};

type FrameOutcome = "done" | "error" | "main_response_complete" | undefined;

/**
 * One event block as messages. Reports a frame that ends the stream (the done
 * sentinel or an error), or the comms answer finishing while an executor tail
 * may still follow.
 */
const consumeFrame = (queue: StreamQueue, block: string): FrameOutcome => {
  const data = sseDataOf(block);
  if (data === undefined) return undefined;

  let outcome: FrameOutcome;
  for (const event of parseChatStreamData(data)) {
    offer(queue, event);
    if (event.type === "completed") return "done";
    if (event.type === "error") return "error";
    if (event.type === "main_response_complete") {
      outcome = "main_response_complete";
    }
  }
  return outcome;
};

/** Feeds whole blocks in order, stopping once one ends the stream. */
const consumeFrames = (
  queue: StreamQueue,
  blocks: readonly string[],
): FrameOutcome => {
  let outcome: FrameOutcome;
  for (const block of blocks) {
    const next = consumeFrame(queue, block);
    if (next === "done" || next === "error") return next;
    if (next !== undefined) outcome = next;
  }
  return outcome;
};

type ChunkStep =
  | { readonly failure: string }
  | { readonly done: true }
  | { readonly done: false; readonly value: Uint8Array };

const readChunk = (
  reader: ReadableStreamDefaultReader<Uint8Array>,
  controller: AbortController,
): Effect.Effect<ChunkStep> =>
  Effect.tryPromise({
    try: () => reader.read(),
    catch: (cause) => readFailure(cause, controller.signal.aborted),
  }).pipe(
    Effect.map(
      (result): ChunkStep =>
        result.done ? { done: true } : { done: false, value: result.value },
    ),
    Effect.catch((failure) => Effect.succeed<ChunkStep>({ failure })),
  );

/** Ends the read at end of stream: truncation is a failure unless the comms
 *  answer already completed, which matches TurnSession's close(sawDone ||
 *  sawMainResponseComplete). */
const finishStream = (
  queue: StreamQueue,
  framer: SseFramer,
  controller: AbortController,
  mainResponseComplete: boolean,
): void => {
  const outcome = consumeFrames(queue, framer.flush());
  const complete =
    outcome === "done" ||
    outcome === "error" ||
    outcome === "main_response_complete" ||
    mainResponseComplete;
  if (!complete && !controller.signal.aborted) {
    offerError(queue, "The response ended before it finished.");
  }
};

/** Decodes and pumps the SSE body until the sentinel, an error, or end of stream. */
const pumpBody = (
  queue: StreamQueue,
  response: Response,
  controller: AbortController,
): Effect.Effect<void> =>
  Effect.gen(function* () {
    const reader = response.body?.getReader();
    if (reader === undefined) {
      offerError(queue, "The chat stream returned no body.");
      return;
    }

    const decoder = new TextDecoder();
    const framer = createSseFramer();
    let streamEnded = false;
    let mainResponseComplete = false;

    while (!streamEnded) {
      const step = yield* readChunk(reader, controller);

      if ("failure" in step) {
        if (!controller.signal.aborted) offerError(queue, step.failure);
        return;
      }

      if (step.done) {
        finishStream(queue, framer, controller, mainResponseComplete);
        return;
      }

      const outcome = consumeFrames(
        queue,
        framer.push(decoder.decode(step.value, { stream: true })),
      );
      if (outcome === "main_response_complete") mainResponseComplete = true;
      streamEnded = outcome === "done" || outcome === "error";
    }
  });

const fetchResponse = (
  request: ChatStreamRequest,
  controller: AbortController,
): Effect.Effect<FetchOutcome> =>
  Effect.tryPromise({
    try: (): Promise<Response> =>
      fetch(`${request.apiBaseUrl.replace(/\/$/, "")}/chat-stream`, {
        method: "POST",
        credentials: "include",
        headers: {
          "content-type": "application/json",
          accept: "text/event-stream",
        },
        body: bodyOf(request),
        signal: controller.signal,
      }),
    catch: (cause) => readFailure(cause, controller.signal.aborted),
  }).pipe(
    Effect.map((response): FetchOutcome => ({ response })),
    Effect.catch((failure) => Effect.succeed<FetchOutcome>({ failure })),
  );

const responseBodyText = (response: Response): Effect.Effect<string> =>
  Effect.tryPromise({
    try: () => response.text(),
    catch: () => "",
  }).pipe(Effect.orElseSucceed(() => ""));

/**
 * POST `/chat-stream` and report the plain-text events it streams.
 *
 * Built on `Stream.callback` so the fetch is scoped: interrupting the Command
 * closes the Scope, aborts the request (which stops server-side generation for
 * this POST), and ends the event stream without a stray failure message.
 */
export const openChatStream = (
  request: ChatStreamRequest,
): Stream.Stream<ChatStreamEvent> =>
  Stream.callback<ChatStreamEvent>((queue) =>
    Effect.gen(function* () {
      const controller = new AbortController();
      yield* Effect.acquireRelease(Effect.succeed(controller), () =>
        Effect.sync(() => controller.abort()),
      );

      const outcome = yield* fetchResponse(request, controller);
      if ("failure" in outcome) {
        if (!controller.signal.aborted) offerError(queue, outcome.failure);
        return;
      }

      const response = outcome.response;
      if (!response.ok) {
        if (!controller.signal.aborted) {
          const body = yield* responseBodyText(response);
          offerError(
            queue,
            body.trim().length > 0
              ? body
              : `Unexpected chat-stream response (${response.status})`,
          );
        }
        return;
      }

      yield* pumpBody(queue, response, controller);
    }).pipe(
      // Ends once on every path; the runtime closes the queue when the Scope
      // closes anyway, but an explicit end stops a reader parked on `take`.
      Effect.ensuring(Effect.sync(() => Queue.endUnsafe(queue))),
    ),
  );

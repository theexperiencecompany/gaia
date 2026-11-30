import { Command, Query, UiSchema } from "@effect/ui";
import { Effect, Schema, Stream } from "effect";
import { AsyncResult } from "effect/reactivity";
import { Api, ApiError } from "../../services/Api";
import {
  type ChatStreamEvent,
  type ChatStreamHistoryEntry,
  openChatStream,
} from "../../services/ChatStream";

/**
 * The conversation page's data layer: the stored-message schema, the query,
 * the streaming turn Command, and the pure folds that move one assistant turn
 * through its stream. Kept apart from the markup so each file stays under the
 * size gate and the transcript helpers can be tested without a view.
 */

export const ConversationPageProps = Schema.Struct({
  id: Schema.String,
  /** The host's `/api/v1` base; `/chat-stream` is posted directly. */
  apiBaseUrl: Schema.String,
});

/** One stored message, narrowed to the fields the plain-text transcript reads. */
export const ConversationApiMessage = Schema.Struct({
  type: Schema.String,
  response: Schema.optional(Schema.NullOr(Schema.String)),
  message_id: Schema.optional(Schema.NullOr(Schema.String)),
  date: Schema.optional(Schema.NullOr(Schema.String)),
  error: Schema.optional(Schema.NullOr(Schema.String)),
  kind: Schema.optional(Schema.NullOr(Schema.String)),
  tool_data: Schema.optional(
    Schema.NullOr(
      Schema.Array(
        Schema.Struct({
          tool_name: Schema.optional(Schema.NullOr(Schema.String)),
          tool_category: Schema.optional(Schema.NullOr(Schema.String)),
        }),
      ),
    ),
  ),
});

/** GET /conversations/{id}. */
export const ConversationResponse = Schema.Struct({
  conversation_id: Schema.optional(Schema.NullOr(Schema.String)),
  description: Schema.optional(Schema.NullOr(Schema.String)),
  messages: Schema.optional(
    Schema.NullOr(Schema.Array(ConversationApiMessage)),
  ),
  is_system_generated: Schema.optional(Schema.NullOr(Schema.Boolean)),
  system_purpose: Schema.optional(Schema.NullOr(Schema.String)),
});

export type ConversationResponse = typeof ConversationResponse.Type;

export class GetConversation extends Query.Service<GetConversation>()(
  "Chat/GetConversation",
  {
    args: { id: Schema.String },
    success: ConversationResponse,
    error: ApiError,
    staleTime: "30 seconds",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return (args: {
        readonly id: string;
      }): Effect.Effect<ConversationResponse, ApiError> =>
        api.request(
          `/conversations/${encodeURIComponent(args.id)}`,
          { method: "GET" },
          ConversationResponse,
        );
    }),
  );
}

/** One rendered bubble: a stored row or a local optimistic turn. */
export const ChatTurn = Schema.Struct({
  id: Schema.String,
  role: Schema.Literals(["user", "bot"]),
  text: Schema.String,
  date: Schema.optional(Schema.NullOr(Schema.String)),
  /** The turn's stream is open; actions stay suppressed. */
  loading: Schema.Boolean,
  /** The loading indicator is showing for this turn. */
  thinking: Schema.Boolean,
  error: Schema.optional(Schema.NullOr(Schema.String)),
  /** Where the current bubble starts: a discarded boundary cuts back to it. */
  streamStart: Schema.Number,
  breakPending: Schema.Boolean,
  /** Stored tool results: shown as a labelled plain-text gap, not a card. */
  tools: Schema.optional(Schema.Array(Schema.String)),
});

export type ChatTurn = typeof ChatTurn.Type;

/** One starter-prompt chip; the empty-transcript landing renders these. */
export const LandingSuggestion = Schema.Struct({
  prompt: Schema.String,
  icon: Schema.String,
});

export const LandingIntegration = Schema.Struct({
  id: Schema.String,
  name: Schema.String,
});

export const ConversationModel = Schema.Struct({
  input: Schema.String,
  /** Optimistic turns for this session; the server rows stay in the query. */
  pending: Schema.Array(ChatTurn),
  loadingText: Schema.String,
  /** The empty-transcript landing, identical to `/c` (React swaps layouts). */
  name: Schema.String,
  profession: Schema.String,
  greeting: Schema.String,
  suggestions: Schema.Array(LandingSuggestion),
  integrations: Schema.Array(LandingIntegration),
  visibleIcons: Schema.Number,
});

export type ConversationModel = typeof ConversationModel.Type;

export const ConversationMessage = UiSchema.TaggedEnum({
  NothingChanged: {},
  SyncedUser: { name: Schema.String, profession: Schema.String },
  SyncedIntegrations: {
    integrations: Schema.Array(LandingIntegration),
  },
  FittedIcons: { count: Schema.Number },
  UpdatedInput: { text: Schema.String },
  PressedSubmit: {},
  PressedStop: {},
  PressedSuggestion: { prompt: Schema.String },
  PressedExploreUseCases: {},
  PressedAddContext: {},
  PressedTools: {},
  PressedVoiceMode: {},
  StreamDelta: { turnId: Schema.String, text: Schema.String },
  StreamBoundary: { turnId: Schema.String, discarded: Schema.Boolean },
  StreamProgress: { turnId: Schema.String, text: Schema.String },
  StreamMainResponseComplete: { turnId: Schema.String },
  StreamCompleted: { turnId: Schema.String },
  StreamFailed: { turnId: Schema.String, message: Schema.String },
});

export const ChatHistoryEntry = Schema.Struct({
  role: Schema.Literals(["user", "assistant"]),
  content: Schema.String,
});

/**
 * One assistant turn. The stream emits its own message per frame; the runtime
 * feeds each into `update`, so the Model sees deltas as they arrive.
 * `mode: "switch"` is not set: a send while a turn streams is a steer, which
 * the backend folds into the live run, and both streams must keep writing.
 */
export class SendTurn extends Command.Service<SendTurn>()("Chat/SendTurn", {
  args: {
    apiBaseUrl: Schema.String,
    conversationId: Schema.String,
    turnId: Schema.String,
    text: Schema.String,
    history: Schema.Array(ChatHistoryEntry),
  },
  success: ConversationMessage,
  stream: true,
}) {
  static readonly layer = this.toLayer(
    Effect.succeed(
      (args: {
        readonly apiBaseUrl: string;
        readonly conversationId: string;
        readonly turnId: string;
        readonly text: string;
        readonly history: readonly ChatStreamHistoryEntry[];
      }) =>
        openChatStream({
          apiBaseUrl: args.apiBaseUrl,
          conversationId: args.conversationId,
          turnId: args.turnId,
          message: args.text,
          history: args.history,
        }).pipe(
          Stream.flatMap((event) =>
            Stream.fromIterable(streamMessages(args.turnId, event)),
          ),
        ),
    ),
  );
}

const streamMessages = (
  turnId: string,
  event: ChatStreamEvent,
): readonly (typeof ConversationMessage.Type)[] => {
  switch (event.type) {
    case "delta":
      return [ConversationMessage.StreamDelta({ turnId, text: event.text })];
    case "boundary":
      return [
        ConversationMessage.StreamBoundary({
          turnId,
          discarded: event.discarded,
        }),
      ];
    case "progress":
      return [ConversationMessage.StreamProgress({ turnId, text: event.text })];
    case "main_response_complete":
      return [ConversationMessage.StreamMainResponseComplete({ turnId })];
    case "completed":
      return [ConversationMessage.StreamCompleted({ turnId })];
    case "error":
      return [
        ConversationMessage.StreamFailed({ turnId, message: event.message }),
      ];
    case "malformed":
      return [
        ConversationMessage.StreamFailed({
          turnId,
          message: "Received a malformed response from the server",
        }),
      ];
    case "keepalive":
    case "initialized":
      return [];
  }
};

// ---------------------------------------------------------------------------
// Model helpers
// ---------------------------------------------------------------------------

export const MESSAGE_BREAK_TOKEN = "<NEW_MESSAGE_BREAK>";

/** `splitMessageByBreaks` from libs/shared/ts/src/utils/openui-parser.ts. */
export const splitMessageByBreaks = (content: string): readonly string[] => {
  if (content.trim() === "") return [];
  if (!content.includes(MESSAGE_BREAK_TOKEN)) return [content];
  return content
    .split(MESSAGE_BREAK_TOKEN)
    .map((part) => part.trim())
    .filter((part) => part.length > 0);
};

export const DEFAULT_LOADING_TEXT = "GAIA is thinking...";

export const newTurnId = (): string =>
  typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID()
    : `turn-${Date.now()}-${Math.random().toString(16).slice(2)}`;

/**
 * The stored transcript as bubbles. `filterEmptyMessagePairs` drops a bot
 * response with nothing to show; emoji acks are folded onto the user message
 * by React and are dropped here, as is the email-processing bot text.
 */
export const messagesFromApi = (
  conversation: ConversationResponse,
): readonly ChatTurn[] => {
  const emailProcessing =
    conversation.is_system_generated === true &&
    conversation.system_purpose === "email_processing";
  const turns: ChatTurn[] = [];

  (conversation.messages ?? []).forEach((message, index) => {
    if (message.type !== "user" && message.type !== "bot") return;
    if (message.type === "bot" && emailProcessing) return;
    if (message.type === "bot" && message.kind === "emoji_ack") return;

    const text = message.response ?? "";
    if (text.trim() === "" && !message.error) return;

    turns.push({
      id: message.message_id ?? `api-${index}`,
      role: message.type,
      text,
      date: message.date ?? null,
      loading: false,
      thinking: false,
      error: message.error ?? null,
      streamStart: text.length,
      breakPending: false,
      tools: (message.tool_data ?? [])
        .map((entry) => entry.tool_name ?? "")
        .filter((name) => name.length > 0),
    });
  });

  return turns;
};

export const historyOf = (
  conversation: AsyncResult.AsyncResult<ConversationResponse, ApiError>,
  pending: readonly ChatTurn[],
): readonly ChatStreamHistoryEntry[] => {
  const stored = AsyncResult.match(conversation, {
    onInitial: (): readonly ChatTurn[] => [],
    onFailure: (): readonly ChatTurn[] => [],
    onSuccess: ({ value }): readonly ChatTurn[] => messagesFromApi(value),
  });

  return [...stored, ...pending]
    .filter((turn) => turn.text.trim().length > 0)
    .map(
      (turn): ChatStreamHistoryEntry => ({
        role: turn.role === "user" ? "user" : "assistant",
        content: turn.text,
      }),
    );
};

export const isStreaming = (model: ConversationModel): boolean =>
  model.pending.some((turn) => turn.role === "bot" && turn.loading);

const findTurn = (
  model: ConversationModel,
  turnId: string,
): ChatTurn | undefined =>
  model.pending.find((turn) => turn.id === turnId && turn.role === "bot");

const replaceTurn = (
  model: ConversationModel,
  turnId: string,
  update: (turn: ChatTurn) => ChatTurn,
): ConversationModel => ({
  ...model,
  pending: model.pending.map((turn) =>
    turn.id === turnId && turn.role === "bot" ? update(turn) : turn,
  ),
});

export const applyDelta = (
  model: ConversationModel,
  turnId: string,
  chunk: string,
): ConversationModel => {
  const turn = findTurn(model, turnId);
  if (!turn?.loading) return model;

  const separator =
    turn.breakPending && turn.text.length > 0 ? MESSAGE_BREAK_TOKEN : "";
  const streamStart = turn.breakPending
    ? turn.text.length + separator.length
    : turn.streamStart;

  return replaceTurn(model, turnId, (current) => ({
    ...current,
    text: current.text + separator + chunk,
    streamStart,
    breakPending: false,
  }));
};

export const applyBoundary = (
  model: ConversationModel,
  turnId: string,
  discarded: boolean,
): ConversationModel => {
  const turn = findTurn(model, turnId);
  if (!turn?.loading) return model;

  if (discarded) {
    return replaceTurn(model, turnId, (current) => ({
      ...current,
      text: current.text.slice(0, current.streamStart),
    }));
  }

  return replaceTurn(model, turnId, (current) => ({
    ...current,
    streamStart: current.text.length,
    breakPending: current.text.length > current.streamStart,
  }));
};

export const applyProgress = (
  model: ConversationModel,
  turnId: string,
  text: string,
): ConversationModel => {
  const turn = findTurn(model, turnId);
  if (!turn?.loading) return model;
  return { ...model, loadingText: text };
};

export const applyMainResponseComplete = (
  model: ConversationModel,
  turnId: string,
): ConversationModel => {
  const turn = findTurn(model, turnId);
  if (!turn?.loading) return model;
  return {
    ...model,
    loadingText: "",
    pending: model.pending.map((current) =>
      current.id === turnId && current.role === "bot"
        ? { ...current, thinking: false }
        : current,
    ),
  };
};

export const applyCompleted = (
  model: ConversationModel,
  turnId: string,
): ConversationModel => {
  const turn = findTurn(model, turnId);
  if (!turn?.loading) return model;

  const next = replaceTurn(model, turnId, (current) => ({
    ...current,
    loading: false,
    thinking: false,
  }));
  return isStreaming(next) ? next : { ...next, loadingText: "" };
};

export const applyFailed = (
  model: ConversationModel,
  turnId: string,
  message: string,
): ConversationModel => {
  const turn = findTurn(model, turnId);
  if (!turn?.loading) return model;

  const next = replaceTurn(model, turnId, (current) => ({
    ...current,
    loading: false,
    thinking: false,
    error: message,
  }));
  // TurnSession.fail gives the prompt back so it can be retried.
  const userTurn = model.pending.find(
    (turn) => turn.id === `${turnId}:user` && turn.role === "user",
  );
  return {
    ...next,
    input: userTurn?.text ?? next.input,
    loadingText: isStreaming(next) ? next.loadingText : "",
  };
};

export const stopAll = (model: ConversationModel): ConversationModel => ({
  ...model,
  loadingText: "",
  pending: model.pending.map((turn) =>
    turn.role === "bot" && turn.loading
      ? { ...turn, loading: false, thinking: false }
      : turn,
  ),
});

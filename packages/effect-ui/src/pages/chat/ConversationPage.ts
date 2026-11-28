import { Command, Component, type View } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { AsyncResult } from "effect/reactivity";
import { ChatComposer } from "./ChatPage";
import {
  BotBubble,
  hasBotInDirection,
  LoadingIndicator,
  rendersAsBot,
  UserBubble,
} from "./conversationBubbles";
import {
  applyBoundary,
  applyCompleted,
  applyDelta,
  applyFailed,
  applyMainResponseComplete,
  applyProgress,
  type ChatTurn,
  ConversationMessage,
  ConversationModel,
  ConversationPageProps,
  DEFAULT_LOADING_TEXT,
  GetConversation,
  historyOf,
  isStreaming,
  messagesFromApi,
  newTurnId,
  RefreshConversation,
  SendTurn,
  stopAll,
} from "./conversationData";
import { ScrollToEnd } from "./conversationScroll";

/**
 * `/c/[id]`, ported from
 * apps/web/src/features/chat/components/interface/ChatPage.tsx and its
 * transcript stack: layouts/ChatWithMessages.tsx, sections/ChatSection.tsx,
 * ChatRenderer.tsx (the plain-text path), bubbles/user/ChatBubbleUser.tsx,
 * bubbles/bot/ChatBubbleBot.tsx + TextBubble (markdown parts only),
 * interface/MarkdownRenderer.tsx, interface/LoadingIndicator.tsx and the
 * composer (Composer.tsx, ComposerInput.tsx, SendStopButton.tsx).
 *
 * The server transcript comes from GET /conversations/{id}; the React page
 * reads the same rows out of IndexedDB. A send POSTs /chat-stream and folds
 * the SSE text frames into a local optimistic turn. The data layer is in
 * conversationData.ts and the bubble markup in conversationBubbles.ts.
 *
 * Not ported, each an explicit gap: OpenUI generative cards, tool cards and
 * the unified tool thread, attachments and file previews, image bubbles,
 * memory/thinking/todo sections, follow-up actions, message actions
 * (copy/reply/pin/feedback/retry), emoji reaction acks, voice mode, artifacts,
 * the per-message hover choreography, stream resume after reload, steering
 * queueing across turns, and the tool/executor SSE frames.
 */

type ConversationH = H<typeof ConversationMessage.Type>;

// The failed-response Retry is HeroUI Button size="sm" variant="flat"; the
// transcript's Try Again uses the same theme string as WorkflowDetailPage.
const BUTTON_FLAT_SMALL =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 gap-2 [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none data-[hover=true]:hover:opacity-hover px-3 min-w-16 h-8 text-tiny rounded-small bg-default/40 text-default-700";

type ConversationChild = View.Input<typeof ConversationMessage.Type, never>;
type ConversationContent = View.Content<typeof ConversationMessage.Type, never>;

// Transcript
// ---------------------------------------------------------------------------

const Transcript = (
  h: ConversationH,
  model: ConversationModel,
  stored: readonly ChatTurn[],
): readonly ConversationContent[] => {
  const turns = [...stored, ...model.pending];
  const busy = isStreaming(model);

  let lastRenderedIndex = -1;
  for (let index = turns.length - 1; index >= 0; index--) {
    const turn = turns[index];
    if (turn?.role === "bot") {
      if (rendersAsBot(turn)) {
        lastRenderedIndex = index;
        break;
      }
      continue;
    }
    lastRenderedIndex = index;
    break;
  }

  const children: ConversationContent[] = [];
  turns.forEach((turn, index) => {
    if (turn.role === "user") {
      children.push(
        h.div
          .key(turn.id)
          .attr("data-slot", "message-scroller-item")
          .class("min-w-0 shrink-0")
          .children(UserBubble(h, turn)),
      );
      return;
    }

    const groupedWithNext = hasBotInDirection(turns, index, 1);
    const groupedWithPrev = hasBotInDirection(turns, index, -1);
    const suppressForBusy = index === lastRenderedIndex && busy;

    children.push(
      h.div
        .key(turn.id)
        .attr("data-slot", "message-scroller-item")
        .class("min-w-0 shrink-0")
        .children(
          BotBubble(h, turn, {
            showAvatar: !groupedWithNext,
            groupedWithNext,
            groupedWithPrev,
            suppressForBusy,
          }),
        ),
    );
  });

  if (model.pending.some((turn) => turn.thinking)) {
    children.push(LoadingIndicator(h, model.loadingText));
  }

  return children;
};

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

const PAGE_ROOT = "flex h-full min-h-0 flex-col";
const SCROLLER_ROOT =
  "group/message-scroller relative flex size-full min-h-0 flex-col overflow-hidden min-h-0 flex-1";
const SCROLLER_VIEWPORT =
  "size-full min-h-0 min-w-0 overflow-y-auto overscroll-contain";
const SCROLLER_CONTENT = "flex h-max min-h-full flex-col";
const CONVERSATION_HISTORY =
  "conversation_history mx-auto w-full max-w-(--breakpoint-lg) p-2 sm:p-4";

const Composer = (h: ConversationH, model: ConversationModel) =>
  ChatComposer(h, {
    input: model.input,
    streaming: isStreaming(model),
    onUpdate: (text) => ConversationMessage.UpdatedInput({ text }),
    onSubmit: () => ConversationMessage.PressedSubmit(),
    onStop: () => ConversationMessage.PressedStop(),
    onAddContext: () => ConversationMessage.PressedAddContext(),
    onTools: () => ConversationMessage.PressedTools(),
    onVoice: () => ConversationMessage.PressedVoiceMode(),
  });

const PageFrame = (
  h: ConversationH,
  model: ConversationModel,
  content: ConversationChild,
  busy: boolean,
) =>
  h.div.class(PAGE_ROOT).children(
    h.div.class(PAGE_ROOT).children(
      h.div
        .attr("data-slot", "message-scroller")
        .attr("aria-busy", busy ? "true" : "false")
        .class(SCROLLER_ROOT)
        .children(
          h.div
            .attr("data-slot", "message-scroller-viewport")
            .class(SCROLLER_VIEWPORT)
            .onMount(ScrollToEnd())
            .children(
              h.div
                .attr("data-slot", "message-scroller-content")
                .class(SCROLLER_CONTENT)
                .children(h.div.class(CONVERSATION_HISTORY).children(content)),
            ),
        ),
      h.div.class("shrink-0 pb-2").children(Composer(h, model)),
    ),
  );

const TryAgainButton = (h: ConversationH) =>
  h.button
    .attr("type", "button")
    .attr("tabindex", "0")
    .attr("data-react-aria-pressable", "true")
    .class(BUTTON_FLAT_SMALL)
    .on("click", ConversationMessage.PressedTryAgain())
    .children("Try Again");

const LoadError = (h: ConversationH) =>
  h.div
    .class("flex flex-col items-center justify-center space-y-4 py-1")
    .children(
      h.p.class("text-foreground-400").children("Failed to load conversation"),
      TryAgainButton(h),
    );

const NotFound = (h: ConversationH) =>
  h.div
    .class("flex flex-col items-center justify-center space-y-4 py-1")
    .children(
      h.p.class("text-foreground-400").children("Conversation not found"),
      h.a
        .attr("role", "button")
        .attr("tabindex", "0")
        .attr("data-react-aria-pressable", "true")
        .attr("href", "/c")
        .attr("aria-label", "Start a new chat")
        .class(BUTTON_FLAT_SMALL)
        .children("Start a new chat"),
    );

const ConversationPageDef = Html.component({
  name: "ConversationPage",
  props: ConversationPageProps,
  model: ConversationModel,
  message: ConversationMessage,
  queries: {
    conversation: {
      query: GetConversation,
      args: ($) => ({ id: $.props.id }),
    },
  },
});

export const ConversationPageNoDeps = ConversationPageDef.make({
  init: (): ConversationModel => ({
    input: "",
    pending: [],
    loadingText: "",
  }),

  update: {
    UpdatedInput: ($, { text }) => $.evolve({ input: text }),

    PressedSubmit: ($) => {
      const text = $.model.input.trim();
      if (text === "") return $.model;

      const turnId = newTurnId();
      const now = Date.now();
      const history = historyOf($.queries.conversation, $.model.pending);

      return $.evolve({
        input: "",
        loadingText: DEFAULT_LOADING_TEXT,
        pending: [
          ...$.model.pending,
          {
            id: `${turnId}:user`,
            role: "user" as const,
            text,
            date: new Date(now).toISOString(),
            loading: false,
            thinking: false,
            error: null,
            streamStart: text.length,
            breakPending: false,
          },
          {
            id: turnId,
            role: "bot" as const,
            text: "",
            date: new Date(now + 1).toISOString(),
            loading: true,
            thinking: true,
            error: null,
            streamStart: 0,
            breakPending: false,
          },
        ],
      }).run(
        SendTurn.make({
          apiBaseUrl: $.props.apiBaseUrl,
          conversationId: $.props.id,
          turnId,
          text,
          history: [...history],
        }),
      );
    },

    PressedStop: ($) =>
      isStreaming($.model)
        ? $.evolve(stopAll($.model)).run(Command.interrupt(SendTurn))
        : $.model,

    PressedAddContext: ($) => $.model,
    PressedTools: ($) => $.model,
    PressedVoiceMode: ($) => $.model,
    PressedTryAgain: ($) => $.run(RefreshConversation.make()),

    StreamDelta: ($, { turnId, text }) =>
      $.evolve(applyDelta($.model, turnId, text)),

    StreamBoundary: ($, { turnId, discarded }) =>
      $.evolve(applyBoundary($.model, turnId, discarded)),

    StreamProgress: ($, { turnId, text }) =>
      $.evolve(applyProgress($.model, turnId, text)),

    StreamMainResponseComplete: ($, { turnId }) =>
      $.evolve(applyMainResponseComplete($.model, turnId)),

    StreamCompleted: ($, { turnId }) =>
      $.evolve(applyCompleted($.model, turnId)),

    StreamFailed: ($, { turnId, message }) =>
      $.evolve(applyFailed($.model, turnId, message)),
  },

  view: (h, model) =>
    AsyncResult.matchWithError(h.queries.conversation, {
      onInitial: () => PageFrame(h, model, [], true),
      onError: (error) =>
        PageFrame(
          h,
          model,
          error._tag === "ApiError" && error.status === 404
            ? NotFound(h)
            : LoadError(h),
          false,
        ),
      onDefect: () => PageFrame(h, model, LoadError(h), false),
      onSuccess: ({ value }) =>
        PageFrame(
          h,
          model,
          Transcript(h, model, messagesFromApi(value)),
          isStreaming(model),
        ),
    }),
});

export const ConversationPage = ConversationPageNoDeps.pipe(
  Component.provide([
    GetConversation.layer,
    RefreshConversation.layer,
    SendTurn.layer,
  ]),
);

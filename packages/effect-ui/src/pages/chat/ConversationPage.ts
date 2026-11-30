import { Command, Component, type View } from "@effect/ui";
import { Html, HtmlCommand } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { AsyncResult } from "effect/reactivity";
import {
  ChatComposer,
  ComposerTextarea,
  GetChatUser,
  NewChatBody,
  suggestionsFor,
} from "./ChatPage";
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
  SendTurn,
  stopAll,
} from "./conversationData";
import { ScrollToEnd } from "./conversationScroll";
import { greetingNow } from "./greeting";
import { GetChatIntegrations, integrationsFromResult } from "./integrations";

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
 * Not ported, each an explicit gap: the OpenUI generative-card renderer, the
 * tool-card registry and unified tool thread, attachments and file previews,
 * image bubbles, memory/thinking/todo sections, follow-up actions, message
 * actions (copy/reply/pin/feedback/retry), emoji reaction acks, voice mode,
 * artifacts, the per-message hover choreography, stream resume after reload,
 * steering queueing across turns, and the tool/executor SSE frames. OpenUI
 * blocks and stored tool results render as labelled plain-text gaps in
 * conversationBubbles.ts, never as fake cards.
 */

type ConversationH = H<typeof ConversationMessage.Type>;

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
    user: {
      query: GetChatUser,
      args: () => ({}),
      onChange: (result) =>
        AsyncResult.match(result, {
          onInitial: () => ConversationMessage.NothingChanged(),
          onFailure: () => ConversationMessage.NothingChanged(),
          onSuccess: ({ value }) =>
            ConversationMessage.SyncedUser({
              name: value.name ?? "",
              profession: value.onboarding?.preferences?.profession ?? "",
            }),
        }),
    },
    integrations: {
      query: GetChatIntegrations,
      args: () => ({}),
      onChange: (result) => {
        const integrations = integrationsFromResult(result);
        return integrations.length === 0
          ? ConversationMessage.NothingChanged()
          : ConversationMessage.SyncedIntegrations({ integrations });
      },
    },
  },
});

/**
 * React's conversation route is the empty-chat layout until the stored
 * transcript has a message, so a loading, empty, or missing conversation
 * paints the same greeting/suggestions/pill as `/c`.
 */
const Landing = (h: ConversationH, model: ConversationModel) =>
  h.div.class(PAGE_ROOT).children(
    NewChatBody(
      h,
      {
        greeting: model.greeting,
        suggestions: model.suggestions,
        integrations: model.integrations,
        visibleIcons: model.visibleIcons,
        input: model.input,
      },
      {
        onUpdate: (text) => ConversationMessage.UpdatedInput({ text }),
        onSubmit: () => ConversationMessage.PressedSubmit(),
        onStop: () => ConversationMessage.PressedStop(),
        onAddContext: () => ConversationMessage.PressedAddContext(),
        onTools: () => ConversationMessage.PressedTools(),
        onVoice: () => ConversationMessage.PressedVoiceMode(),
        onPickSuggestion: (prompt) =>
          ConversationMessage.PressedSuggestion({ prompt }),
        onExplore: () => ConversationMessage.PressedExploreUseCases(),
        onFitIcons: (count) => ConversationMessage.FittedIcons({ count }),
      },
    ),
  );

export const ConversationPageNoDeps = ConversationPageDef.make({
  init: (): ConversationModel => ({
    input: "",
    pending: [],
    loadingText: "",
    name: "",
    profession: "",
    greeting: greetingNow(),
    suggestions: suggestionsFor(""),
    integrations: [],
    visibleIcons: 0,
  }),

  update: {
    NothingChanged: ($) => $.model,

    SyncedUser: ($, { name, profession }) =>
      name === $.model.name && profession === $.model.profession
        ? $.model
        : $.evolve({
            name,
            profession,
            greeting: greetingNow(name === "" ? undefined : name),
            suggestions:
              profession === $.model.profession
                ? $.model.suggestions
                : suggestionsFor(profession),
          }),

    SyncedIntegrations: ($, { integrations }) =>
      $.evolve({ integrations, visibleIcons: integrations.length }),

    FittedIcons: ($, { count }) =>
      count === $.model.visibleIcons
        ? $.model
        : $.evolve({ visibleIcons: count }),

    UpdatedInput: ($, { text }) => $.evolve({ input: text }),

    // Appends the prompt to the draft and hands focus back, as `/c` does.
    PressedSuggestion: ($, { prompt }) =>
      $.evolve({
        input: $.model.input === "" ? prompt : `${$.model.input} ${prompt}`,
      }).run(HtmlCommand.focus(ComposerTextarea, () => Component.noop)),

    PressedExploreUseCases: ($) => $.model,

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

  view: (h, model) => {
    const landing = () => Landing(h, model);

    return AsyncResult.matchWithError(h.queries.conversation, {
      onInitial: landing,
      onError: landing,
      onDefect: landing,
      onSuccess: ({ value }) => {
        const stored = messagesFromApi(value);
        return stored.length === 0 && model.pending.length === 0
          ? landing()
          : PageFrame(
              h,
              model,
              Transcript(h, model, stored),
              isStreaming(model),
            );
      },
    });
  },
});

export const ConversationPage = ConversationPageNoDeps.pipe(
  Component.provide([
    GetConversation.layer,
    GetChatUser.layer,
    GetChatIntegrations.layer,
    SendTurn.layer,
  ]),
);

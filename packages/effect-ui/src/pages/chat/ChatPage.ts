import {
  Command,
  Component,
  Mount,
  Query,
  UiSchema,
  type View,
} from "@effect/ui";
import { Html, HtmlCommand } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Effect, Schema } from "effect";
import { AsyncResult } from "effect/reactivity";
import { Api, ApiError } from "../../services/Api";
import { fixtureRandom } from "./fixture";
import { greetingNow } from "./greeting";
import { GLYPHS } from "./icons";
import {
  GetChatIntegrations,
  IntegrationsBanner,
  integrationsFromResult,
} from "./integrations";
import { pickStarterPrompts, type StarterPrompt } from "./starterPrompts";

/**
 * The `/c` chat landing, ported 1:1 from
 * apps/web/src/features/chat/components/interface/ChatPage.tsx,
 * layouts/NewChatLayout.tsx, sections/NewChatSection.tsx,
 * sections/ChatSuggestions.tsx, StarterText.tsx, the composer
 * (Composer.tsx, ComposerInput.tsx, ComposerToolbar.tsx, ComposerLeft.tsx,
 * ComposerRight.tsx, SendStopButton.tsx) and composer/IntegrationsBanner.tsx.
 *
 * `/c` renders no conversation (`useActiveConversation("")` clears the active
 * id), so the landing is the empty state. The transcript, streamed messages
 * and tool cards belong to `/c/[id]`. Attachments, the slash command dropdown,
 * the paywall notice, the setup checklist banner, the use-case grid, voice
 * mode, and the founder letter are not ported; the route report lists what
 * each gap costs.
 *
 * The greeting and starter prompts are cosmetic randomness. `fixture.ts` pins
 * both through `sessionStorage`, which is how the visual harness makes React
 * and this port pick the same values; normal renders use the browser clock and
 * `Math.random`.
 */

/** `/user/me`, narrowed to the two fields the landing renders. */
export const ChatUser = Schema.Struct({
  name: Schema.optional(Schema.NullOr(Schema.String)),
  onboarding: Schema.optional(
    Schema.NullOr(
      Schema.Struct({
        preferences: Schema.Struct({
          profession: Schema.optional(Schema.NullOr(Schema.String)),
        }),
      }),
    ),
  ),
});

export type ChatUser = typeof ChatUser.Type;

export class GetChatUser extends Query.Service<GetChatUser>()(
  "Chat/GetChatUser",
  {
    success: ChatUser,
    error: ApiError,
    staleTime: "1 minute",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () => api.request("/user/me", { method: "GET" }, ChatUser);
    }),
  );
}

export const ChatSuggestion = Schema.Struct({
  prompt: Schema.String,
  icon: Schema.String,
});

export type ChatSuggestion = typeof ChatSuggestion.Type;

const ChatModel = Schema.Struct({
  name: Schema.String,
  profession: Schema.String,
  greeting: Schema.String,
  suggestions: Schema.Array(ChatSuggestion),
  /** The catalog shown in the integrations pill; empty hides the pill. */
  integrations: Schema.Array(
    Schema.Struct({ id: Schema.String, name: Schema.String }),
  ),
  /** How many of them fit the strip; measured after paint. */
  visibleIcons: Schema.Number,
  input: Schema.String,
});

export type ChatModel = typeof ChatModel.Type;

export const ChatMessage = UiSchema.TaggedEnum({
  NothingChanged: {},
  SyncedUser: { name: Schema.String, profession: Schema.String },
  SyncedIntegrations: {
    integrations: Schema.Array(
      Schema.Struct({ id: Schema.String, name: Schema.String }),
    ),
  },
  FittedIcons: { count: Schema.Number },
  UpdatedInput: { text: Schema.String },
  PressedSuggestion: { prompt: Schema.String },
  PressedSubmit: {},
  SubmittedPrompt: { text: Schema.String },
  PressedAddContext: {},
  PressedTools: {},
  PressedVoiceMode: {},
  PressedExploreUseCases: {},
});

/**
 * The landing's submit seam. React navigates to `/c/{newConversationId}` and
 * sends there; this page has no conversation id to send to, so the Command
 * reports the text and nothing else. The conversation page owns the real
 * `SendTurn`.
 */
export class SubmitPrompt extends Command.Service<SubmitPrompt>()(
  "Chat/SubmitPrompt",
  {
    args: { text: Schema.String },
    success: ChatMessage,
  },
) {
  static readonly layer = this.toLayer(({ text }) =>
    Effect.succeed(ChatMessage.SubmittedPrompt({ text })),
  );
}

const suggestionOf = (prompt: StarterPrompt): ChatSuggestion => ({
  prompt: prompt.prompt,
  icon: prompt.icon,
});

export const suggestionsFor = (profession: string): readonly ChatSuggestion[] =>
  pickStarterPrompts(profession, fixtureRandom()).map(suggestionOf);

/** HeroUI's `autoFocus` on the composer textarea. */
export const FocusComposer = Mount.make(
  "Chat/FocusComposer",
  {},
  (node: HTMLTextAreaElement) =>
    Effect.sync(() => node.focus()).pipe(Effect.as(Component.noop)),
);

export const ComposerTextarea = Html.ref("Chat.ComposerTextarea", "textarea");

/** `HtmlCommand.focus`'s result is unused; it must still send nothing. */
const silent = () => Component.noop;

// ---------------------------------------------------------------------------
// Exact classes
// ---------------------------------------------------------------------------
//
// The HeroUI strings are the output of `@heroui/theme` for the props each
// React call site passes, merged with the caller's className the way
// tailwind-merge does it. `data-[hover=true]:` becomes `hover:` where the
// browser host has no HeroUI hover state to set.

const TEXTAREA_BASE = "group flex flex-col data-[hidden=true]:hidden w-full";

// Textarea size="lg", minRows={1}, maxRows={13}, no label, plus the composer's
// classNames.inputWrapper. `!h-auto` lets the textarea (field-sizing) set the
// height; min-h-12 keeps the resting box at 48px.
const TEXTAREA_WRAPPER =
  "relative w-full inline-flex tap-highlight-transparent flex-row items-center gap-3 bg-default-100 group-data-[focus=true]:bg-default-100 h-12 min-h-12 rounded-large !h-auto transition-background motion-reduce:transition-none !duration-150 outline-solid outline-transparent group-data-[focus-visible=true]:z-10 group-data-[focus-visible=true]:ring-2 group-data-[focus-visible=true]:ring-offset-background py-2 px-3 hover:bg-zinc-800 group-data-[focus-visible=true]:ring-offset-0 shadow-none group-data-[focus-visible=true]:ring-transparent";

const TEXTAREA_INNER =
  "inline-flex w-full h-full box-border group-data-[has-label=true]:items-start items-center";

const TEXTAREA_INPUT =
  "w-full bg-transparent !outline-solid placeholder:text-foreground-500 focus-visible:outline-solid outline-transparent data-[has-start-content=true]:ps-1.5 data-[has-end-content=true]:pe-1.5 data-[type=color]:rounded-none file:cursor-pointer file:bg-transparent file:border-0 autofill:bg-transparent bg-clip-text dark:autofill:[-webkit-text-fill-color:hsl(var(--heroui-foreground))] [&::-ms-reveal]:hidden text-medium resize-none data-[hide-scroll=true]:scrollbar-hide group-data-[has-value=true]:text-default-foreground transition-height !duration-100 motion-reduce:transition-none font-light focus-visible:border-0! focus-visible:border-transparent! pe-0 field-sizing-content max-h-[calc(13*1.5rem)] overflow-y-auto";

// Button radius="full" variant="flat" className="font-medium text-zinc-300".
const EXPLORE_BUTTON =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-4 min-w-20 h-10 text-small gap-2 rounded-full [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-default/40 data-[hover=true]:opacity-hover font-medium text-zinc-300";

// Button fullWidth variant="light" size="sm" with ChatSuggestions' className.
const SUGGESTION_BUTTON =
  "z-0 group relative inline-flex items-center box-border appearance-none select-none whitespace-nowrap subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 min-w-16 w-full [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-transparent data-[hover=true]:bg-default/40 h-10 justify-start gap-3 rounded-xl px-3 text-sm font-normal text-zinc-400 hover:text-zinc-100";

// shadcn Button size="icon" (variant default) merged with ComposerLeft's own
// classes. Radix's trigger adds only data attributes, not classes.
const ADD_CONTEXT_BUTTON =
  "inline-flex items-center active:scale-95 transition-all! duration-300 justify-center gap-2 whitespace-nowrap text-sm font-medium transition-all disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg:not([class*='size-'])]:size-4 shrink-0 [&_svg]:shrink-0 outline-none focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px] aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40 aria-invalid:border-destructive text-primary-foreground shadow-xs size-9 group relative h-9 w-9 rounded-full border-none bg-zinc-700 p-0 hover:bg-zinc-600/90 cursor-pointer";

const TOOLS_BUTTON =
  "active:scale-95 transition-all! duration-300 gap-2 whitespace-nowrap text-sm font-medium transition-all disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg:not([class*='size-'])]:size-4 shrink-0 [&_svg]:shrink-0 outline-none focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px] aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40 aria-invalid:border-destructive shadow-xs size-9 group relative flex h-9 w-9 items-center justify-center rounded-full border-none bg-zinc-700 fill-zinc-400 p-0 text-zinc-400 hover:bg-zinc-600/90 cursor-pointer";

// Button color="default" radius="full" isIconOnly for Voice Mode.
const VOICE_BUTTON =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 text-small gap-2 rounded-full px-0 !gap-0 transition-transform-colors-opacity motion-reduce:transition-none bg-default text-default-foreground data-[hover=true]:opacity-hover h-9 min-h-9 w-9 max-w-9 min-w-9";

// SendStopButton's className, in each of the two resting modes (empty /
// typed content). While a turn streams it becomes Stop/Queue; not ported.
const SEND_BUTTON_BASE =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 text-small gap-2 rounded-full px-0 !gap-0 motion-reduce:transition-none data-[hover=true]:opacity-hover transition-all duration-300 h-9 min-h-9 w-9 max-w-9 min-w-9";

const SEND_BUTTON_EMPTY = `${SEND_BUTTON_BASE} bg-default text-zinc-500`;
const SEND_BUTTON_READY = `${SEND_BUTTON_BASE} bg-primary text-black`;

// ---------------------------------------------------------------------------
// Icons
// ---------------------------------------------------------------------------

const icon = <Msg>(h: H<Msg>, name: string, size: number, className?: string) =>
  h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", String(size))
    .attr("height", String(size))
    .attr("viewBox", "0 0 24 24")
    .attr("fill", "currentColor")
    .attr("stroke", "none")
    .attr("stroke-width", "0")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .class(className)
    .children(
      (GLYPHS[name] ?? GLYPHS.Tools ?? { paths: [] }).paths.map((path) =>
        h.path
          .attr("d", path.d)
          .attr("fill", "currentColor")
          .attr("fill-rule", path.fillRule),
      ),
    );

/** apps/web/src/components/shared/icons.tsx: the flat Explore chevron. */
const ChevronUp = <Msg>(h: H<Msg>) =>
  h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", "24")
    .attr("height", "24")
    .attr("viewBox", "0 0 24 24")
    .attr("fill", "none")
    .attr("stroke", "currentColor")
    .attr("stroke-width", "2")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .children(h.path.attr("d", "m18 15-6-6-6 6"));

// ---------------------------------------------------------------------------
// Composer
// ---------------------------------------------------------------------------

/**
 * The composer is shared by `/c` and `/c/[id]`. It keeps the landing page's
 * markup byte-identical while letting the conversation page bind its own
 * messages and switch the send button to Stop while a turn streams.
 */
interface ChatComposerOptions<Msg> {
  readonly input: string;
  readonly streaming: boolean;
  readonly banner?: View.Content<Msg, never> | null;
  readonly onUpdate: (text: string) => Msg;
  readonly onSubmit: () => Msg;
  readonly onStop: () => Msg;
  readonly onAddContext: () => Msg;
  readonly onTools: () => Msg;
  readonly onVoice: () => Msg;
}

// SendStopButton in stop mode: HeroUI color="default" (bg-default
// text-default-foreground) with the caller's text-zinc-300 and rounded shape.
const SEND_BUTTON_STOP = `${SEND_BUTTON_BASE} bg-default text-zinc-300 cursor-pointer`;

const SendButton = <Msg>(h: H<Msg>, options: ChatComposerOptions<Msg>) => {
  const hasContent = options.input.trim() !== "";
  const showStop = options.streaming && !hasContent;

  if (showStop) {
    return h.button
      .attr("type", "button")
      .attr("aria-label", "Stop generation")
      .class(SEND_BUTTON_STOP)
      .on("click", options.onStop())
      .children(
        h.span.class("flex items-center gap-1.5").children(icon(h, "Stop", 20)),
      );
  }

  return h.button
    .attr("type", "submit")
    .attr("aria-label", "Send message")
    .class(hasContent ? SEND_BUTTON_READY : SEND_BUTTON_EMPTY)
    .disabled(!hasContent)
    .on("click", options.onSubmit())
    .children(
      h.span
        .class("flex items-center gap-1.5")
        .children(icon(h, "ArrowUp02", 24)),
    );
};

const ComposerToolbar = <Msg>(h: H<Msg>, options: ChatComposerOptions<Msg>) =>
  h.div.class("flex items-center justify-between px-2 pt-1").children(
    h.div.class("flex items-center justify-start gap-2").children(
      h.div.class("flex items-center gap-2").children(
        // Radix DropdownMenuTrigger around the shadcn Button.
        h.button
          .attr("type", "button")
          .attr("data-slot", "button")
          .attr("aria-label", "Add context")
          .attr("aria-haspopup", "menu")
          .attr("aria-expanded", "false")
          .attr("data-state", "closed")
          .class(ADD_CONTEXT_BUTTON)
          .on("click", options.onAddContext())
          .children(
            icon(h, "PlusSign", 24, "min-h-[23px] min-w-[23px] text-zinc-400!"),
            h.span
              .attr("aria-hidden", "true")
              .class(
                "absolute -top-0 -right-0 h-2 w-2 rounded-full bg-primary transition opacity-0",
              ),
          ),
        h.button
          .attr("type", "button")
          .attr("data-slot", "button")
          .attr("aria-label", "Tools")
          .class(TOOLS_BUTTON)
          .on("click", options.onTools())
          .children(icon(h, "Tools", 30, "min-h-[23px] min-w-[23px]")),
      ),
    ),
    h.div.class("flex items-center gap-2").children(
      h.div.class("ml-2 flex items-center gap-2").children(
        h.button
          .attr("type", "button")
          .attr("aria-label", "Voice Mode")
          .class(VOICE_BUTTON)
          .on("click", options.onVoice())
          .children(icon(h, "AudioWave01", 24, "text-zinc-400")),
        SendButton(h, options),
      ),
    ),
  );

const ComposerInput = <Msg>(h: H<Msg>, options: ChatComposerOptions<Msg>) =>
  h.form.on("submit", options.onSubmit()).children(
    h.div.class(TEXTAREA_BASE).children(
      h.div
        .class(TEXTAREA_WRAPPER)
        .attr("data-has-multiple-rows", "false")
        .children(
          h.div.class(TEXTAREA_INNER).children(
            h.textarea
              .ref(ComposerTextarea)
              .attr(
                "placeholder",
                "What can I do for you today? (Type '/' for tools)",
              )
              .attr(
                "aria-label",
                "What can I do for you today? (Type '/' for tools)",
              )
              .attr("rows", "1")
              .attr("data-hide-scroll", "true")
              .class(TEXTAREA_INPUT)
              .value(options.input)
              .on("input", ({ value }) => options.onUpdate(value))
              .on(
                "keydown",
                ({ key, shift, composing }) =>
                  key === "Enter" && !shift && !composing
                    ? options.onSubmit()
                    : undefined,
                { preventDefault: true },
              )
              .onMount(FocusComposer()),
          ),
        ),
    ),
  );

export const ChatComposer = <Msg>(
  h: H<Msg>,
  options: ChatComposerOptions<Msg>,
) =>
  h.div
    .class(
      "searchbar_container relative flex w-full flex-col justify-center pb-1",
    )
    .children(
      h.div
        .class(
          "searchbar relative transition-[height] z-2 rounded-3xl bg-zinc-800 px-1 pt-1 pb-2",
        )
        .children(
          // Integrations pill, only on the landing and only once the catalog
          // lands. It is absolute against the searchbar, as React renders it.
          options.banner ?? null,
          // The integrations pill, indicators and FilePreview render nothing
          // when the composer is empty.
          h.div.class("relative z-10"),
          ComposerInput(h, options),
          ComposerToolbar(h, options),
        ),
      h.input
        .attr("type", "file")
        .attr("multiple", "")
        .attr("accept", ALLOWED_FILE_TYPES.join(","))
        .class("hidden"),
    );

/**
 * The empty-chat landing: greeting, composer with the integrations pill,
 * suggestions and the use-case button. `/c` and `/c/[id]` both render it:
 * React switches the conversation route to this layout whenever the stored
 * transcript is empty, still loading, or missing.
 */
export interface ChatLandingModel {
  readonly greeting: string;
  readonly suggestions: readonly ChatSuggestion[];
  readonly integrations: readonly {
    readonly id: string;
    readonly name: string;
  }[];
  readonly visibleIcons: number;
  readonly input: string;
}

export interface ChatLandingHandlers<Msg> {
  readonly onUpdate: (text: string) => Msg;
  readonly onSubmit: () => Msg;
  readonly onStop: () => Msg;
  readonly onAddContext: () => Msg;
  readonly onTools: () => Msg;
  readonly onVoice: () => Msg;
  readonly onPickSuggestion: (prompt: string) => Msg;
  readonly onExplore: () => Msg;
  readonly onFitIcons: (count: number) => Msg;
}

const Composer = <Msg>(
  h: H<Msg>,
  model: ChatLandingModel,
  handlers: ChatLandingHandlers<Msg>,
) =>
  ChatComposer(h, {
    input: model.input,
    streaming: false,
    banner: IntegrationsBanner(
      h,
      model.integrations,
      model.visibleIcons,
      handlers.onFitIcons,
    ),
    onUpdate: handlers.onUpdate,
    onSubmit: handlers.onSubmit,
    onStop: handlers.onStop,
    onAddContext: handlers.onAddContext,
    onTools: handlers.onTools,
    onVoice: handlers.onVoice,
  });

/**
 * apps/web/src/features/chat/constants/files.ts, so the hidden picker's
 * `accept` attribute is byte-identical to the React composer's.
 */
const ALLOWED_FILE_TYPES = [
  "image/jpeg",
  "image/png",
  "image/gif",
  "image/webp",
  "image/bmp",
  "application/pdf",
  "text/plain",
  "text/markdown",
  "text/csv",
  "text/rtf",
  "application/json",
  "application/epub+zip",
  "application/vnd.oasis.opendocument.text",
  "application/vnd.oasis.opendocument.spreadsheet",
  "application/vnd.oasis.opendocument.presentation",
  "application/msword",
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  "application/vnd.openxmlformats-officedocument.presentationml.presentation",
];

// ---------------------------------------------------------------------------
// New chat
// ---------------------------------------------------------------------------

const StarterText = <Msg>(h: H<Msg>, greeting: string) =>
  h.div
    .class(
      "inline-flex flex-wrap items-center justify-center text-center font-medium",
    )
    .children(
      h.div.class("flex flex-col items-center").children(
        h.div.class("flex items-center gap-5 text-4xl").children(
          // next/image renders the same <img>; the static file is served
          // by the Next host, so the source is the public path.
          h.img
            .attr("alt", "GAIA Logo")
            .attr("src", "/images/logos/logo.webp")
            .attr("width", "40")
            .attr("height", "40")
            .class("hidden sm:block")
            .style({ color: "transparent" }),
          h.span.class("transition-opacity duration-300").children(greeting),
        ),
      ),
    );

const ChatSuggestions = <Msg>(
  h: H<Msg>,
  suggestions: readonly ChatSuggestion[],
  onPick: (prompt: string) => Msg,
) =>
  h.section
    .attr("aria-label", "Suggested tasks")
    .class("mt-8 w-full max-w-lg")
    .children(
      h.div.class("flex flex-col gap-1").children(
        suggestions.map((suggestion) =>
          h.div.key(suggestion.prompt).children(
            h.button
              .attr("type", "button")
              .class(SUGGESTION_BUTTON)
              .on("click", onPick(suggestion.prompt))
              .children(
                icon(h, suggestion.icon, 18, "shrink-0 text-zinc-500"),
                suggestion.prompt,
              ),
          ),
        ),
      ),
    );

const ExploreUseCases = <Msg>(h: H<Msg>, onPress: () => Msg) =>
  h.button
    .attr("type", "button")
    .class(EXPLORE_BUTTON)
    .on("click", onPress())
    .children("Explore Use Cases", ChevronUp(h));

export const NewChatBody = <Msg>(
  h: H<Msg>,
  model: ChatLandingModel,
  handlers: ChatLandingHandlers<Msg>,
) =>
  h.div.class("h-full space-y-20 overflow-y-auto").children(
    h.div.class("flex w-full flex-col items-center gap-10 px-4 pb-10").children(
      // NewChatSection. SetupChecklistBanner (admin + unfinished setup) and
      // PaywallNotice (non-paid subscriber) render nothing in the resting
      // page this port matches.
      h.div
        .class(
          "relative flex w-full snap-start flex-col items-center px-4 scrollbar-default",
        )
        .children(
          h.div
            .class(
              "flex w-full max-w-7xl flex-col items-center justify-center pt-[12vh] sm:pt-[25vh]",
            )
            .children(
              h.div
                .class("flex flex-col items-center gap-2")
                .children(StarterText(h, model.greeting)),
              h.div
                .class("mt-12 w-full max-w-7xl")
                .children(Composer(h, model, handlers)),
              model.suggestions.length > 0
                ? ChatSuggestions(
                    h,
                    model.suggestions,
                    handlers.onPickSuggestion,
                  )
                : null,
            ),
        ),
      ExploreUseCases(h, handlers.onExplore),
    ),
  );

const ChatPageDef = Html.component({
  name: "ChatPage",
  model: ChatModel,
  message: ChatMessage,
  queries: {
    user: {
      query: GetChatUser,
      args: () => ({}),
      onChange: (result) =>
        AsyncResult.match(result, {
          onInitial: () => ChatMessage.NothingChanged(),
          onFailure: () => ChatMessage.NothingChanged(),
          onSuccess: ({ value }) =>
            ChatMessage.SyncedUser({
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
          ? ChatMessage.NothingChanged()
          : ChatMessage.SyncedIntegrations({ integrations });
      },
    },
  },
});

export const ChatPageNoDeps = ChatPageDef.make({
  init: () => ({
    name: "",
    profession: "",
    greeting: greetingNow(),
    suggestions: suggestionsFor(""),
    integrations: [],
    visibleIcons: 0,
    input: "",
  }),

  update: {
    NothingChanged: ($) => $.model,

    // React recomputes the greeting when the name lands (`useMemo` on
    // `user.name`) and repicks the suggestions when the profession changes
    // (`useEffect` on `profession`).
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

    // The icon strip starts with every icon visible, as React's useState(total)
    // does, and the mount's first measurement corrects it.
    SyncedIntegrations: ($, { integrations }) =>
      $.evolve({ integrations, visibleIcons: integrations.length }),

    FittedIcons: ($, { count }) =>
      count === $.model.visibleIcons
        ? $.model
        : $.evolve({ visibleIcons: count }),

    UpdatedInput: ($, { text }) => $.evolve({ input: text }),

    // ChatSuggestions appends the chosen prompt to the draft, with a space
    // when the composer already holds text, and hands focus back to the
    // textarea so Enter sends it.
    PressedSuggestion: ($, { prompt }) =>
      $.evolve({
        input: $.model.input === "" ? prompt : `${$.model.input} ${prompt}`,
      }).run(HtmlCommand.focus(ComposerTextarea, silent)),

    PressedSubmit: ($) =>
      $.model.input.trim() === ""
        ? $.model
        : $.run(SubmitPrompt.make({ text: $.model.input })),

    SubmittedPrompt: ($) => $.model,

    // The composer's menus, voice mode, and the use-case grid are not ported.
    // Each affordance still reports its press so the seam is explicit.
    PressedAddContext: ($) => $.model,
    PressedTools: ($) => $.model,
    PressedVoiceMode: ($) => $.model,
    PressedExploreUseCases: ($) => $.model,
  },

  view: (h, model) =>
    h.div.class("flex h-full min-h-0 flex-col").children(
      NewChatBody(h, model, {
        onUpdate: (text) => ChatMessage.UpdatedInput({ text }),
        onSubmit: () => ChatMessage.PressedSubmit(),
        onStop: () => ChatMessage.NothingChanged(),
        onAddContext: () => ChatMessage.PressedAddContext(),
        onTools: () => ChatMessage.PressedTools(),
        onVoice: () => ChatMessage.PressedVoiceMode(),
        onPickSuggestion: (prompt) => ChatMessage.PressedSuggestion({ prompt }),
        onExplore: () => ChatMessage.PressedExploreUseCases(),
        onFitIcons: (count) => ChatMessage.FittedIcons({ count }),
      }),
    ),
});

export const ChatPage = ChatPageNoDeps.pipe(
  Component.provide([
    GetChatUser.layer,
    GetChatIntegrations.layer,
    SubmitPrompt.layer,
  ]),
);

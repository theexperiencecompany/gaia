import type { View } from "@effect/ui";
import { UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";

/**
 * `/bots`, ported 1:1 from
 * `apps/web/src/features/bots/components/BotsPage.tsx` and `BotsGuide.tsx`,
 * plus the `FAQAccordion.tsx` they share with the rest of the marketing site.
 *
 * The React page builds its cards from `useBotCards()`: GAIA Cloud's five bots
 * on a hosted deployment, or the instance's own bots on a self-hosted one,
 * where each link comes from `GET /setup/status`. The route resolves that list
 * and hands it over, so both branches paint one list. On a self-hosted build
 * the preview stops at React's first paint: the cards show the command that
 * adds each bot and never upgrade to a link once `/setup/status` lands. The
 * route report lists it.
 *
 * The gaps, all in the route report:
 * - Copying a setup command is painted, not wired (`Snippet`'s copy button).
 * - The card and icon hover transitions exist in the class list only.
 *
 * `next/image` is replaced by plain `<img>` at the same `src`, `width`,
 * `height` and class, and `next/link` by the `<a href>` it renders.
 */

const BotAction = Schema.Struct({
  label: Schema.String,
  href: Schema.String,
  external: Schema.optionalKey(Schema.Boolean),
});

const BotCard = Schema.Struct({
  id: Schema.String,
  icon: Schema.String,
  name: Schema.String,
  description: Schema.String,
  reach: Schema.String,
  primaryAction: Schema.optionalKey(BotAction),
  secondaryAction: Schema.optionalKey(BotAction),
  setupCommand: Schema.optionalKey(Schema.String),
});

export type BotCard = typeof BotCard.Type;

const CommandGroup = Schema.Struct({
  commands: Schema.Array(Schema.String),
  description: Schema.String,
});

const FaqItem = Schema.Struct({
  question: Schema.String,
  answer: Schema.String,
});

const BotsProps = Schema.Struct({
  bots: Schema.Array(BotCard),
  commandGroups: Schema.Array(CommandGroup),
  faqs: Schema.Array(FaqItem),
  /** `!isSelfhostWeb()`: hosted GAIA adds the GAIA Pro sentence. */
  hosted: Schema.Boolean,
});

export type BotsProps = typeof BotsProps.Type;

// ---------------------------------------------------------------------------
// Model
// ---------------------------------------------------------------------------

const BotsModel = Schema.Struct({
  openQuestion: Schema.NullOr(Schema.String),
});

export type BotsModel = typeof BotsModel.Type;

export const BotsMessage = UiSchema.TaggedEnum({
  PressedQuestion: { question: Schema.String },
});

type BotsH = H<typeof BotsMessage.Type>;

type BotsContent = View.Content<typeof BotsMessage.Type, never>;

// ---------------------------------------------------------------------------
// HeroUI classes
// ---------------------------------------------------------------------------

const BUTTON_BASE =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-4 min-w-20 h-10 text-small gap-2 rounded-medium [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none";
// `button({ color: "primary" })` and the card's `w-full @min-[22rem]:w-auto`.
const BUTTON_PRIMARY =
  `${BUTTON_BASE} bg-primary text-primary-foreground data-[hover=true]:opacity-hover w-full @min-[22rem]:w-auto`;
// `button({ variant: "flat" })`, the same call-site width classes.
const BUTTON_FLAT =
  `${BUTTON_BASE} bg-default/40 text-default-700 data-[hover=true]:opacity-hover w-full @min-[22rem]:w-auto`;

// `snippet({ variant: "flat", size: "sm", className: "w-full bg-zinc-800 text-zinc-200" })`
// with `hideSymbol`: the pre, its content, the copy button and its two icons.
const SNIPPET_BASE =
  "inline-flex items-center justify-between h-fit gap-2 px-1.5 py-0.5 text-tiny rounded-small bg-default/40 text-default-700 w-full bg-zinc-800 text-zinc-200";
const SNIPPET_PRE =
  "bg-transparent text-inherit font-mono font-normal inline-block whitespace-nowrap";
const SNIPPET_COPY_BUTTON =
  "group inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 gap-2 rounded-small px-0 !gap-0 transition-transform-colors-opacity motion-reduce:transition-none bg-default/40 min-w-8 w-8 h-8 data-[hover=true]:opacity-hover group relative z-10 text-large text-inherit data-[hover=true]:bg-transparent";
const SNIPPET_COPY_ICON =
  "absolute text-inherit opacity-100 scale-100 group-data-[copied=true]:opacity-0 group-data-[copied=true]:scale-50 transition-transform-opacity";
const SNIPPET_CHECK_ICON =
  "absolute text-inherit opacity-0 scale-50 group-data-[copied=true]:opacity-100 group-data-[copied=true]:scale-100 transition-transform-opacity";

const STACK = "flex -space-x-4";
const ICON_BOX = "relative h-20 w-20";
const ICON_IMAGE =
  "h-full w-full object-contain hover:scale-110 hover:-translate-y-4 transition";

const HERO =
  "relative z-10 flex w-full max-w-5xl flex-col items-center gap-3 px-6 pb-8 pt-24 sm:pt-32";
const HERO_TITLE =
  "mt-2 text-center font-serif text-4xl font-medium text-white sm:text-6xl";
const HERO_COPY = "max-w-xl text-center text-lg text-zinc-400";
const HERO_LINK =
  "text-sm text-zinc-500 underline underline-offset-2 hover:text-zinc-300";
const CARDS =
  "relative z-10 mx-auto flex w-full max-w-4xl flex-col gap-10 px-6 pb-16 pt-4";
const GRID = "grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-2";

const CARD =
  "@container flex flex-col items-start gap-5 rounded-3xl bg-zinc-900/50 p-4 text-left group hover:bg-zinc-900 transition";
const CARD_HEAD = "flex w-full items-start gap-2 flex-col";
const CARD_ICON =
  "relative h-15 w-15 shrink-0 group-hover:scale-110 group-hover:-rotate-10 transition duration-100";
const CARD_NAME = "font-medium text-white text-xl";
const CARD_COPY = "text-sm text-zinc-400";
const CARD_REACH = "text-sm text-zinc-500";
const CARD_ACTIONS =
  "flex w-full flex-col gap-2 @min-[22rem]:flex-row @min-[22rem]:justify-end";
const CARD_SETUP = "flex w-full flex-col gap-2";
const CARD_SETUP_LEAD = "text-sm text-zinc-500";

const GUIDE = "flex flex-col gap-6";
const GUIDE_SECTION = "rounded-3xl bg-zinc-900/50 p-6 sm:p-8";
const GUIDE_TITLE = "mb-5 font-serif text-3xl font-medium text-white";
const GUIDE_COPY = "leading-relaxed text-zinc-400";
const COMMANDS = "divide-y divide-zinc-800";
const COMMAND_ROW =
  "grid gap-2 py-3 sm:grid-cols-[180px_1fr] sm:gap-6";
const COMMAND_KEYS = "flex flex-wrap gap-2";
const COMMAND_TEXT = "text-zinc-300";
const INLINE_CODE = "rounded bg-zinc-800 px-2 py-1 text-sm text-primary";

// `accordion({ variant: "light", className: "p-0!" })` and `accordionItem`
// with `FAQAccordion`'s title and content classes.
const ACCORDION = "px-2 w-full p-0!";
const ACCORDION_TRIGGER =
  "flex py-4 w-full h-full gap-3 items-center tap-highlight-transparent outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 transition-opacity";
const ACCORDION_INDICATOR =
  "text-default-400 transition-transform rotate-0 data-[open=true]:-rotate-90 rtl:-rotate-180 rtl:data-[open=true]:-rotate-90";
const ACCORDION_TITLE = "text-foreground text-lg font-medium";
const ACCORDION_CONTENT = "py-2 text-base text-zinc-400 font-light pb-4";

/**
 * The five platform icons stacked and fanned across the hero. React maps
 * `BOT_PLATFORM_ICONS` and `BOT_PLATFORM_LABELS`, which the landing shell does
 * not hand down; they are build-time asset paths, so the page keeps them.
 */
const STACKED_ICONS = [
  {
    platform: "discord",
    src: "/images/icons/macos/discord.webp",
    alt: "Discord",
    rotate: "-rotate-12",
    z: "z-[1]",
  },
  {
    platform: "slack",
    src: "/images/icons/macos/slack.webp",
    alt: "Slack",
    rotate: "-rotate-6",
    z: "z-[2]",
  },
  {
    platform: "imessage",
    src: "/images/icons/macos/imessage.webp",
    alt: "iMessage",
    rotate: "rotate-0",
    z: "z-[3]",
  },
  {
    platform: "telegram",
    src: "/images/icons/macos/telegram.webp",
    alt: "Telegram",
    rotate: "rotate-6",
    z: "z-[4]",
  },
  {
    platform: "whatsapp",
    src: "/images/icons/macos/whatsapp.webp",
    alt: "WhatsApp",
    rotate: "rotate-12",
    z: "z-[5]",
  },
] as const;

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

const InlineCode = (h: BotsH, text: string) =>
  h.code.class(INLINE_CODE).children(text);

const ActionButton = (h: BotsH, action: BotCard["primaryAction"]) =>
  action === undefined
    ? null
    : h.a
        .attr("href", action.href)
        .attr("target", action.external === true ? "_blank" : "_self")
        .attr(
          "rel",
          action.external === true ? "noopener noreferrer" : undefined,
        )
        .class(BUTTON_PRIMARY)
        .children(action.label);

const SecondaryButton = (h: BotsH, action: BotCard["secondaryAction"]) =>
  action === undefined
    ? null
    : h.a
        .attr("href", action.href)
        .attr("target", action.external === true ? "_blank" : "_self")
        .attr(
          "rel",
          action.external === true ? "noopener noreferrer" : undefined,
        )
        .class(BUTTON_FLAT)
        .children(action.label);

/** `Snippet` at rest: the command in its `pre`, and the copy button. */
const SetupSnippet = (h: BotsH, command: string): BotsContent =>
  h.div
    .class(SNIPPET_BASE)
    .attr("data-slot", "base")
    .children(
      h.pre
        .class(SNIPPET_PRE)
        .attr("data-slot", "pre")
        .children(
          h.span
            .class("truncate font-mono text-xs")
            .children(command),
        ),
      h.button
        .class(SNIPPET_COPY_BUTTON)
        .attr("type", "button")
        .attr("aria-label", "Copy to clipboard")
        .attr("title", "Copy to clipboard")
        .attr("data-slot", "copyButton")
        .children(
          h.svg
            .class(SNIPPET_CHECK_ICON)
            .attr("aria-hidden", "true")
            .attr("fill", "none")
            .attr("height", "1em")
            .attr("role", "presentation")
            .attr("stroke", "currentColor")
            .attr("stroke-linecap", "round")
            .attr("stroke-linejoin", "round")
            .attr("stroke-width", "2")
            .attr("viewBox", "0 0 24 24")
            .attr("width", "1em")
            .children(h.polyline.attr("points", "20 6 9 17 4 12")),
          h.svg
            .class(SNIPPET_COPY_ICON)
            .attr("aria-hidden", "true")
            .attr("fill", "none")
            .attr("height", "1em")
            .attr("role", "presentation")
            .attr("stroke", "currentColor")
            .attr("stroke-linecap", "round")
            .attr("stroke-linejoin", "round")
            .attr("stroke-width", "1.5")
            .attr("viewBox", "0 0 24 24")
            .attr("width", "1em")
            .children(
              h.path.attr(
                "d",
                "M16 17.1c0 3.5-1.4 4.9-4.9 4.9H6.9C3.4 22 2 20.6 2 17.1v-4.2C2 9.4 3.4 8 6.9 8h4.2c3.5 0 4.9 1.4 4.9 4.9Z",
              ),
              h.path.attr(
                "d",
                "M8 8V6.9C8 3.4 9.4 2 12.9 2h4.2C20.6 2 22 3.4 22 6.9v4.2c0 3.5-1.4 4.9-4.9 4.9H16",
              ),
              h.path.attr("d", "M16 12.9C16 9.4 14.6 8 11.1 8"),
            ),
        ),
    );

const BotCardView = (h: BotsH, bot: BotCard): BotsContent =>
  h.div
    .class(CARD)
    .key(bot.id)
    .children(
      h.div
        .class(CARD_HEAD)
        .children(
          h.div
            .class(CARD_ICON)
            .children(
              h.img
                .attr("src", bot.icon)
                .attr("alt", bot.name)
                .attr("width", "256")
                .attr("height", "256")
                .class("h-full w-full object-contain"),
            ),
          h.h2.class(CARD_NAME).children(bot.name),
          h.p.class(CARD_COPY).children(bot.description),
          h.p.class(CARD_REACH).children(bot.reach),
        ),
      bot.setupCommand === undefined
        ? null
        : h.div
            .class(CARD_SETUP)
            .children(
              h.p
                .class(CARD_SETUP_LEAD)
                .children("Not set up on this instance. On the server, run:"),
              SetupSnippet(h, bot.setupCommand),
            ),
      h.div
        .class(CARD_ACTIONS)
        .children(
          ActionButton(h, bot.primaryAction),
          SecondaryButton(h, bot.secondaryAction),
        ),
    );

const Chevron = (h: BotsH): BotsContent =>
  h.svg
    .attr("aria-hidden", "true")
    .attr("fill", "none")
    .attr("height", "1em")
    .attr("role", "presentation")
    .attr("viewBox", "0 0 24 24")
    .attr("width", "1em")
    .children(
      h.path
        .attr("d", "M15.5 19l-7-7 7-7")
        .attr("stroke", "currentColor")
        .attr("stroke-linecap", "round")
        .attr("stroke-linejoin", "round")
        .attr("stroke-width", "1.5"),
    );

const FaqAccordion = (
  h: BotsH,
  faqs: readonly { readonly question: string; readonly answer: string }[],
  openQuestion: string | null,
): BotsContent => {
  const rows: BotsContent[] = [];
  faqs.forEach((faq, index) => {
    const isOpen = openQuestion === faq.question;
    const triggerId = `bots-faq-trigger-${index}`;
    const regionId = `bots-faq-region-${index}`;

    rows.push(
      h.div
        .key(faq.question)
        .attr("data-open", isOpen ? "true" : "false")
        .attr("data-disabled", "false")
        .attr("data-slot", "base")
        .attr("aria-label", faq.question)
        .children(
          h.h2
            .class("font-normal")
            .attr("data-open", isOpen ? "true" : "false")
            .attr("data-disabled", "false")
            .attr("data-slot", "heading")
            .children(
              h.button
                .class(ACCORDION_TRIGGER)
                .attr("type", "button")
                .attr("id", triggerId)
                .attr("aria-expanded", isOpen ? "true" : "false")
                .attr("aria-controls", regionId)
                .attr("data-open", isOpen ? "true" : "false")
                .attr("data-focus", "false")
                .attr("data-focus-visible", "false")
                .attr("data-disabled", "false")
                .attr("data-hover", "false")
                .attr("data-pressed", "false")
                .attr("data-slot", "trigger")
                .on("click", BotsMessage.PressedQuestion({ question: faq.question }))
                .children(
                  h.div
                    .class("flex-1 flex flex-col text-start")
                    .attr("data-slot", "titleWrapper")
                    .children(
                      h.span
                        .class(ACCORDION_TITLE)
                        .attr("data-open", isOpen ? "true" : "false")
                        .attr("data-disabled", "false")
                        .attr("data-slot", "title")
                        .children(faq.question),
                    ),
                  h.span
                    .class(ACCORDION_INDICATOR)
                    .attr("aria-hidden", "true")
                    .attr("data-open", isOpen ? "true" : "false")
                    .attr("data-disabled", "false")
                    .attr("data-slot", "indicator")
                    .children(Chevron(h)),
                ),
            ),
          h.section.children(
            h.div
              .class(ACCORDION_CONTENT)
              .attr("hidden", isOpen ? undefined : "true")
              .attr("role", "region")
              .attr("id", regionId)
              .attr("aria-labelledby", triggerId)
              .attr("data-open", isOpen ? "true" : "false")
              .attr("data-disabled", "false")
              .attr("data-slot", "content")
              .children(h.span.class("select-text").children(faq.answer)),
          ),
        ),
    );
    if (index < faqs.length - 1) {
      rows.push(
        h.hr
          .key(`divider-${index}`)
          .class("shrink-0 bg-divider border-none w-full h-divider")
          .attr("role", "separator")
          .attr("data-orientation", "horizontal"),
      );
    }
  });

  return h.div
    .class(ACCORDION)
    .attr("data-orientation", "vertical")
    .children(rows);
};

const GuideSection = (
  h: BotsH,
  title: string,
  children: BotsContent,
): BotsContent =>
  h.section
    .class(GUIDE_SECTION)
    .children(
      h.h2.class(GUIDE_TITLE).children(title),
      children,
    );

const BotsGuide = (
  h: BotsH,
  props: BotsProps,
  model: BotsModel,
): BotsContent =>
  h.div
    .class(GUIDE)
    .children(
      GuideSection(
        h,
        "Link your account",
        h.p
          .class(GUIDE_COPY)
          .children(
            "Send ",
            InlineCode(h, "/auth"),
            " in a chat with GAIA. It replies with a one-time link that expires in 10 minutes. Open it, sign in, and that chat is connected to your GAIA account. Send ",
            InlineCode(h, "/unlink"),
            " to disconnect.",
            props.hosted ? " Chatting through the bots needs GAIA Pro." : "",
          ),
      ),
      GuideSection(
        h,
        "Commands",
        h.dl
          .class(COMMANDS)
          .children(
            props.commandGroups.map((group) =>
              h.div
                .key(group.description)
                .class(COMMAND_ROW)
                .children(
                  h.dt
                    .class(COMMAND_KEYS)
                    .children(
                      group.commands.map((command) =>
                        InlineCode(h, command).key(command),
                      ),
                    ),
                  h.dd.class(COMMAND_TEXT).children(group.description),
                ),
            ),
          ),
      ),
      GuideSection(
        h,
        "Questions",
        FaqAccordion(h, props.faqs, model.openQuestion),
      ),
    );

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const BotsPageDef = Html.component({
  name: "MarketingBotsPage",
  props: BotsProps,
  model: BotsModel,
  message: BotsMessage,
});

export const BotsPageNoDeps = BotsPageDef.make({
  init: ($) => ({ openQuestion: $.props.faqs[0]?.question ?? null }),

  update: {
    PressedQuestion: ($, { question }) =>
      $.evolve({
        openQuestion: $.model.openQuestion === question ? null : question,
      }),
  },

  view: (h, model) =>
    h.div
      .class("relative flex min-h-screen w-full flex-col items-center")
      .children(
        h.section
          .class(HERO)
          .children(
            h.div
              .class(STACK)
              .children(
                STACKED_ICONS.map((entry) =>
                  h.div
                    .key(entry.platform)
                    .class(`${ICON_BOX} ${entry.rotate} ${entry.z}`)
                    .children(
                      h.img
                        .attr("src", entry.src)
                        .attr("alt", entry.alt)
                        .attr("width", "256")
                        .attr("height", "256")
                        .class(ICON_IMAGE),
                    ),
                ),
              ),
            h.div
              .class("flex flex-col items-center gap-3")
              .children(
                h.h1
                  .class(HERO_TITLE)
                  .children("Your AI, Where You Already Work"),
                h.p
                  .class(HERO_COPY)
                  .children(
                    "Chat, delegate tasks, and get answers, right inside Discord, Telegram, Slack, WhatsApp, or iMessage.",
                  ),
                h.a
                  .attr(
                    "href",
                    "/ai-assistant-whatsapp-telegram-imessage",
                  )
                  .class(HERO_LINK)
                  .children(
                    "What GAIA can do on WhatsApp, Telegram and iMessage",
                  ),
              ),
          ),
        h.section
          .class(CARDS)
          .children(
            h.div
              .class(GRID)
              .children(h.props.bots.map((bot) => BotCardView(h, bot))),
            BotsGuide(h, h.props, model),
          ),
      ),
});

/** Nothing to provide: the page reads its cards and copy from props. */
export const BotsPage = BotsPageNoDeps;

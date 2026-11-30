import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import type { ChatMessage } from "./homeChatDemos";
import {
  HomeGlyph,
  IMessageDemo,
  TelegramDemo,
  WhatsAppDemo,
} from "./homeChatDemos";
import { SignedUpCta } from "./homeCta";
import type { HomeGlyphName } from "./homeIcons";
import { settleText } from "./homeText";

// ---------------------------------------------------------------------------
// Split showcase sections
// ---------------------------------------------------------------------------

interface SplitRow {
  readonly glyph: HomeGlyphName;
  readonly label: string;
}

const SplitShowcase = <M>(
  h: H<M>,
  options: {
    readonly title: string;
    readonly subtitle: string;
    readonly rows: readonly SplitRow[];
    readonly reverse?: boolean;
    readonly children: View.Content<M, never>;
  },
): View.Content<M, never> =>
  h.section
    .class(
      "mx-auto grid w-full max-w-7xl grid-cols-1 items-center gap-12 px-4 py-16 sm:px-6 sm:py-24 lg:grid-cols-2 lg:items-stretch lg:gap-20",
    )
    .children(
      h.div.class(options.reverse === true ? "lg:order-2" : "").children(
        h.h2
          .class("font-serif text-4xl font-medium sm:text-5xl")
          .children(options.title),
        h.p
          .class(
            "mt-4 max-w-md text-base font-light leading-relaxed text-zinc-400 sm:text-lg",
          )
          .children(options.subtitle),
        h.div.class("mt-9 flex flex-col").children(
          options.rows.map((row) =>
            h.div
              .key(row.label)
              .class(
                "flex items-center gap-3.5 border-b border-white/10 py-4 text-[15px] text-zinc-300 first:border-t",
              )
              .children(
                h.span
                  .class("text-zinc-500")
                  .children(HomeGlyph(h, row.glyph, 18)),
                row.label,
              ),
          ),
        ),
        h.div.class("mt-9 flex justify-start").children(
          SignedUpCta(h, {
            tone: "blue",
            className:
              "inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:bg-gradient-to-b before:to-transparent cursor-pointer transition-transform active:scale-[0.96] subpixel-antialiased gap-2 h-10 py-2 rounded-xl px-2 before:rounded-xl duration-400 ease-out group shadow-black hover:scale-110 hover:bg-[color:var(--hover-bg)] before:border-[color:var(--border)] before:from-[color:var(--gradient)] hover:opacity-80",
            text: "Get Started",
          }),
        ),
      ),
      h.div
        .class(options.reverse === true ? "relative lg:order-1" : "relative")
        .children(
          h.div
            .class(
              "relative aspect-square w-full overflow-hidden rounded-3xl border border-white/10 lg:absolute lg:top-1/2 lg:left-1/2 lg:h-[calc(100%+5rem)] lg:w-auto lg:max-h-[500px] lg:max-w-[500px] lg:-translate-x-1/2 lg:-translate-y-1/2",
            )
            .attr("inert", "")
            .children(options.children),
        ),
    );

const RUNS_YOUR_DAY_MESSAGES: readonly ChatMessage[] = [];
const WORKFLOWS_MESSAGES: readonly ChatMessage[] = [];
const MEMORY_MESSAGES: readonly ChatMessage[] = [];

export const RunsYourDay = <M>(h: H<M>): View.Content<M, never> =>
  SplitShowcase(h, {
    title: "Your day runs itself",
    subtitle:
      "One briefing in the morning, one tap to approve. GAIA works through your inbox, calendar, and tasks while you do the real work.",
    rows: [
      {
        glyph: "AlarmClockIcon",
        label: "Wakes you with a briefing and the day already planned",
      },
      {
        glyph: "CheckmarkCircle02Icon",
        label: "Drafts replies, moves meetings, and chases follow-ups",
      },
      {
        glyph: "TaskDailyIcon",
        label: "Reports back with what got done and what needs you",
      },
    ],
    children: h.div.class("absolute inset-0").children(
      WhatsAppDemo(h, {
        className: "absolute inset-0",
        title: "GAIA",
        messages: RUNS_YOUR_DAY_MESSAGES,
        composerPlaceholder: "Message on WhatsApp",
      }),
    ),
  });

export const Workflows = <M>(h: H<M>): View.Content<M, never> =>
  SplitShowcase(h, {
    reverse: true,
    title: "Put your life on autopilot.",
    subtitle:
      "Tell GAIA what to automate in plain language. Set a schedule or a trigger and it runs the steps across your tools. No code.",
    rows: [
      { glyph: "AlarmClockIcon", label: "Set a schedule or a trigger" },
      {
        glyph: "WorkflowCircle06Icon",
        label: "Runs the chain across your tools",
      },
      {
        glyph: "CheckmarkCircle02Icon",
        label: "Pings you when it's done, so you never chase it",
      },
    ],
    children: h.div.class("absolute inset-0 flex flex-col bg-white").children(
      h.div
        .class("flex h-10 shrink-0 items-center justify-center")
        .children(
          h.div
            .class("flex items-center gap-0.5 rounded-full bg-black/5 p-0.5")
            .children(
              h.button
                .attr("type", "button")
                .attr("aria-pressed", "true")
                .class(
                  "cursor-pointer rounded-full px-3 py-1 text-xs font-medium transition-colors bg-white text-zinc-900 shadow-sm",
                )
                .children("Scheduled"),
              h.button
                .attr("type", "button")
                .attr("aria-pressed", "false")
                .class(
                  "cursor-pointer rounded-full px-3 py-1 text-xs font-medium transition-colors text-zinc-500 hover:text-zinc-700",
                )
                .children("Triggered"),
            ),
        ),
      h.div.class("flex min-h-0 flex-1 flex-col").children(
        IMessageDemo(h, {
          className: "min-h-0 flex-1",
          messages: WORKFLOWS_MESSAGES,
        }),
      ),
    ),
  });

export const Memory = <M>(h: H<M>): View.Content<M, never> =>
  SplitShowcase(h, {
    title: "It remembers, so you don't",
    subtitle:
      "Say something once and GAIA files it away, then acts on it at exactly the right moment, even weeks later.",
    rows: [
      {
        glyph: "Brain02Icon",
        label: "Learns your people, preferences, and patterns",
      },
      {
        glyph: "ConnectIcon",
        label: "Acts on what you said weeks ago, unprompted",
      },
      {
        glyph: "PencilEdit02Icon",
        label: "Every memory is visible, editable, and yours to delete",
      },
    ],
    children: h.div.class("absolute inset-0").children(
      TelegramDemo(h, {
        className: "absolute inset-0",
        title: "GAIA",
        subtitle: "bot",
        messages: MEMORY_MESSAGES,
        composerPlaceholder: "Message on Telegram",
      }),
    ),
  });

// ---------------------------------------------------------------------------
// LargeHeader
// ---------------------------------------------------------------------------

export const LargeHeader = <M>(
  h: H<M>,
  options: {
    readonly chipText?: string;
    readonly heading: string;
    readonly subHeading?: string;
  },
): View.Content<M, never> =>
  h.div
    .class("flex max-w-(--breakpoint-xl) flex-col items-center text-center")
    .children(
      h.div
        .class("flex w-full gap-1 items-center justify-center")
        .children(
          options.chipText === undefined
            ? null
            : h.div
                .class("text-primary uppercase mb-2")
                .children(options.chipText),
        ),
      settleText(h, {
        text: options.heading,
        as: "h2",
        className:
          "relative z-2 my-2 text-4xl font-medium sm:text-5xl md:text-7xl font-serif! text-center",
      }),
      options.subHeading === undefined
        ? null
        : h.div
            .class(
              "max-w-(--breakpoint-md) text-base sm:text-xl text-zinc-400 font-light text-center",
            )
            .children(options.subHeading),
    );

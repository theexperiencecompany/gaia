import type { View } from "@effect/ui";
import { UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";
import {
  type ChatMessage,
  DemoWindow,
  HomeGlyph,
  IMessageDemo,
  TelegramDemo,
  WhatsAppDemo,
  WhatsAppPhone,
} from "./homeChatDemos";
import type { HomeGlyphName } from "./homeIcons";
import { HomePricingCards } from "./homePricing";
import { HomeUseCaseGrid, HomeUseCaseSchema } from "./homeUseCases";
import {
  billingSavingsLabel,
  formatWholeOrCents,
  getDailyPrice,
  type PricingPlan,
  PricingPlanSchema,
} from "./pricingPlans";

/**
 * `/`, ported 1:1 from
 * apps/web/src/app/[locale]/(landing)/client.tsx and the sections it composes:
 * hero/{HeroSection,HeroImage}, demo/ChatDemoSection, sections/{RunsYourDay,
 * TiredBoringAssistants, Workflows, Memory, BotsShowcase, Productivity,
 * OpenSource, PricingSection}, pricing/FAQAccordion and shared/{TextSoftBlurIn,
 * GetStartedButton,LargeHeader}.
 *
 * The page is the landing content only. The navbar, footer and `FinalSection`
 * stay React in the branch: they are landing chrome shared with every marketing
 * route, and `FinalSection` carries its own scroll animation and image output.
 *
 * Every reveal is painted settled: `TextSoftBlurIn` writes per-character spans
 * whose CSS animation the gate's reduced-motion rule disables, so the resting
 * frame is the same spans at opacity 1 with no transform. The signed-out
 * pricing card and the contributors strip are the two live reads; the route
 * hands both in as props so the preview renders the same snapshot it fetches.
 *
 * `next/image` is a plain `<img>` at the same src, width and height; the one
 * place the optimizer changes the box is the hero wallpaper, whose layer height
 * is pinned below so the section keeps its 100vh.
 */

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

const LatestReleaseSchema = Schema.Struct({
  headline: Schema.String,
});

const HomeFaqSchema = Schema.Struct({
  question: Schema.String,
  answer: Schema.String,
});

const ContributorSchema = Schema.Struct({
  login: Schema.String,
  avatarUrl: Schema.String,
  href: Schema.String,
});

const ContributorsSchema = Schema.Struct({
  /** The first eight avatars, in GitHub's order. */
  avatars: Schema.Array(ContributorSchema),
  total: Schema.Number,
});

const HomeProps = Schema.Struct({
  latestRelease: Schema.NullOr(LatestReleaseSchema),
  /** The plan catalogue, as `/payments/plans` returns it. */
  plans: Schema.Array(PricingPlanSchema),
  faqs: Schema.Array(HomeFaqSchema),
  useCases: Schema.Array(HomeUseCaseSchema),
  contributors: Schema.NullOr(ContributorsSchema),
  /** `ADVERTISED_PRO_MONTHLY` from apps/web's shared pricing asset. */
  advertisedMonthly: Schema.Struct({
    amount: Schema.Number,
    currency: Schema.String,
  }),
});

export type HomeProps = typeof HomeProps.Type;
export type HomeFaq = typeof HomeFaqSchema.Type;
export type { HomeIcon, HomeUseCase } from "./homeUseCases";

const HomeModel = Schema.Struct({});

export type HomeModel = typeof HomeModel.Type;

/** The page has no controls; the branch exists so `update` stays total. */
export const HomeMessage = UiSchema.TaggedEnum({
  NothingChanged: {},
});

// ---------------------------------------------------------------------------
// Text
// ---------------------------------------------------------------------------

// ---------------------------------------------------------------------------
// Copy
// ---------------------------------------------------------------------------

const USE_CASE_LABELS = [
  "Founder",
  "Developer",
  "Marketer",
  "Student",
  "Executive",
] as const;

const CONTRIBUTORS_FALLBACK = "Loading contributors...";

// ---------------------------------------------------------------------------
// Text blur-in, settled
// ---------------------------------------------------------------------------

/**
 * The rendered form of TextInner at rest: the accessible sr-only copy, then
 * the aria-hidden gradient span holding one padded span per word and one per
 * character. `pre` whitespace and the negative margins come from the component;
 * the animation is what reduced motion removes.
 */
const settleText = <M>(
  h: H<M>,
  options: {
    readonly text: string;
    readonly as: "h1" | "h2" | "h3" | "span" | "div";
    readonly className?: string;
    readonly gradient?: string;
  },
): View.Content<M, never> => {
  const chars = Array.from(options.text);
  const groups: {
    readonly chars: readonly { readonly ch: string; readonly gid: number }[];
    readonly start: number;
    readonly isSpace: boolean;
  }[] = [];
  let word: { ch: string; gid: number }[] = [];
  let wordStart = 0;
  chars.forEach((ch, index) => {
    if (ch === " ") {
      if (word.length > 0) {
        groups.push({ chars: word, start: wordStart, isSpace: false });
        word = [];
      }
      groups.push({ chars: [{ ch, gid: index }], start: index, isSpace: true });
    } else {
      if (word.length === 0) wordStart = index;
      word.push({ ch, gid: index });
    }
  });
  if (word.length > 0) {
    groups.push({ chars: word, start: wordStart, isSpace: false });
  }

  const gradient = options.gradient;
  const inherit = gradient === undefined ? undefined : GRADIENT_INHERIT;
  const innerStyle =
    gradient === undefined
      ? undefined
      : `background-image:${gradient};-webkit-background-clip:text;-webkit-text-fill-color:transparent;background-clip:text;color:transparent`;

  const inner =
    gradient === undefined
      ? h.span.attr("aria-hidden", "true")
      : h.span.attr("aria-hidden", "true").attr("style", innerStyle ?? "");

  return h[options.as].class(options.className ?? "").children(
    h.span.class("sr-only").children(options.text),
    inner.children(
      groups.map((group) =>
        h.span
          .key(String(group.start))
          .style({
            display: group.isSpace ? "inline" : "inline-block",
            ...(inherit !== undefined && !group.isSpace ? inherit : {}),
          })
          .children(
            group.chars.map(({ ch, gid }) =>
              h.span
                .key(String(gid))
                .style({
                  display: "inline-block",
                  whiteSpace: "pre",
                  paddingBlock: "0.12em",
                  marginBlock: "-0.12em",
                  paddingInline: "0.05em",
                  marginInline: "-0.05em",
                  ...(inherit ?? {}),
                })
                .children(ch),
            ),
          ),
      ),
    ),
  );
};

const GRADIENT_INHERIT = {
  backgroundImage: "inherit",
  WebkitBackgroundClip: "inherit",
  WebkitTextFillColor: "inherit",
  backgroundClip: "inherit",
} as const;

// ---------------------------------------------------------------------------
// Buttons
// ---------------------------------------------------------------------------

const BLUE_STYLE = {
  backgroundColor: "#00bbff",
  color: "#000000",
  borderColor: "rgba(0, 187, 255, 0.5)",
  "--hover-bg": "rgba(0, 187, 255, 0.9)",
  "--border": "rgba(255, 255, 255, 0.6)",
  "--gradient": "rgba(255, 255, 255, 0.3)",
  "--shadow-color": "rgba(0, 187, 255, 0.2)",
  boxShadow: "0 4px 5px 0px var(--shadow-color)",
  transition: "all 0.2s ease-in-out",
} as const;

const WHITE_STYLE = {
  background: "linear-gradient(rgb(255, 255, 255) 0%, rgb(235, 238, 240) 100%)",
  borderColor: "transparent",
  color: "#18181b",
  boxShadow:
    "rgba(0, 0, 0, 0.06) 0px 0px 0px 1px, rgba(0, 0, 0, 0.06) 0px 1px 2px -1px, rgba(0, 0, 0, 0.04) 0px 2px 4px 0px",
} as const;

/** `RaisedButton` with `color="#292929"` (Read Docs). */
const DARK_STYLE = {
  backgroundColor: "#292929",
  color: "#ffffff",
  borderColor: "rgba(41, 41, 41, 0.5)",
  "--hover-bg": "rgba(41, 41, 41, 0.9)",
  "--border": "rgba(255, 255, 255, 0.6)",
  "--gradient": "rgba(255, 255, 255, 0.3)",
  "--shadow-color": "rgba(41, 41, 41, 0.2)",
  boxShadow: "0 4px 5px 0px var(--shadow-color)",
  transition: "all 0.2s ease-in-out",
} as const;

type CtaTone = "blue" | "white" | "dark";

const CTA_CLASS: Record<CtaTone, string> = {
  // Hero's GetStartedButton: `px-1 hover:scale-105` over the shared classes.
  blue: "inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:bg-gradient-to-b before:to-transparent cursor-pointer transition-transform active:scale-[0.96] subpixel-antialiased gap-2 h-10 py-2 rounded-xl before:rounded-xl duration-400 ease-out group shadow-black hover:scale-110 hover:bg-[color:var(--hover-bg)] before:border-[color:var(--border)] before:from-[color:var(--gradient)] hover:opacity-80",
  white:
    "before:hidden inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground hover:bg-primary/90 border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:border-white/40 before:bg-gradient-to-b before:from-white/20 before:to-transparent cursor-pointer transition-transform active:scale-[0.96] subpixel-antialiased gap-2 h-10 py-2 rounded-xl px-1 before:rounded-xl duration-400 ease-out group shadow-black hover:scale-110",
  dark: "inline-flex items-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:bg-gradient-to-b before:to-transparent cursor-pointer transition-transform duration-200 active:scale-[0.96] subpixel-antialiased gap-2 h-10 px-4 py-2 w-full justify-center rounded-xl before:rounded-xl hover:scale-110 sm:w-auto hover:bg-[color:var(--hover-bg)] before:border-[color:var(--border)] before:from-[color:var(--gradient)] hover:opacity-80",
};

const CTA_STYLE: Record<CtaTone, Readonly<Record<string, string>>> = {
  blue: BLUE_STYLE,
  white: WHITE_STYLE,
  dark: DARK_STYLE,
};

/** `GetStartedButton`'s wrapper: a link, then the raised button. */
const GetStartedButton = <M>(
  h: H<M>,
  options: {
    readonly href?: string;
    readonly tone: CtaTone;
    readonly className: string;
    readonly text: View.Content<M, never> | string;
  },
): View.Content<M, never> =>
  h.div
    .class("relative z-2 flex flex-col items-center gap-4 group")
    .children(
      h.a
        .attr("href", options.href ?? "/signup")
        .children(
          h.button
            .class(options.className)
            .style(CTA_STYLE[options.tone])
            .children(h.span.class("px-3").children(options.text)),
        ),
    );

const SignedUpCta = <M>(
  h: H<M>,
  options: {
    readonly tone: CtaTone;
    readonly className: string;
    readonly text: string;
    readonly href?: string;
  },
): View.Content<M, never> =>
  GetStartedButton(h, {
    tone: options.tone,
    className: options.className,
    text: options.text,
    ...(options.href === undefined ? {} : { href: options.href }),
  });

// ---------------------------------------------------------------------------
// Hero
// ---------------------------------------------------------------------------

const HERO_TITLE_GRADIENT = "linear-gradient(to bottom, #ffffff, #dbdbdb)";

const HeroBackdrop = <M>(h: H<M>): View.Content<M, never> =>
  h.div.class("absolute inset-0 z-0 h-full w-full").children(
    h.div.class("relative h-full w-full").children(
      h.img
        .attr("src", "/images/wallpapers/ethereal_alpine_valley.webp")
        .attr("alt", "Hero wallpaper webp")
        .attr("width", "1920")
        .attr("height", "1080")
        .attr("fetchpriority", "high")
        .style({
          width: "100%",
          height: "100%",
          objectFit: "cover",
        })
        .class("object-cover transition duration-200 opacity-100"),
      h.img
        .attr("src", "/images/wallpapers/ethereal_alpine_valley.webp")
        .attr("alt", "Hero wallpaper png")
        .attr("width", "1920")
        .attr("height", "1080")
        .attr("loading", "lazy")
        .attr("fetchpriority", "low")
        .style({
          width: "100%",
          height: "100%",
          objectFit: "cover",
          position: "absolute",
          top: "0",
          left: "0",
        })
        .class("object-cover transition-opacity opacity-100"),
    ),
  );

const WhatsAppLogo = <M>(h: H<M>): View.Content<M, never> =>
  h.img
    .attr("src", "/images/icons/macos/whatsapp.webp")
    .attr("alt", "WhatsApp logo")
    .attr("width", "28")
    .attr("height", "28")
    .class(
      "inline-block size-7 rotate-12 hover:scale-105 transition-transform ml-2",
    );

const Hero = <M>(
  h: H<M>,
  latestRelease: HomeProps["latestRelease"],
): View.Content<M, never> =>
  h.section
    .class(
      "relative flex min-h-screen w-full flex-col items-center justify-center",
    )
    .children(
      HeroBackdrop(h),
      h.div.class("pointer-events-none absolute inset-0 z-0 bg-black/0"),
      h.div.class(
        "pointer-events-none absolute inset-x-0 top-0 z-0 h-[20vh] bg-linear-to-b from-black/70 to-transparent",
      ),
      h.div.class(
        "pointer-events-none absolute inset-x-0 bottom-0 z-0 h-[20vh] bg-linear-to-t from-black to-transparent",
      ),
      h.div
        .class("relative w-full flex-col gap-8 pt-32 pb-20 sm:pt-44 sm:pb-30")
        .children(
          h.div
            .class(
              "relative z-2 flex h-full flex-col items-center justify-start gap-4 bg-transparent",
            )
            .children(
              latestRelease === null
                ? null
                : h.div
                    .class("mx-auto mb-2 flex w-full justify-center")
                    .children(
                      h.a
                        .attr("href", "https://docs.heygaia.io/release-notes")
                        .attr("target", "_blank")
                        .attr("rel", "noopener noreferrer")
                        .class(
                          "group inline-flex items-center gap-2 text-[13px] hover:bg-white/20 rounded-full px-1 py-1 transition hover:scale-105",
                        )
                        .children(
                          h.span
                            .class(
                              "inline-flex items-center rounded-full px-2 py-0.5 text-xs font-semibold uppercase tracking-[0.12em] bg-white text-black",
                            )
                            .children("New"),
                          h.span
                            .class("max-w-[42ch] truncate text-zinc-50")
                            .children(latestRelease.headline),
                        ),
                    ),
              h.h1
                .attr("aria-label", "Get a workday back every week")
                .class(
                  "max-w-(--breakpoint-2xl) text-center text-[3.2rem] leading-none sm:text-[5.75rem] font-semibold overflow-visible font-serif cursor-default select-none",
                )
                .children(
                  settleText(h, {
                    text: "Get a workday back",
                    as: "span",
                    className: "block",
                    gradient: HERO_TITLE_GRADIENT,
                  }),
                  settleText(h, {
                    text: "every week",
                    as: "span",
                    className: "block",
                    gradient: HERO_TITLE_GRADIENT,
                  }),
                ),
            ),
          h.div
            .class(
              "relative z-2 mt-8 flex flex-col items-center gap-4 bg-transparent sm:mt-10",
            )
            .children(
              h.div
                .class("relative")
                .children(
                  h.div
                    .class(
                      "mb-3 max-w-(--breakpoint-lg) items-center justify-center gap-x-1.5 gap-y-1 px-4 py-0 text-center text-lg leading-7 sm:px-0 sm:text-xl text-zinc-200",
                    )
                    .children(
                      h.span.children(
                        "GAIA watches your inbox, calendar, and tools and acts before you ask.",
                      ),
                      h.br,
                      h.div
                        .class(
                          "inline-flex flex-wrap items-center justify-center gap-y-1 align-middle",
                        )
                        .children(
                          h.span.children("Text it on"),
                          h.a
                            .attr("href", "/bots")
                            .children(
                              WhatsAppLogo(h),
                              h.img
                                .attr("src", "/images/icons/macos/slack.webp")
                                .attr("alt", "Slack logo")
                                .attr("width", "28")
                                .attr("height", "28")
                                .class(
                                  "inline-block size-7 -rotate-12 hover:scale-105 transition-transform",
                                ),
                              h.img
                                .attr("src", "/images/icons/macos/discord.webp")
                                .attr("alt", "Discord logo")
                                .attr("width", "28")
                                .attr("height", "28")
                                .class(
                                  "inline-block size-7 rotate-12 hover:scale-105 transition-transform",
                                ),
                              h.img
                                .attr(
                                  "src",
                                  "/images/icons/macos/telegram.webp",
                                )
                                .attr("alt", "Telegram logo")
                                .attr("width", "28")
                                .attr("height", "28")
                                .class(
                                  "inline-block size-7 -rotate-12 hover:scale-105 transition-transform mr-1",
                                ),
                            ),
                          h.span.children("or use the web app."),
                        ),
                    ),
                ),
              h.div.class("mt-4 flex gap-8").children(
                h.div.children(
                  GetStartedButton(h, {
                    tone: "blue",
                    className: CTA_CLASS.blue,
                    text: h.div
                      .class("flex items-center gap-1.5")
                      .children(
                        "Sign Up",
                        HomeGlyph(h, "CircleArrowRight02Icon", 20),
                      ),
                  }),
                ),
              ),
            ),
        ),
    );

// ---------------------------------------------------------------------------
// Demo section
// ---------------------------------------------------------------------------

const DemoSection = <M>(h: H<M>): View.Content<M, never> =>
  h.section
    .class("relative z-20 w-full py-16 sm:py-12 mb-12 sm:mb-16")
    .children(
      h.div.class(
        "pointer-events-none absolute inset-x-0 top-0 z-10 h-[10vh] bg-linear-to-b from-black to-transparent",
      ),
      h.img
        .attr("src", "/images/wallpapers/bands_gradient_1.webp")
        .attr("alt", "")
        .attr("width", "1536")
        .attr("height", "1024")
        .class("absolute inset-0 z-0 h-full w-full object-cover"),
      h.div
        .class("relative z-10")
        .children(
          h.div
            .class("relative flex w-full flex-col items-center")
            .children(
              h.div
                .class("flex w-full justify-center")
                .children(DemoWindow(h, { useCaseLabels: USE_CASE_LABELS })),
            ),
        ),
    );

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
            .children(options.children),
        ),
    );

const RUNS_YOUR_DAY_MESSAGES: readonly ChatMessage[] = [];
const WORKFLOWS_MESSAGES: readonly ChatMessage[] = [];
const MEMORY_MESSAGES: readonly ChatMessage[] = [];

const RunsYourDay = <M>(h: H<M>): View.Content<M, never> =>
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

const Workflows = <M>(h: H<M>): View.Content<M, never> =>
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

const Memory = <M>(h: H<M>): View.Content<M, never> =>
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

const LargeHeader = <M>(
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

// ---------------------------------------------------------------------------
// Tired of boring assistants (the tool constellation)
// ---------------------------------------------------------------------------

interface ToolIcon {
  readonly src: string;
  readonly alt: string;
  readonly size: number;
  readonly top: string;
  readonly left: string;
  readonly rotate: number;
  readonly opacity: number;
  readonly blur: number;
  readonly hideMobile?: boolean;
}

const TOOL_ICONS: readonly ToolIcon[] = [
  {
    src: "/images/icons/macos/mail.png",
    alt: "Mail",
    size: 66,
    top: "27%",
    left: "76%",
    rotate: -6,
    opacity: 0.92,
    blur: 0,
  },
  {
    src: "/images/icons/macos/calendar.webp",
    alt: "Calendar",
    size: 64,
    top: "33%",
    left: "21%",
    rotate: 8,
    opacity: 0.92,
    blur: 0,
  },
  {
    src: "/images/icons/macos/slack.webp",
    alt: "Slack",
    size: 60,
    top: "69%",
    left: "73%",
    rotate: -10,
    opacity: 0.88,
    blur: 0,
  },
  {
    src: "/images/icons/macos/notion.webp",
    alt: "Notion",
    size: 62,
    top: "71%",
    left: "23%",
    rotate: 12,
    opacity: 0.88,
    blur: 0,
  },
  {
    src: "/images/icons/macos/drive.webp",
    alt: "Google Drive",
    size: 58,
    top: "24%",
    left: "41%",
    rotate: 5,
    opacity: 0.88,
    blur: 0,
  },
  {
    src: "/images/icons/macos/github.webp",
    alt: "GitHub",
    size: 60,
    top: "70%",
    left: "41%",
    rotate: -8,
    opacity: 0.88,
    blur: 0,
  },
  {
    src: "/images/icons/macos/macos_weather.png",
    alt: "Weather",
    size: 62,
    top: "31%",
    left: "62%",
    rotate: 4,
    opacity: 0.9,
    blur: 0,
  },
  {
    src: "/images/icons/macos/figma.webp",
    alt: "Figma",
    size: 42,
    top: "10%",
    left: "53%",
    rotate: 15,
    opacity: 0.72,
    blur: 0.4,
  },
  {
    src: "/images/icons/macos/zoom.webp",
    alt: "Zoom",
    size: 40,
    top: "88%",
    left: "57%",
    rotate: -12,
    opacity: 0.72,
    blur: 0.5,
  },
  {
    src: "/images/icons/macos/linear.webp",
    alt: "Linear",
    size: 42,
    top: "41%",
    left: "89%",
    rotate: 8,
    opacity: 0.72,
    blur: 0.5,
  },
  {
    src: "/images/icons/macos/trello.webp",
    alt: "Trello",
    size: 40,
    top: "53%",
    left: "5%",
    rotate: -15,
    opacity: 0.72,
    blur: 0.5,
  },
  {
    src: "/images/icons/googledocs.webp",
    alt: "Google Docs",
    size: 42,
    top: "14%",
    left: "83%",
    rotate: -5,
    opacity: 0.75,
    blur: 0.4,
  },
  {
    src: "/images/icons/macos/todoist.webp",
    alt: "Todoist",
    size: 38,
    top: "83%",
    left: "14%",
    rotate: 10,
    opacity: 0.72,
    blur: 0.5,
  },
  {
    src: "/images/icons/macos/whatsapp.webp",
    alt: "WhatsApp",
    size: 42,
    top: "79%",
    left: "82%",
    rotate: -8,
    opacity: 0.72,
    blur: 0.4,
  },
  {
    src: "/images/icons/macos/notion_calendar.webp",
    alt: "Notion Calendar",
    size: 40,
    top: "17%",
    left: "12%",
    rotate: 12,
    opacity: 0.72,
    blur: 0.4,
  },
  {
    src: "/images/icons/macos/discord.webp",
    alt: "Discord",
    size: 40,
    top: "55%",
    left: "81%",
    rotate: 6,
    opacity: 0.7,
    blur: 0.3,
  },
  {
    src: "/images/icons/macos/asana.webp",
    alt: "Asana",
    size: 34,
    top: "2%",
    left: "19%",
    rotate: -18,
    opacity: 0.52,
    blur: 0.8,
    hideMobile: true,
  },
  {
    src: "/images/icons/macos/clickup.webp",
    alt: "ClickUp",
    size: 32,
    top: "3%",
    left: "77%",
    rotate: 12,
    opacity: 0.52,
    blur: 0.9,
    hideMobile: true,
  },
  {
    src: "/images/icons/linkedin.svg",
    alt: "LinkedIn",
    size: 34,
    top: "95%",
    left: "31%",
    rotate: -10,
    opacity: 0.52,
    blur: 0.8,
    hideMobile: true,
  },
  {
    src: "/images/icons/macos/instagram.webp",
    alt: "Instagram",
    size: 32,
    top: "93%",
    left: "75%",
    rotate: 15,
    opacity: 0.48,
    blur: 0.9,
    hideMobile: true,
  },
  {
    src: "/images/icons/googlesheets.webp",
    alt: "Google Sheets",
    size: 36,
    top: "55%",
    left: "96%",
    rotate: -6,
    opacity: 0.55,
    blur: 0.8,
    hideMobile: true,
  },
  {
    src: "/images/icons/macos/airtable.webp",
    alt: "Airtable",
    size: 32,
    top: "71%",
    left: "0%",
    rotate: 8,
    opacity: 0.52,
    blur: 0.9,
    hideMobile: true,
  },
  {
    src: "/images/icons/macos/youtube.webp",
    alt: "YouTube",
    size: 34,
    top: "7%",
    left: "93%",
    rotate: -12,
    opacity: 0.52,
    blur: 0.8,
    hideMobile: true,
  },
  {
    src: "/images/icons/macos/teams.webp",
    alt: "Microsoft Teams",
    size: 36,
    top: "92%",
    left: "4%",
    rotate: 10,
    opacity: 0.52,
    blur: 0.8,
    hideMobile: true,
  },
  {
    src: "/images/icons/macos/hubspot.webp",
    alt: "HubSpot",
    size: 28,
    top: "2%",
    left: "49%",
    rotate: -8,
    opacity: 0.38,
    blur: 1.5,
    hideMobile: true,
  },
];

const mobileScale = (size: number): number => Math.round(size * 0.7);

const Constellation = <M>(h: H<M>): View.Content<M, never> =>
  h.div
    .class(
      "relative mt-8 aspect-square w-full max-w-2xl sm:mt-12 overflow-hidden sm:overflow-visible",
    )
    .style({
      background:
        "radial-gradient(circle at center, rgba(0, 187, 255, 0.05) 0%, transparent 60%)",
    })
    .children(
      h
        .el("style")
        .children(
          TOOL_ICONS.map(
            (icon) =>
              `[data-tool="${icon.alt}"]{width:${icon.size}px;height:${icon.size}px}@media (max-width: 639px){[data-tool="${icon.alt}"]{width:${mobileScale(icon.size)}px;height:${mobileScale(icon.size)}px}}`,
          ).join(""),
        ),
      h.div
        .class(
          "absolute left-1/2 top-1/2 z-10 -translate-x-1/2 -translate-y-1/2",
        )
        .children(
          h.img
            .attr("src", "/images/logos/macos.png")
            .attr("alt", "GAIA Logo")
            .attr("width", "120")
            .attr("height", "120")
            .attr("loading", "lazy")
            .class("rounded-[31px]")
            .style({ boxShadow: "0px 0px 120px 50px rgba(0, 187, 255, 0.2)" }),
        ),
      TOOL_ICONS.map((icon) =>
        h.div
          .key(icon.alt)
          .class(
            icon.hideMobile === true ? "absolute hidden sm:block" : "absolute",
          )
          .style({
            top: icon.top,
            left: icon.left,
            opacity: String(icon.opacity),
            filter: icon.blur > 0 ? `blur(${icon.blur}px)` : undefined,
          })
          .children(
            h.div.class("tool-icon-btn").children(
              h.img
                .attr("src", icon.src)
                .attr("alt", `${icon.alt} logo`)
                .attr("width", String(icon.size))
                .attr("height", String(icon.size))
                .attr("data-tool", icon.alt)
                .attr("loading", "lazy")
                .class("rounded-xl object-contain")
                .style({
                  transform: `rotate(${icon.rotate}deg)`,
                }),
            ),
          ),
      ),
    );

const TiredBoringAssistants = <M>(h: H<M>): View.Content<M, never> =>
  h.section
    .class(
      "relative flex flex-col items-center justify-center px-4 sm:px-6 py-12 sm:py-20",
    )
    .children(
      LargeHeader(h, {
        chipText: "Stop context-switching",
        heading: "Every tool. One assistant.",
        subHeading:
          "Plug in your stack once. GAIA takes action across Gmail, Slack, Notion, Calendar and 100+ more.",
      }),
      Constellation(h),
      h.a
        .attr("href", "/integrations")
        .class("mt-6 sm:mt-8")
        .children(
          h.button
            .class(
              "inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:bg-gradient-to-b before:to-transparent cursor-pointer transition-transform duration-200 active:scale-[0.96] subpixel-antialiased gap-2 h-10 px-4 py-2 rounded-xl before:rounded-xl hover:bg-[color:var(--hover-bg)] before:border-[color:var(--border)] before:from-[color:var(--gradient)] hover:opacity-80",
            )
            .style(BLUE_STYLE)
            .children(
              "See All Integrations",
              HomeGlyph(h, "CircleArrowRight02Icon", 20),
            ),
        ),
    );

// ---------------------------------------------------------------------------
// Bots showcase
// ---------------------------------------------------------------------------

const BOTS_PLATFORMS = [
  {
    id: "whatsapp",
    name: "WhatsApp",
    icon: "/images/icons/macos/whatsapp.webp",
  },
  {
    id: "telegram",
    name: "Telegram",
    icon: "/images/icons/macos/telegram.webp",
  },
  { id: "slack", name: "Slack", icon: "/images/icons/macos/slack.webp" },
  { id: "discord", name: "Discord", icon: "/images/icons/macos/discord.webp" },
  {
    id: "imessage",
    name: "iMessage",
    icon: "/images/icons/macos/imessage.webp",
  },
] as const;

const BOTS_MESSAGES: readonly ChatMessage[] = [
  {
    from: "them",
    text: "morning ☀️ you've got 4 back to back from 9.30, plus that investor draft you flagged yesterday",
    time: "9:02",
  },
];

const PlatformChip = <M>(
  h: H<M>,
  platform: (typeof BOTS_PLATFORMS)[number],
  active: boolean,
): View.Content<M, never> =>
  h.div
    .key(platform.id)
    .attr("role", "tab")
    .attr("aria-selected", active ? "true" : "false")
    .class(
      active
        ? "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-2 h-8 text-medium rounded-full bg-primary text-primary-foreground cursor-pointer select-none"
        : "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-2 h-8 text-medium rounded-full bg-default/40 text-default-700 cursor-pointer select-none",
    )
    .children(
      h.img
        .attr("src", platform.icon)
        .attr("alt", "")
        .attr("width", "20")
        .attr("height", "20")
        .attr("aria-hidden", "true")
        .class("max-h-[80%] h-5 w-5 shrink-0 rounded"),
      h.span
        .class("flex-1 text-inherit font-normal px-2")
        .children(platform.name),
    );

const PrimaryPlatformCta = <M>(h: H<M>): View.Content<M, never> =>
  h.button
    .attr("type", "button")
    .class(
      "inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:bg-gradient-to-b before:to-transparent cursor-pointer transition-transform duration-200 active:scale-[0.96] subpixel-antialiased gap-2 px-4 py-2 h-10 rounded-full pr-4 pl-1.5 before:rounded-full hover:bg-[color:var(--hover-bg)] before:border-[color:var(--border)] before:from-[color:var(--gradient)] hover:opacity-80",
    )
    .style(BLUE_STYLE)
    .children(
      h.span
        .class("flex items-center gap-2")
        .children(
          h.img
            .attr("src", "/images/icons/macos/whatsapp.webp")
            .attr("alt", "")
            .attr("width", "28")
            .attr("height", "28")
            .attr("aria-hidden", "true")
            .class("h-7 w-7 shrink-0 rounded"),
          "Message on WhatsApp",
          HomeGlyph(h, "CircleArrowRight02Icon", 18),
        ),
    );

const CTAGroup = <M>(h: H<M>): View.Content<M, never> =>
  h.div
    .class(
      "relative flex w-[390px] max-w-full items-center justify-center sm:w-[429px]",
    )
    .children(
      h.div
        .class(
          "-left-24 -translate-y-1/2 absolute top-1/2 flex items-center gap-2",
        )
        .children(
          h.button
            .attr("type", "button")
            .attr("aria-label", "Previous platform")
            .class(
              "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 text-small gap-2 rounded-full px-0 !gap-0 transition-transform-colors-opacity motion-reduce:transition-none bg-default/40 text-default-700 min-w-10 w-10 h-10 data-[hover=true]:opacity-hover p-0 text-zinc-500 transition-colors hover:text-zinc-200",
            )
            .children(HomeGlyph(h, "ArrowLeft02Icon", 24)),
          h.button
            .attr("type", "button")
            .attr("aria-label", "Next platform")
            .class(
              "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 text-small gap-2 rounded-full px-0 !gap-0 transition-transform-colors-opacity motion-reduce:transition-none bg-default/40 text-default-700 min-w-10 w-10 h-10 data-[hover=true]:opacity-hover p-0 text-zinc-500 transition-colors hover:text-zinc-200",
            )
            .children(HomeGlyph(h, "ArrowRight02Icon", 24)),
        ),
      PrimaryPlatformCta(h),
    );

const BotsShowcase = <M>(h: H<M>): View.Content<M, never> =>
  h.section
    .class(
      "relative flex w-full flex-col items-center px-4 py-20 sm:px-6 sm:py-24 lg:px-8",
    )
    .children(
      h.div.class("flex w-full max-w-6xl flex-col items-center gap-8").children(
        LargeHeader(h, {
          chipText: "Available everywhere",
          heading: "Reach GAIA from anywhere",
          subHeading:
            "No new app to learn. Just open the one you already have open.",
        }),
        h.div.class("w-full").children(
          h.div.class("flex w-full flex-col items-center gap-8").children(
            h.div
              .attr("role", "tablist")
              .attr("aria-label", "Choose a platform")
              .class("flex flex-wrap items-center justify-center gap-2")
              .children(
                BOTS_PLATFORMS.map((platform, index) =>
                  PlatformChip(h, platform, index === 0),
                ),
              ),
            h.div.children(
              h.div.class("relative isolate sm:pb-[82px]").children(
                h.div
                  .attr("aria-hidden", "true")
                  .class(
                    "-z-10 pointer-events-none absolute -inset-x-[28rem] -inset-y-[20rem]",
                  )
                  .style({
                    backgroundImage:
                      "radial-gradient(closest-side, rgba(0,187,255,0.7), rgba(0,187,255,0.25) 35%, rgba(0,187,255,0.06) 65%, transparent 80%)",
                    filter: "blur(18px)",
                  }),
                WhatsAppPhone(
                  h,
                  WhatsAppDemo(h, {
                    title: "GAIA",
                    messages: BOTS_MESSAGES,
                  }),
                ),
              ),
            ),
            h.div
              .class("relative flex w-full justify-center pt-2")
              .children(
                h.div
                  .attr("aria-hidden", "false")
                  .class("opacity-100")
                  .children(CTAGroup(h)),
              ),
          ),
        ),
      ),
    );

// ---------------------------------------------------------------------------
// Use cases
// ---------------------------------------------------------------------------

const UseCasesSectionLanding = <M>(
  h: H<M>,
  useCases: HomeProps["useCases"],
): View.Content<M, never> => {
  const featured = useCases
    .filter((useCase) => useCase.categories.includes("featured"))
    .slice(0, 6);
  const categories = [
    "featured",
    ...Array.from(new Set(useCases.flatMap((useCase) => useCase.categories)))
      .filter((category) => category !== "featured")
      .toSorted((a, b) => a.localeCompare(b)),
  ];

  return h.div
    .class(
      "relative flex flex-col items-center justify-start px-4 py-16 sm:px-6 sm:py-24",
    )
    .children(
      h.div
        .class(
          "relative z-1 flex w-full max-w-7xl flex-col items-center justify-center p-4 sm:p-6 lg:p-7 gap-10",
        )
        .children(
          settleText(h, {
            text: "If you do it, GAIA can automate it",
            as: "h3",
            className: "text-4xl font-serif font-normal!",
          }),
          h.div
            .class("max-w-5xl")
            .children(HomeUseCaseGrid(h, { useCases: featured, categories })),
          h.div.class("mt-2 flex flex-col gap-3 sm:flex-row").children(
            h.a
              .attr("href", "/use-cases")
              .children(
                h.button
                  .class(
                    "inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:bg-gradient-to-b before:to-transparent cursor-pointer transition-transform duration-200 active:scale-[0.96] subpixel-antialiased h-10 px-4 py-2 rounded-xl before:rounded-xl hover:scale-105 gap-1 hover:bg-[color:var(--hover-bg)] before:border-[color:var(--border)] before:from-[color:var(--gradient)] hover:opacity-80",
                  )
                  .style(BLUE_STYLE)
                  .children("View More"),
              ),
            SignedUpCta(h, {
              tone: "white",
              className: CTA_CLASS.white,
              text: "Who it's for",
              href: "/for",
            }),
          ),
        ),
    );
};

// ---------------------------------------------------------------------------
// Open source
// ---------------------------------------------------------------------------

const ContributorsStrip = <M>(
  h: H<M>,
  contributors: HomeProps["contributors"],
): View.Content<M, never> => {
  if (contributors === null) {
    return h.div
      .class("flex items-center gap-2")
      .children(
        h.div.class(
          "h-6 w-6 animate-spin rounded-full border-2 border-zinc-600 border-t-white sm:h-8 sm:w-8",
        ),
        h.span
          .class("text-sm text-zinc-400 sm:text-base")
          .children(CONTRIBUTORS_FALLBACK),
      );
  }

  const remaining = contributors.total;

  return h.div
    .attr("role", "group")
    .class(
      "flex flex-wrap justify-center max-w-xs sm:max-w-none items-center justify-center h-auto w-max",
    )
    .children(
      contributors.avatars.map((contributor, index) =>
        h.a
          .key(contributor.login)
          .attr("href", contributor.href)
          .attr("target", "_blank")
          .class(
            `flex relative justify-center items-center box-border overflow-hidden align-middle z-0 outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 w-10 h-10 text-tiny bg-default text-default-foreground rounded-full ring-2 ring-offset-2 ring-offset-background dark:ring-offset-background-dark ring-default ${index === 0 ? "ms-0" : "-ms-2"}`,
          )
          .children(
            h.img
              .attr("src", contributor.avatarUrl)
              .attr("alt", contributor.login)
              .attr("data-slot", "img")
              .attr("data-loaded", "true")
              .class(
                "flex object-cover w-full h-full transition-opacity !duration-500 opacity-100",
              ),
          ),
      ),
      remaining > 0
        ? h.p
            .class("ms-2 text-small font-medium text-foreground text-nowrap")
            .children(`+${remaining} others`)
        : null,
    );
};

const OpenSource = <M>(
  h: H<M>,
  contributors: HomeProps["contributors"],
): View.Content<M, never> =>
  h.div
    .attr("id", "opensource-section")
    .class(
      "flex flex-col items-center justify-center gap-10 px-4 sm:px-6 lg:px-8",
    )
    .children(
      h.div
        .class(
          "flex w-full max-w-7xl flex-col items-center justify-center rounded-2xl bg-gradient-to-b from-zinc-900 to-zinc-950 px-4 py-6 outline-1 outline-zinc-900 sm:rounded-3xl sm:p-8 lg:rounded-4xl lg:p-10",
        )
        .children(
          LargeHeader(h, {
            heading: "Your data stays yours",
            subHeading:
              "GAIA is fully open source. Run it on your own server, audit every line of code, and never worry about your data being sold or misused.",
          }),
          h.div
            .class("flex -space-x-8 sm:-space-x-12 lg:-space-x-16")
            .children(
              h.img
                .attr("src", "/images/icons/docker3d.webp")
                .attr("alt", "Docker Logo")
                .attr("width", "200")
                .attr("height", "200")
                .attr("loading", "lazy")
                .class(
                  "relative z-[1] h-24 w-24 -rotate-10 sm:h-32 sm:w-32 lg:h-48 lg:w-48 xl:h-[200px] xl:w-[200px]",
                ),
              h.img
                .attr("src", "/images/icons/github3d.webp")
                .attr("alt", "GitHub Logo")
                .attr("width", "200")
                .attr("height", "200")
                .attr("loading", "lazy")
                .class(
                  "relative z-[2] h-24 w-24 rotate-3 sm:h-32 sm:w-32 lg:h-48 lg:w-48 xl:h-[200px] xl:w-[200px]",
                ),
            ),
          h.div
            .class(
              "flex w-full flex-col items-center gap-3 pt-4 sm:gap-4 sm:pt-6",
            )
            .children(
              h.h3
                .class(
                  "w-full text-center text-base font-medium text-zinc-300 sm:text-lg",
                )
                .children("Built by engineers who use it every day"),
              ContributorsStrip(h, contributors),
            ),
          h.div
            .class(
              "flex w-full flex-col gap-3 pt-6 sm:w-auto sm:flex-row sm:pt-8 lg:pt-10",
            )
            .children(
              h.a
                .attr("href", "https://docs.heygaia.io")
                .class("w-full sm:w-auto")
                .children(
                  h.button
                    .class(CTA_CLASS.dark)
                    .style(DARK_STYLE)
                    .children(
                      "Read Docs",
                      HomeGlyph(h, "ArrowRight01Icon", 24, "w-[15px]"),
                    ),
                ),
              h.a
                .attr("href", "https://github.com/theexperiencecompany/gaia")
                .class("w-full sm:w-auto")
                .children(
                  h.button
                    .class(
                      "inline-flex items-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:bg-gradient-to-b before:to-transparent cursor-pointer transition-transform duration-200 active:scale-[0.96] subpixel-antialiased gap-2 h-10 px-4 py-2 w-full justify-center rounded-xl before:rounded-xl hover:scale-110 sm:w-auto hover:bg-[color:var(--hover-bg)] before:border-[color:var(--border)] before:from-[color:var(--gradient)] hover:opacity-80",
                    )
                    .style(BLUE_STYLE)
                    .children(
                      "Star on GitHub",
                      h.svg
                        .attr("width", "17")
                        .attr("height", "17")
                        .attr("viewBox", "0 0 15 15")
                        .attr("fill", "none")
                        .attr("xmlns", "http://www.w3.org/2000/svg")
                        .children(
                          h.path
                            .attr(
                              "d",
                              "M7.22303 0.665992C7.32551 0.419604 7.67454 0.419604 7.77702 0.665992L9.41343 4.60039C9.45663 4.70426 9.55432 4.77523 9.66645 4.78422L13.914 5.12475C14.18 5.14607 14.2878 5.47802 14.0852 5.65162L10.849 8.42374C10.7636 8.49692 10.7263 8.61176 10.7524 8.72118L11.7411 12.866C11.803 13.1256 11.5206 13.3308 11.2929 13.1917L7.6564 10.9705C7.5604 10.9119 7.43965 10.9119 7.34365 10.9705L3.70718 13.1917C3.47945 13.3308 3.19708 13.1256 3.25899 12.866L4.24769 8.72118C4.2738 8.61176 4.23648 8.49692 4.15105 8.42374L0.914889 5.65162C0.712228 5.47802 0.820086 5.14607 1.08608 5.12475L5.3336 4.78422C5.44573 4.77523 5.54342 4.70426 5.58662 4.60039L7.22303 0.665992Z",
                            )
                            .attr("fill", "currentColor"),
                        ),
                    ),
                ),
            ),
          h.p
            .class("text-sm text-zinc-500 text-center pt-4")
            .children(
              "Considering self-hosted alternatives? ",
              h.a
                .attr("href", "/compare/openclaw")
                .class(
                  "text-zinc-400 underline underline-offset-2 hover:text-zinc-200 transition-colors",
                )
                .children("GAIA vs OpenClaw."),
            ),
        ),
    );

// ---------------------------------------------------------------------------
// Pricing
// ---------------------------------------------------------------------------

const TAB_LIST =
  "relative flex p-1 h-fit gap-2 items-center flex-nowrap overflow-x-scroll scrollbar-hide bg-default-100 rounded-full";
const TAB_BUTTON =
  "z-0 w-full px-3 py-1 flex group relative justify-center items-center cursor-pointer transition-opacity tap-highlight-transparent data-[disabled=true]:cursor-not-allowed data-[disabled=true]:opacity-30 data-[hover-unselected=true]:opacity-disabled outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 h-9 text-medium rounded-full";
const TAB_SELECTED = "bg-background dark:bg-default shadow-small";
const TAB_CONTENT =
  "relative z-10 whitespace-nowrap transition-colors text-default-500 group-data-[selected=true]:text-default-foreground";
const CHIP_PRIMARY =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-6 text-tiny rounded-full bg-primary text-primary-foreground";
const CHIP_CONTENT = "flex-1 text-inherit font-normal px-1";

const BillingTabs = <M>(
  h: H<M>,
  savingsLabel: string | null,
): View.Content<M, never> =>
  h.div
    .attr("data-slot", "base")
    .class("inline-flex")
    .attr("aria-label", "Billing period")
    .children(
      h.div
        .attr("data-slot", "tabList")
        .attr("role", "tablist")
        .attr("aria-orientation", "horizontal")
        .attr("aria-label", "Billing period")
        .class(TAB_LIST)
        .children(
          h.button
            .attr("type", "button")
            .attr("role", "tab")
            .attr("data-key", "monthly")
            .attr("data-selected", "true")
            .attr("data-slot", "tab")
            .attr("tabindex", "0")
            .attr("id", "billing-tab-monthly")
            .attr("aria-selected", "true")
            .class(`${TAB_BUTTON} ${TAB_SELECTED}`)
            .children(
              h.div
                .attr("data-slot", "tabContent")
                .class(TAB_CONTENT)
                .children("Monthly"),
            ),
          h.button
            .attr("type", "button")
            .attr("role", "tab")
            .attr("data-key", "yearly")
            .attr("data-selected", "false")
            .attr("data-slot", "tab")
            .attr("tabindex", "-1")
            .attr("id", "billing-tab-yearly")
            .attr("aria-selected", "false")
            .class(TAB_BUTTON)
            .children(
              h.div
                .attr("data-slot", "tabContent")
                .class(TAB_CONTENT)
                .children(
                  savingsLabel === null
                    ? "Yearly"
                    : h.div
                        .class("flex items-center gap-2")
                        .children(
                          "Yearly",
                          h.div
                            .class(CHIP_PRIMARY)
                            .children(
                              h.span.class(CHIP_CONTENT).children(savingsLabel),
                            ),
                        ),
                ),
            ),
        ),
    );

const PricingSection = <M>(
  h: H<M>,
  options: {
    readonly plans: readonly PricingPlan[];
    readonly advertisedMonthly: HomeProps["advertisedMonthly"];
  },
): View.Content<M, never> => {
  const dailyPrice = getDailyPrice(options.advertisedMonthly.amount);
  const headingLine = `${formatWholeOrCents(dailyPrice, options.advertisedMonthly.currency)} a day to never work again.`;

  return h.section
    .class("flex w-full flex-col items-center px-4 py-16 sm:px-6 sm:py-24")
    .children(
      h.div
        .class("flex max-w-(--breakpoint-xl) flex-col items-center text-center")
        .children(
          h.div
            .class("flex w-full gap-1 items-center justify-center")
            .children(
              h.div.class("text-primary uppercase mb-2").children("Pricing"),
            ),
          h.h2
            .class(
              "relative z-2 my-2 text-4xl font-medium sm:text-5xl md:text-7xl font-serif! text-center",
            )
            .children(headingLine),
          h.div
            .class(
              "max-w-(--breakpoint-md) text-base sm:text-xl text-zinc-400 font-light text-center",
            )
            .children("The cheapest hire you'll ever make."),
        ),
      h.div.class("mt-8 flex w-full flex-col items-center gap-6").children(
        BillingTabs(h, billingSavingsLabel(options.plans)),
        HomePricingCards(h, options.plans),
        h.a
          .attr("href", "/pricing")
          .class(
            "-my-1 flex items-center gap-1 py-1 text-sm text-zinc-400 transition hover:text-zinc-200",
          )
          .children(
            "Compare plans in detail",
            HomeGlyph(h, "ArrowRight02Icon", 16),
          ),
      ),
    );
};

// ---------------------------------------------------------------------------
// FAQ
// ---------------------------------------------------------------------------

const ACCORDION_TRIGGER =
  "flex flex-1 cursor-pointer items-center justify-between py-4 transition-all [&[data-state=open]>svg]:rotate-0 min-h-7 w-full px-2 pb-1 pt-0 text-xs font-normal text-zinc-600 hover:text-zinc-600 hover:no-underline";
const ACCORDION_INDICATOR =
  "text-default-400 transition-transform rotate-0 data-[open=true]:-rotate-90 rtl:-rotate-180 rtl:data-[open=true]:-rotate-90";

const FaqAccordionItem = <M>(
  h: H<M>,
  faq: HomeFaq,
  index: number,
  isOpen: boolean,
): View.Content<M, never> => {
  const triggerId = `home-faq-trigger-${index}`;
  const regionId = `home-faq-region-${index}`;

  return h.div
    .key(faq.question)
    .attr("data-open", isOpen ? "true" : undefined)
    .attr("data-state", isOpen ? "open" : "closed")
    .attr("data-orientation", "vertical")
    .attr("data-slot", "base")
    .attr("aria-label", faq.question)
    .children(
      h.h2
        .attr("data-open", isOpen ? "true" : undefined)
        .attr("data-state", isOpen ? "open" : "closed")
        .attr("data-orientation", "vertical")
        .attr("data-slot", "heading")
        .class("font-normal")
        .children(
          h.button
            .attr("data-open", isOpen ? "true" : undefined)
            .attr("data-state", isOpen ? "open" : "closed")
            .attr("data-orientation", "vertical")
            .attr("data-slot", "trigger")
            .attr("type", "button")
            .attr("tabindex", "0")
            .attr("id", triggerId)
            .attr("aria-expanded", isOpen ? "true" : "false")
            .attr("aria-controls", isOpen ? regionId : undefined)
            .class(ACCORDION_TRIGGER)
            .children(
              h.div
                .class("flex-1 flex flex-col text-start cursor-pointer")
                .children(
                  h.span
                    .attr("data-open", isOpen ? "true" : undefined)
                    .attr("data-slot", "title")
                    .class("text-foreground text-lg sm:text-2xl")
                    .children(faq.question),
                ),
              h.span
                .attr("aria-hidden", "true")
                .attr("data-open", isOpen ? "true" : undefined)
                .attr("data-slot", "indicator")
                .class(ACCORDION_INDICATOR)
                .children(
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
                    ),
                ),
            ),
        ),
      h.section.children(
        h.div
          .attr("hidden", isOpen ? undefined : "true")
          .attr("data-open", isOpen ? "true" : undefined)
          .attr("data-state", isOpen ? "open" : "closed")
          .attr("data-orientation", "vertical")
          .attr("data-slot", "content")
          .class(
            "py-2 text-base sm:text-xl max-w-full sm:max-w-[60%] text-foreground-500 font-light mb-6",
          )
          .attr("role", "region")
          .attr("id", regionId)
          .attr("aria-labelledby", triggerId)
          .children(h.span.class("select-text").children(faq.answer)),
      ),
    );
};

const FAQAccordion = <M>(
  h: H<M>,
  faqs: readonly HomeFaq[],
): View.Content<M, never> =>
  h.div
    .class(
      "relative flex h-fit w-full items-center justify-center px-2 py-8 sm:px-4",
    )
    .children(
      h.div.class("relative z-1 w-full max-w-7xl px-0 py-4 sm:p-8").children(
        h.div
          .class("mb-10 flex w-full flex-col items-start justify-center gap-3")
          .children(
            h.span
              .class("font-serif text-4xl sm:text-5xl lg:text-7xl font-medium")
              .children("FAQ"),
          ),
        h.div
          .class("cursor-pointer p-0!")
          .attr("data-orientation", "vertical")
          .children(
            faqs.map((faq, index) =>
              FaqAccordionItem(h, faq, index, index === 0),
            ),
          ),
      ),
    );

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const HomePageDef = Html.component({
  name: "MarketingHomePage",
  props: HomeProps,
  model: HomeModel,
  message: HomeMessage,
});

export const HomePageNoDeps = HomePageDef.make({
  init: () => ({}),

  update: {
    NothingChanged: ($) => $.model,
  },

  /**
   * React's `client.tsx` wraps every section in one `relative overflow-hidden`
   * box; the branch owns that box and appends `FinalSection` inside it.
   */
  view: (h) =>
    h.div.class("contents").children(
      Hero(h, h.props.latestRelease),
      DemoSection(h),
      h.div.children(
        RunsYourDay(h),
        TiredBoringAssistants(h),
        Workflows(h),
        Memory(h),
        BotsShowcase(h),
        UseCasesSectionLanding(h, h.props.useCases),
        OpenSource(h, h.props.contributors),
        PricingSection(h, {
          plans: h.props.plans,
          advertisedMonthly: h.props.advertisedMonthly,
        }),
        FAQAccordion(h, h.props.faqs),
      ),
    ),
});

/** Nothing to provide: the page reads its content from props. */
export const HomePage = HomePageNoDeps;

import { UiSchema, type View } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";
import { FaqAccordion, FaqItemSchema } from "./detailSections";
import { FEATURE_DETAIL_GLYPHS } from "./featureDetailIcons";
import {
  FEATURE_GLYPHS,
  type FeatureGlyphName,
  type FeatureGlyphPath,
} from "./featuresIcons";

/**
 * `/features/[slug]`, ported 1:1 from
 * `apps/web/src/features/landing/components/features/FeatureDetailClient.tsx`,
 * `shared/GetStartedButton.tsx`, `FeatureIcon.tsx`, `FeatureDemoWrapper.tsx`
 * and the FAQ accordion.
 *
 * The route resolves the feature, its category colour and its related cards,
 * then hands the same snapshot to both branches. `JsonLd`, the landing shell
 * and `FinalSection` stay React around the page.
 *
 * `motion`'s entrance animations render the settled frame (opacity 1, no
 * translate). `next/image` becomes a plain `<img>` at the same src and box;
 * `next/link` becomes the `<a href>` it renders. The demo is the email
 * transcript's settled frame: every message is visible, and the transient
 * "thinking" row is gone by then. Demos for other slugs are not ported, so
 * the route keeps the React page for them (see the route's `PORTED_DEMOS`).
 */

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

const BenefitSchema = Schema.Struct({
  icon: Schema.String,
  title: Schema.String,
  description: Schema.String,
});

const HowItWorksStepSchema = Schema.Struct({
  number: Schema.String,
  title: Schema.String,
  description: Schema.String,
});

const UseCaseSchema = Schema.Struct({
  title: Schema.String,
  description: Schema.String,
});

const RelatedFeatureSchema = Schema.Struct({
  slug: Schema.String,
  title: Schema.String,
  tagline: Schema.String,
  icon: Schema.String,
  iconColor: Schema.String,
  iconBg: Schema.String,
});

const FeatureDetailProps = Schema.Struct({
  category: Schema.String,
  categoryColor: Schema.Struct({
    icon: Schema.String,
    bg: Schema.String,
  }),
  title: Schema.String,
  headline: Schema.String,
  subheadline: Schema.String,
  benefits: Schema.Array(BenefitSchema),
  /** `null` when the feature has no `howItWorks` array. */
  howItWorks: Schema.NullOr(Schema.Array(HowItWorksStepSchema)),
  useCases: Schema.NullOr(Schema.Array(UseCaseSchema)),
  faqs: Schema.NullOr(Schema.Array(FaqItemSchema)),
  related: Schema.Array(RelatedFeatureSchema),
  /** The React page's `feature.demoComponent`; only "email" is ported. */
  demoComponent: Schema.String,
  hero: Schema.Struct({
    src: Schema.String,
    width: Schema.Number,
    height: Schema.Number,
  }),
});

export type FeatureDetailProps = typeof FeatureDetailProps.Type;

const FeatureDetailModel = Schema.Struct({
  openQuestion: Schema.NullOr(Schema.String),
});

export type FeatureDetailModel = typeof FeatureDetailModel.Type;

export const FeatureDetailMessage = UiSchema.TaggedEnum({
  PressedQuestion: { question: Schema.String },
});

type DetailH = H<typeof FeatureDetailMessage.Type>;

// ---------------------------------------------------------------------------
// Classes
// ---------------------------------------------------------------------------

const HERO_BACKDROP_IMAGE =
  "pointer-events-none absolute inset-0 h-full w-full object-cover select-none";
const HERO_FADE =
  "pointer-events-none absolute bottom-0 inset-x-0 h-40 bg-gradient-to-b from-transparent to-background";
const BACK_LINK =
  "flex items-center gap-1 py-1 text-xs text-zinc-500 transition-colors hover:text-zinc-300";
const HERO_TEXT = "relative z-10 py-12 max-w-3xl mx-auto px-6 text-center";
const HERO_EYEBROW = "text-xs uppercase tracking-widest mb-4 font-medium";
const HERO_TITLE =
  "font-serif text-5xl md:text-6xl lg:text-7xl font-normal text-white mb-6 leading-[1.1]";
const HERO_COPY =
  "text-lg md:text-xl font-light leading-relaxed text-white/80 max-w-2xl mx-auto mb-10";
const HERO_DEMO = "relative z-10 max-w-4xl mx-auto px-6 pb-20";
const DEMO_OUTER = "rounded-3xl bg-zinc-800 p-4";
const DEMO_INNER = "rounded-3xl bg-zinc-900 p-4 md:p-6";

const SECTION_LABEL =
  "mb-4 text-xs font-medium uppercase tracking-widest text-primary";
const SECTION_HEADING =
  "font-serif mb-4 text-4xl font-normal text-white md:text-5xl";
const SECTION_SUBTITLE =
  "mb-12 text-base font-light leading-relaxed text-zinc-400";

const BENEFITS_SECTION = "max-w-6xl mx-auto px-6 py-20 text-center";
const BENEFIT_CARD = "rounded-2xl bg-zinc-800 p-6";
const BENEFIT_TILE =
  "rounded-xl p-2 w-9 h-9 mb-4 flex items-center justify-center";
const BENEFIT_TITLE = "text-sm font-medium text-zinc-100 mb-2";
const BENEFIT_COPY = "text-sm font-light text-zinc-400 leading-relaxed";

const STEPS_SECTION = "max-w-4xl mx-auto px-6 py-20 text-center";
const STEPS_GRID = "grid grid-cols-1 md:grid-cols-3 gap-6 text-left";
const STEP_NUMBER = "text-4xl font-mono text-zinc-700";
const STEP_TITLE = "text-sm font-medium text-zinc-100";
const STEP_COPY = "text-sm font-light text-zinc-400";

const USE_CASES_SECTION = "max-w-6xl mx-auto px-6 py-20 text-center";
const USE_CASE_CARD = "rounded-2xl bg-zinc-800 p-6";

const FAQ_SECTION = "max-w-3xl mx-auto px-6 py-20 text-center";

const RELATED_SECTION = "max-w-6xl mx-auto px-6 py-20 text-center";
const RELATED_CARD =
  "rounded-2xl bg-zinc-800 p-6 hover:bg-zinc-700 transition-colors";
const RELATED_TITLE = "text-sm font-medium text-zinc-100 mb-1";
const RELATED_TAGLINE = "text-xs font-light text-zinc-500 leading-relaxed";

// `RaisedButton` with `color="#000000"` and the call site's
// "text-base h-12 rounded-2xl", the same flat black treatment as `/features`.
const CTA_BUTTON =
  "before:hidden inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground hover:bg-primary/90 border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:border-white/40 before:bg-gradient-to-b before:from-white/20 before:to-transparent cursor-pointer transition-transform active:scale-[0.96] subpixel-antialiased gap-2 px-4 py-2 text-base h-12 rounded-2xl before:rounded-xl duration-400 ease-out group shadow-black hover:scale-110";
const CTA_STYLE = {
  background: "linear-gradient(to bottom, #444, #000)",
  borderColor: "#111113",
  color: "#ffffff",
  boxShadow: "none",
} as const;

// ChatDemo / EmailDemo, copied from the React components' resting classes.
const CHAT =
  "flex h-full flex-col overflow-hidden rounded-3xl bg-zinc-900 p-3 sm:p-5 text-left";
const CHAT_SCROLL =
  "flex min-h-0 flex-1 flex-col space-y-1 overflow-y-auto no-scrollbar ";
const USER_ROW = "mb-3 flex items-end justify-end gap-3";
const USER_BUBBLE = "imessage-bubble imessage-from-me select-none text-sm";
const USER_GUTTER = "w-[35px] shrink-0";
const BOT_ROW = "relative mb-3 flex items-end gap-3 undefined";
const BOT_AVATAR = "relative z-[1] w-[35px]";
const BOT_AVATAR_IMAGE = "rounded-full";
const BOT_BUBBLE = "imessage-bubble imessage-from-them text-white";
const TOOLS_ROW = "mb-2 pl-[47px]";
const TOOLS_BUTTON =
  "flex cursor-pointer items-center gap-2 py-1 transition-colors text-zinc-500 hover:text-white";
const TOOLS_STACK = "flex items-center -space-x-2";
const TOOL_ICON_SLOT = "relative flex h-7 w-7 items-center justify-center";
const TOOL_ICON_BG = "relative rounded-lg p-1";
const TOOL_ICON_BG_FILL = "absolute inset-0 rounded-lg bg-zinc-700";
const TOOL_ICON = "relative";
const TOOL_ICON_IMAGE = "aspect-square rounded-[18%] object-contain";
const TOOLS_COUNT = "text-xs font-medium";
const CHEVRON = "transition-transform duration-200";

const CARD_ROW = "mb-3 pl-[47px]";
const CARD = "rounded-2xl bg-zinc-800 p-4 w-fit min-w-[400px]";
const CARD_HEADER = "mb-3 flex items-center gap-2";
const CARD_HEADER_LABEL = "text-[11px] font-medium text-zinc-400";
const CARD_BODY = "space-y-2";
const EMAIL_ROW = "rounded-2xl bg-zinc-900 p-3";
const EMAIL_TOP = "flex items-center justify-between gap-2 mb-1";
const EMAIL_SENDER = "text-sm font-medium text-zinc-200";
const EMAIL_URGENT =
  "text-[10px] font-medium rounded-full bg-red-400/10 text-red-400 px-2 py-0.5";
const EMAIL_SUBJECT = "text-xs text-zinc-400";
const EMAIL_PREVIEW = "text-xs text-zinc-500 mt-0.5";

const DRAFT_HEADER = "mb-3 flex items-center gap-2";
const DRAFT_BODY = "rounded-2xl bg-zinc-900 p-3 space-y-2";
const DRAFT_ROW = "flex items-baseline gap-2";
const DRAFT_LABEL = "text-xs text-zinc-500 w-14 shrink-0";
const DRAFT_VALUE = "text-sm text-zinc-200";
const DRAFT_RULE = "border-t border-zinc-800 pt-2";
const DRAFT_COPY = "text-xs text-zinc-400 leading-relaxed";

const WALLPAPER_ALT = "";
const LOGO = "/images/logos/logo.webp";
const GMAIL_ICON = "/images/icons/gmail.webp";

// EmailDemo's copy, copied from `demos/EmailDemo.tsx`.
const EMAIL_TOOLS = [
  {
    category: "gmail",
    name: "list_messages",
    message: "Fetching unread emails",
  },
  {
    category: "gmail",
    name: "get_message",
    message: "Reading urgent email from Sequoia",
  },
] as const;

const EMAIL_SUMMARIES = [
  {
    id: "es-1",
    sender: "Sequoia Capital",
    subject: "Series A follow-up",
    preview: "Wants to schedule a call next week to discuss the round",
    urgency: "urgent",
  },
  {
    id: "es-2",
    sender: "David Kim (CTO)",
    subject: "Prod outage: needs decision",
    preview: "Deployment blocker requires your approval before EOD",
    urgency: "urgent",
  },
  {
    id: "es-3",
    sender: "Acme Corp",
    subject: "Enterprise contract renewal",
    preview: "Renewal docs attached, legal review requested by Friday",
    urgency: "normal",
  },
] as const;

const EMAIL_USER_MESSAGE =
  "Summarize my top 3 unread emails and draft a reply to the most urgent one";
const EMAIL_ASSISTANT_MESSAGE =
  "The most urgent is from Sequoia: they want to schedule a Series A call next week. I've drafted a reply for you.";

// ---------------------------------------------------------------------------
// Icons
// ---------------------------------------------------------------------------

const glyphPaths = (name: string): readonly FeatureGlyphPath[] =>
  FEATURE_DETAIL_GLYPHS[name] ??
  FEATURE_GLYPHS[name as FeatureGlyphName] ??
  FEATURE_GLYPHS[
    (FEATURE_ICON_ALIASES[name] ?? "ZapIcon") as FeatureGlyphName
  ] ??
  FEATURE_GLYPHS.ZapIcon;

/**
 * `FeatureIcon`'s alias map for the names today's feature catalogue and its
 * related rows use. Unknown names fall back to `ZapIcon`, as the React
 * component does.
 */
const FEATURE_ICON_ALIASES: Readonly<Record<string, string>> = {
  Notification01Icon: "NotificationIcon",
  Notification02Icon: "NotificationIcon",
  Calendar01Icon: "Calendar03Icon",
  Calendar02Icon: "Calendar03Icon",
  LightningIcon: "FlashIcon",
  Zap01Icon: "ZapIcon",
  RefreshIcon: "RepeatIcon",
  GlobalIcon: "GlobeIcon",
  Bookmark01Icon: "BookmarkAdd01Icon",
};

/** `FeatureIcon`: a coloured span around one gaia-icons glyph. */
const FeatureGlyph = <M>(
  h: H<M>,
  name: string,
  size = 18,
  color = "#00bbff",
): View.Content<M, never> =>
  h.span
    .style({ color, display: "flex", alignItems: "center" })
    .children(Glyph(h, name, size));

const Glyph = <M>(
  h: H<M>,
  name: string,
  size: number,
  width?: number,
  height?: number,
) => {
  const base = h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", String(width ?? size))
    .attr("height", String(height ?? size))
    .attr("viewBox", "0 0 24 24")
    .attr("fill", "currentColor")
    .attr("stroke", "none")
    .attr("stroke-width", "0")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round");

  return base.children(
    glyphPaths(name).map((path, index) => {
      const element = h.path
        .key(String(index))
        .attr("d", path.d)
        .attr("fill", "currentColor");
      return path.fillRule === undefined
        ? element
        : element.attr("fill-rule", path.fillRule);
    }),
  );
};

/** The demo's `ChevronDown` from `components/shared/icons`. */
const ChevronDown = <M>(h: H<M>) =>
  h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", "14")
    .attr("height", "14")
    .attr("viewBox", "0 0 24 24")
    .attr("fill", "none")
    .attr("stroke", "currentColor")
    .attr("stroke-width", "2")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .class(CHEVRON)
    .children(h.path.attr("d", "m6 9 6 6 6-6"));

/** `getToolCategoryIcon`'s image branch for one known raster logo. */
const ToolLogo = <M>(h: H<M>, src: string, name: string, displaySize: number) =>
  h.img
    .attr("alt", `${name} Icon`)
    .attr("width", String(displaySize * 3))
    .attr("height", String(displaySize * 3))
    .attr("src", src)
    .class(TOOL_ICON_IMAGE)
    .style({ width: `${displaySize}px`, height: `${displaySize}px` });

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

const GetStartedButton = <M>(h: H<M>) =>
  h.div
    .class("relative z-2 flex flex-col items-center gap-4 group")
    .children(
      h.a
        .attr("href", "/signup")
        .children(
          h.button
            .style(CTA_STYLE)
            .class(CTA_BUTTON)
            .children(h.span.class("px-3").children("Get started")),
        ),
    );

const SectionLabel = <M>(h: H<M>, copy: string) =>
  h.p.class(SECTION_LABEL).children(copy);

const SectionHeading = <M>(h: H<M>, copy: string) =>
  h.h2.class(SECTION_HEADING).children(copy);

const SectionSubtitle = <M>(h: H<M>, copy: string) =>
  h.p.class(SECTION_SUBTITLE).children(copy);

const BenefitTile = (
  h: DetailH,
  benefit: typeof BenefitSchema.Type,
  categoryColor: { readonly icon: string; readonly bg: string },
) =>
  h.div
    .key(benefit.title)
    .class(BENEFIT_CARD)
    .children(
      h.div
        .class(BENEFIT_TILE)
        .style({ background: categoryColor.bg })
        .children(FeatureGlyph(h, benefit.icon, 18, categoryColor.icon)),
      h.h3.class(BENEFIT_TITLE).children(benefit.title),
      h.p.class(BENEFIT_COPY).children(benefit.description),
    );

const EmailSummaryCard = <M>(h: H<M>) =>
  h.div.class(CARD).children(
    h.div
      .class(CARD_HEADER)
      .children(
        ToolLogo(h, GMAIL_ICON, "gmail", 16),
        h.span.class(CARD_HEADER_LABEL).children("Top 3 unread emails"),
      ),
    h.div.class(CARD_BODY).children(
      EMAIL_SUMMARIES.map((email) =>
        h.div
          .key(email.id)
          .class(EMAIL_ROW)
          .children(
            h.div
              .class(EMAIL_TOP)
              .children(
                h.span.class(EMAIL_SENDER).children(email.sender),
                email.urgency === "urgent"
                  ? h.span.class(EMAIL_URGENT).children("Urgent")
                  : undefined,
              ),
            h.p.class(EMAIL_SUBJECT).children(email.subject),
            h.p.class(EMAIL_PREVIEW).children(email.preview),
          ),
      ),
    ),
  );

const DraftReplyCard = <M>(h: H<M>) =>
  h.div
    .class(CARD)
    .children(
      h.div
        .class(DRAFT_HEADER)
        .children(
          ToolLogo(h, GMAIL_ICON, "gmail", 16),
          h.span.class(CARD_HEADER_LABEL).children("Draft reply ready to send"),
        ),
      h.div
        .class(DRAFT_BODY)
        .children(
          h.div
            .class(DRAFT_ROW)
            .children(
              h.span.class(DRAFT_LABEL).children("To"),
              h.span.class(DRAFT_VALUE).children("sarah.chen@sequoiacap.com"),
            ),
          h.div
            .class(DRAFT_ROW)
            .children(
              h.span.class(DRAFT_LABEL).children("Subject"),
              h.span
                .class(DRAFT_VALUE)
                .children("Re: Series A, scheduling next week"),
            ),
          h.div
            .class(DRAFT_RULE)
            .children(
              h.p
                .class(DRAFT_COPY)
                .children(
                  "Hi Sarah, thanks for reaching out. I'd love to connect next week. Tuesday or Wednesday afternoon works best for me. Happy to do 30 minutes to discuss the round. I'll send a calendar invite once you confirm.",
                ),
            ),
        ),
    );

/** `DemoToolCalls`'s resting button: two gmail logos and the count. */
const ToolCalls = <M>(h: H<M>) =>
  h.div.class("w-fit max-w-full").children(
    h.button
      .attr("type", "button")
      .class(TOOLS_BUTTON)
      .children(
        h.div.class(TOOLS_STACK).children(
          EMAIL_TOOLS.map((tool, index) =>
            h.div
              .key(tool.name)
              .class(TOOL_ICON_SLOT)
              .style({
                rotate: index % 2 === 0 ? "8deg" : "-8deg",
                zIndex: String(index),
              })
              .children(
                h.div
                  .class(TOOL_ICON_BG)
                  .children(
                    h.div.class(TOOL_ICON_BG_FILL),
                    h.div
                      .class(TOOL_ICON)
                      .children(ToolLogo(h, GMAIL_ICON, tool.category, 21)),
                  ),
              ),
          ),
        ),
        h.span.class(TOOLS_COUNT).children(`Used ${EMAIL_TOOLS.length} tools`),
        ChevronDown(h),
      ),
  );

/** `SimpleChatBubbleBot` with its avatar, the non-compact branch. */
const BotBubble = <M>(h: H<M>, copy: string) =>
  h.div
    .class(BOT_ROW)
    .children(
      h.div
        .class(BOT_AVATAR)
        .children(
          h.img
            .attr("src", LOGO)
            .attr("width", "50")
            .attr("height", "50")
            .attr("loading", "lazy")
            .attr("alt", "GAIA")
            .class(BOT_AVATAR_IMAGE),
        ),
      h.div.class(BOT_BUBBLE).children(copy),
    );

/**
 * `ChatDemo`'s settled frame for `EmailDemo`. Each message sits in the plain
 * wrapper motion renders (a flex item with no class of its own), so the row's
 * own bottom margin stays inside that wrapper exactly as it does in React:
 * the scroll column's `space-y-1` then adds the same 4px between rows.
 */
const EmailDemo = <M>(h: H<M>) =>
  h.div
    .class(CHAT)
    .style({ minHeight: "280px" })
    .children(
      h.div
        .class(CHAT_SCROLL)
        .children(
          h.div.children(
            h.div
              .class(USER_ROW)
              .children(
                h.div.class(USER_BUBBLE).children(EMAIL_USER_MESSAGE),
                h.div.class(USER_GUTTER),
              ),
          ),
          h.div.children(h.div.class(TOOLS_ROW).children(ToolCalls(h))),
          h.div.children(h.div.class(CARD_ROW).children(EmailSummaryCard(h))),
          h.div.children(BotBubble(h, EMAIL_ASSISTANT_MESSAGE)),
          h.div.children(h.div.class(CARD_ROW).children(DraftReplyCard(h))),
        ),
    );

const Demo = <M>(h: H<M>, demoComponent: string) =>
  demoComponent === "email" ? EmailDemo(h) : undefined;

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const FeatureDetailPageDef = Html.component({
  name: "MarketingFeatureDetailPage",
  props: FeatureDetailProps,
  model: FeatureDetailModel,
  message: FeatureDetailMessage,
});

export const FeatureDetailPageNoDeps = FeatureDetailPageDef.make({
  init: ($) => ({ openQuestion: $.props.faqs?.[0]?.question ?? null }),

  update: {
    PressedQuestion: ($, { question }) =>
      $.evolve({
        openQuestion: $.model.openQuestion === question ? null : question,
      }),
  },

  view: (h, model) =>
    h.div.class("contents").children(
      h.div.class("relative overflow-hidden pt-24").children(
        h.img
          .attr("src", h.props.hero.src)
          .attr("alt", WALLPAPER_ALT)
          .attr("width", String(h.props.hero.width))
          .attr("height", String(h.props.hero.height))
          .attr("sizes", "100vw")
          .attr("fetchpriority", "high")
          .class(HERO_BACKDROP_IMAGE),
        h.div.class(HERO_FADE),
        h.div.class("relative z-10 px-6").children(
          h.a
            .attr("href", "/features")
            .class(BACK_LINK)
            .children(
              Glyph(h, "CircleArrowLeft02Icon", 0, 16, 16),
              " All features",
            ),
        ),
        h.section
          .class(HERO_TEXT)
          .children(
            h.div
              .class(HERO_EYEBROW)
              .style({ color: h.props.categoryColor.icon })
              .children(h.props.category),
            h.h1.class(HERO_TITLE).children(h.props.headline),
            h.p.class(HERO_COPY).children(h.props.subheadline),
            h.div.children(GetStartedButton(h)),
          ),
        h.div
          .class(HERO_DEMO)
          .children(
            h.div
              .class(DEMO_OUTER)
              .children(
                h.div
                  .class(DEMO_INNER)
                  .children(Demo(h, h.props.demoComponent)),
              ),
          ),
      ),

      h.section
        .class(BENEFITS_SECTION)
        .children(
          SectionLabel(h, h.props.category),
          SectionHeading(h, "Key capabilities"),
          SectionSubtitle(h, `What makes ${h.props.title} powerful.`),
          h.div
            .class("grid grid-cols-1 md:grid-cols-3 gap-4 text-left")
            .children(
              h.props.benefits.map((benefit) =>
                BenefitTile(h, benefit, h.props.categoryColor),
              ),
            ),
        ),

      h.props.howItWorks === null
        ? null
        : h.section
            .class(STEPS_SECTION)
            .children(
              SectionLabel(h, "How it works"),
              SectionHeading(h, "Three steps to get started."),
              SectionSubtitle(
                h,
                "Set up in minutes. Works automatically from there.",
              ),
              h.div
                .class(STEPS_GRID)
                .children(
                  h.props.howItWorks.map((step) =>
                    h.div
                      .key(step.number)
                      .class("flex flex-col gap-2")
                      .children(
                        h.span.class(STEP_NUMBER).children(step.number),
                        h.h3.class(STEP_TITLE).children(step.title),
                        h.p.class(STEP_COPY).children(step.description),
                      ),
                  ),
                ),
            ),

      h.props.useCases === null
        ? null
        : h.section
            .class(USE_CASES_SECTION)
            .children(
              SectionLabel(h, "Use cases"),
              SectionHeading(h, "How teams use this."),
              SectionSubtitle(h, "Real workflows, real outcomes."),
              h.div
                .class("grid grid-cols-1 md:grid-cols-3 gap-4 text-left")
                .children(
                  h.props.useCases.map((useCase) =>
                    h.div
                      .key(useCase.title)
                      .class(USE_CASE_CARD)
                      .children(
                        h.h3.class(BENEFIT_TITLE).children(useCase.title),
                        h.p.class(BENEFIT_COPY).children(useCase.description),
                      ),
                  ),
                ),
            ),

      h.props.faqs === null
        ? null
        : h.section
            .class(FAQ_SECTION)
            .children(
              SectionLabel(h, "FAQ"),
              SectionHeading(h, "Frequently asked questions."),
              SectionSubtitle(h, "Everything you need to know."),
              h.div
                .class("text-left")
                .children(
                  FaqAccordion(
                    h,
                    h.props.faqs,
                    model.openQuestion,
                    (question) =>
                      FeatureDetailMessage.PressedQuestion({ question }),
                    "feature-faq",
                  ),
                ),
            ),

      h.section.class(RELATED_SECTION).children(
        SectionLabel(h, "Related"),
        SectionHeading(h, "Features that work well together."),
        SectionSubtitle(
          h,
          `Combine these with ${h.props.title} for more power.`,
        ),
        h.div.class("grid grid-cols-1 md:grid-cols-3 gap-4 text-left").children(
          h.props.related.map((related) =>
            h.a
              .key(related.slug)
              .attr("href", `/features/${related.slug}`)
              .class(RELATED_CARD)
              .children(
                h.div
                  .class(BENEFIT_TILE)
                  .style({ background: related.iconBg })
                  .children(
                    FeatureGlyph(h, related.icon, 18, related.iconColor),
                  ),
                h.h3.class(RELATED_TITLE).children(related.title),
                h.p.class(RELATED_TAGLINE).children(related.tagline),
              ),
          ),
        ),
      ),
    ),
});

/** Nothing to provide: the route hands every value over as props. */
export const FeatureDetailPage = FeatureDetailPageNoDeps;

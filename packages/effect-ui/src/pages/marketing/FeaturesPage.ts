import type { View } from "@effect/ui";
import { UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";
import {
  FEATURE_GLYPHS,
  type FeatureGlyphName,
  type FeatureGlyphPath,
} from "./featuresIcons";

/**
 * `/features`, ported 1:1 from
 * `apps/web/src/features/landing/components/features/FeaturesGrid.tsx`,
 * `FeaturesAtAGlance.tsx` and `FeatureIcon.tsx`.
 *
 * The React route composes two client components over module data:
 * `FeaturesGrid` renders the hero, the search field and the category grid,
 * then its children (`FeaturesAtAGlance`), then the shared `FinalSection`.
 * The Effect page takes the same catalogue, capability groups, limits and
 * advertised price as props, so both branches read one source of truth.
 * `FinalSection` stays React on the branch: it is landing chrome shared with
 * every marketing route, with its own scroll animation and image output.
 *
 * `motion`'s entrance animations are not ported: the page renders the settled
 * frame (opacity 1, no translate), which is what a visitor sees after the
 * reveal. The search field is painted, not wired: typing and cmd/ctrl+F focus
 * are the two interactive gaps the route report lists.
 *
 * `next/image` is replaced by plain `<img>` at the same `src`, `width`,
 * `height` and inline box. `next/link` becomes the `<a href>` it renders.
 */

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

const FeatureCardSchema = Schema.Struct({
  slug: Schema.String,
  icon: Schema.String,
  title: Schema.String,
  tagline: Schema.String,
});

const FeatureCategorySchema = Schema.Struct({
  name: Schema.String,
  iconColor: Schema.String,
  iconBg: Schema.String,
  features: Schema.Array(FeatureCardSchema),
});

const CapabilityItemSchema = Schema.Struct({
  text: Schema.String,
  href: Schema.String,
});

const CapabilityGroupSchema = Schema.Struct({
  heading: Schema.String,
  items: Schema.Array(CapabilityItemSchema),
});

const FeaturesProps = Schema.Struct({
  categories: Schema.Array(FeatureCategorySchema),
  groups: Schema.Array(CapabilityGroupSchema),
  limits: Schema.Array(Schema.String),
  proMonthlyPrice: Schema.Number,
});

export type FeatureCard = typeof FeatureCardSchema.Type;
export type FeatureCategory = typeof FeatureCategorySchema.Type;
export type CapabilityGroup = typeof CapabilityGroupSchema.Type;
export type FeaturesProps = typeof FeaturesProps.Type;

const FeaturesModel = Schema.Struct({});

export type FeaturesModel = typeof FeaturesModel.Type;

/** The page has no controls; the branch exists so `update` stays total. */
export const FeaturesMessage = UiSchema.TaggedEnum({
  NothingChanged: {},
});

// ---------------------------------------------------------------------------
// Classes
// ---------------------------------------------------------------------------

const HERO =
  "relative flex flex-col items-center justify-center overflow-hidden px-6 pb-20 pt-32 text-center";
const HERO_BACKDROP = "absolute inset-0 -z-10";
const HERO_IMAGE_WRAPPER = "relative h-full w-full";
const HERO_IMAGES = "object-cover transition duration-200 opacity-100";
const HERO_IMAGE_OVERLAY = "object-cover transition-opacity opacity-100";

// `chip({ variant: "flat", color: "primary", size: "md" })` plus the call
// site's "text-primary"; tailwind-merge keeps one text-primary.
const CHIP =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-7 text-small rounded-full bg-primary/20 text-primary";
const CHIP_CONTENT = "flex-1 text-inherit font-normal px-2";

const HERO_TITLE =
  "font-serif relative z-10 mb-6 max-w-4xl text-5xl font-normal leading-[1.1] text-white sm:text-6xl md:text-7xl";
const HERO_COPY =
  "relative z-10 mb-10 max-w-2xl text-xl font-light leading-relaxed text-white";

// `input({ variant: "flat", color: "default", size: "md", radius: "full" })`
// for an Input with no label (HeroUI resolves labelPlacement "outside"),
// merged with the call site's "max-w-md".
const INPUT_BASE =
  "group flex flex-col data-[hidden=true]:hidden w-full relative justify-end data-[has-label=true]:mt-[calc(var(--heroui-font-size-small)_+_10px)] max-w-md";
const INPUT_MAIN_WRAPPER = "h-full flex flex-col";
const INPUT_WRAPPER =
  "relative w-full inline-flex tap-highlight-transparent flex-row items-center shadow-xs gap-3 bg-default-100 data-[hover=true]:bg-default-200 group-data-[focus=true]:bg-default-100 h-10 min-h-10 rounded-full transition-background motion-reduce:transition-none !duration-150 px-4 outline-solid outline-transparent group-data-[focus-visible=true]:z-10 group-data-[focus-visible=true]:ring-2 group-data-[focus-visible=true]:ring-focus group-data-[focus-visible=true]:ring-offset-2 group-data-[focus-visible=true]:ring-offset-background";
const INPUT_INNER_WRAPPER = "inline-flex w-full items-center h-full box-border";
const INPUT_FIELD =
  "w-full font-normal bg-transparent !outline-solid placeholder:text-foreground-500 focus-visible:outline-solid outline-transparent data-[has-start-content=true]:ps-1.5 data-[has-end-content=true]:pe-1.5 data-[type=color]:rounded-none file:cursor-pointer file:bg-transparent file:border-0 autofill:bg-transparent bg-clip-text dark:autofill:[-webkit-text-fill-color:hsl(var(--heroui-foreground))] [&::-ms-reveal]:hidden text-small group-data-[has-value=true]:text-default-foreground";

// `kbd({})` plus the call site's "text-xs"; "text-small" from the base loses
// the tailwind-merge against it.
const KBD =
  "px-1.5 py-0.5 inline-flex space-x-0.5 rtl:space-x-reverse items-center font-sans font-normal text-center shadow-small bg-default-100 text-foreground-600 rounded-small text-xs";
const KBD_ABBR = "no-underline";

// `RaisedButton` with `color="#000000"` takes the flat black treatment:
// `cn`'s merge of the cva base, size default and the call site's
// "text-base h-12 rounded-2xl", with the flat neutraliser first.
const CTA_BUTTON =
  "before:hidden inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground hover:bg-primary/90 border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:border-white/40 before:bg-gradient-to-b before:from-white/20 before:to-transparent cursor-pointer transition-transform active:scale-[0.96] subpixel-antialiased gap-2 px-4 py-2 text-base h-12 rounded-2xl before:rounded-xl duration-400 ease-out group shadow-black hover:scale-110";
const CTA_STYLE = {
  background: "linear-gradient(to bottom, #444, #000)",
  borderColor: "#111113",
  color: "#ffffff",
  boxShadow: "none",
} as const;

const GRID = "mx-auto max-w-6xl px-6 py-16";
const GRID_SEARCH_ROW = "mb-10 flex justify-center";
const CATEGORY = "mb-16";
const CATEGORY_LABEL =
  "mb-4 mt-12 text-xs font-medium uppercase tracking-widest text-primary";
const CARD_GRID = "grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3";
const CARD_WRAPPER = "h-full";
const CARD =
  "flex h-full flex-col rounded-2xl bg-zinc-800/50 p-5 transition-colors hover:bg-zinc-800";
const CARD_HEADER = "flex items-center justify-between";
const CARD_ICON_TILE = "flex h-9 w-9 items-center justify-center rounded-xl";
const CARD_ARROW = "text-zinc-500";
const CARD_TITLE = "mt-3 text-sm font-medium text-zinc-100";
const CARD_TAGLINE = "mt-1 text-xs font-light leading-relaxed text-zinc-400";

const GLANCE = "mx-auto max-w-6xl px-6 pb-16";
const GLANCE_TITLE = "font-serif mb-4 text-4xl font-normal text-white";
const GLANCE_COPY =
  "mb-10 max-w-3xl text-base font-light leading-relaxed text-zinc-400";
const GLANCE_GRID = "grid grid-cols-1 gap-8 md:grid-cols-2 lg:grid-cols-3";
const GLANCE_HEADING = "mb-3 text-sm font-medium text-zinc-100";
const GLANCE_LIST = "space-y-2 text-sm font-light leading-relaxed";
const GLANCE_LIMITS =
  "space-y-2 text-sm font-light leading-relaxed text-zinc-300";
const GLANCE_PRICING = "text-sm font-light leading-relaxed text-zinc-300";
const GLANCE_LINK =
  "text-zinc-300 underline-offset-2 hover:text-white hover:underline";

const WALLPAPER = "/images/wallpapers/bands_gradient_1.webp";

// ---------------------------------------------------------------------------
// Icons
// ---------------------------------------------------------------------------

/**
 * `FeatureIcon`'s alias map: every catalogue icon name resolves to the glyph
 * it draws, with an unknown name falling back to `ZapIcon` as the React
 * component does. Only today's catalogue glyphs are in `featuresIcons.ts`.
 */
const FEATURE_ICON_ALIASES: Readonly<Record<string, string>> = {
  Notification01Icon: "NotificationIcon",
  Notification02Icon: "NotificationIcon",
  SourceCodeSquareIcon: "SourceCodeCircleIcon",
  Calendar02Icon: "Calendar03Icon",
  DashboardSquare03Icon: "LayoutGridIcon",
  LightningIcon: "FlashIcon",
  FileEditIcon: "DocumentAttachmentIcon",
  PackageIcon: "PackageOpenIcon",
  IntegrationIcon: "ConnectIcon",
  Store01Icon: "Globe02Icon",
  ServerIcon: "SourceCodeCircleIcon",
  PuzzlePieceIcon: "PuzzleIcon",
  BotIcon: "UserGroupIcon",
  CustomIntegrationIcon: "Wrench01Icon",
  MicrophoneIcon: "Call02Icon",
  MessageMultiple02Icon: "MessageMultiple01Icon",
  GameboyIcon: "DiscordIcon",
  AirplaneIcon: "TelegramIcon",
  SmartPhone01Icon: "BubbleChatIcon",
  PlusSignIcon: "ConnectIcon",
  ChartRingIcon: "BarChartIcon",
  LinkSquare02Icon: "LinkSquare01Icon",
  BranchIcon: "GitForkIcon",
  Zap01Icon: "ZapIcon",
  BarChart01Icon: "BarChartIcon",
  Calendar01Icon: "Calendar03Icon",
  GlobalIcon: "GlobeIcon",
  RefreshIcon: "RepeatIcon",
  Bookmark01Icon: "BookmarkAdd01Icon",
  ArrowRight01Icon: "FlowCircleIcon",
};

const glyphPaths = (name: string): readonly FeatureGlyphPath[] => {
  const resolved = FEATURE_ICON_ALIASES[name] ?? name;
  return FEATURE_GLYPHS[resolved as FeatureGlyphName] ?? FEATURE_GLYPHS.ZapIcon;
};

/** One glyph, with the attributes gaia-icons sets on its `<svg>` root. */
const Glyph = <M>(
  h: H<M>,
  name: string,
  size: number,
  className?: string,
): View.Content<M, never> => {
  const base = h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", String(size))
    .attr("height", String(size))
    .attr("viewBox", "0 0 24 24")
    .attr("fill", "currentColor")
    .attr("stroke", "none")
    .attr("stroke-width", "0")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round");
  const svg = className === undefined ? base : base.class(className);

  return svg.children(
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

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

/**
 * `ProgressiveImage`'s resting frame. The React component stacks a webp layer
 * and the same file as a lazy png layer at `opacity-100`; both layers paint the
 * same image, so the second is kept only to hold the same DOM and paint order.
 */
const HeroBackdrop = <M>(h: H<M>): View.Content<M, never> =>
  h.div.class(HERO_BACKDROP).children(
    h.div.class(HERO_IMAGE_WRAPPER).children(
      h.img
        .attr("src", WALLPAPER)
        .attr("alt", "Gradient background webp")
        .attr("width", "1920")
        .attr("height", "1080")
        .attr("fetchpriority", "high")
        .style({
          width: "100%",
          height: "100%",
          objectFit: "cover",
        })
        .class(HERO_IMAGES),
      h.img
        .attr("src", WALLPAPER)
        .attr("alt", "Gradient background png")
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
        .class(HERO_IMAGE_OVERLAY),
    ),
  );

/** `GetStartedButton` with `text="Get started"` and `btnColor="#000000"`. */
const GetStartedButton = <M>(h: H<M>): View.Content<M, never> =>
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

/**
 * HeroUI's `Input` at rest with an empty value. `data-has-value` stays "true"
 * in the resting DOM: HeroUI reads the placeholder state off the input ref at
 * render time, and the empty controlled value never re-renders the field.
 */
const SearchField = <M>(h: H<M>): View.Content<M, never> =>
  h.div
    .class(INPUT_BASE)
    .attr("data-slot", "base")
    .attr("data-filled", "true")
    .attr("data-filled-within", "true")
    .attr("data-has-value", "true")
    .children(
      h.div
        .class(INPUT_MAIN_WRAPPER)
        .attr("data-slot", "main-wrapper")
        .children(
          h.div
            .class(INPUT_WRAPPER)
            .attr("data-slot", "input-wrapper")
            .style({ cursor: "text" })
            .children(
              h.div
                .class(INPUT_INNER_WRAPPER)
                .attr("data-slot", "inner-wrapper")
                .children(
                  Glyph(h, "Search01Icon", 24, "size-4 shrink-0"),
                  h.input
                    .attr("data-slot", "input")
                    .attr("data-has-start-content", "true")
                    .attr("data-has-end-content", "true")
                    .attr("type", "text")
                    .attr("aria-label", "Search features...")
                    .attr("placeholder", "Search features...")
                    .attr("tabindex", "0")
                    .attr("value", "")
                    .class(INPUT_FIELD),
                  h.kbd
                    .class(KBD)
                    .children(
                      h.abbr
                        .class(KBD_ABBR)
                        .attr("title", "Control")
                        .children("\u2303"),
                      h.span.children("F"),
                    ),
                ),
            ),
        ),
    );

const FeatureTile = <M>(
  h: H<M>,
  category: FeatureCategory,
  feature: FeatureCard,
): View.Content<M, never> =>
  h.div
    .class(CARD_WRAPPER)
    .key(feature.slug)
    .children(
      h.a
        .attr("href", `/features/${feature.slug}`)
        .class(CARD)
        .children(
          h.div.class(CARD_HEADER).children(
            h.div
              .class(CARD_ICON_TILE)
              .style({ background: category.iconBg })
              .children(
                h.span
                  .style({
                    color: category.iconColor,
                    display: "flex",
                    alignItems: "center",
                  })
                  .children(Glyph(h, feature.icon, 18)),
              ),
            Glyph(h, "ArrowRight02Icon", 16, CARD_ARROW),
          ),
          h.p.class(CARD_TITLE).children(feature.title),
          h.p.class(CARD_TAGLINE).children(feature.tagline),
        ),
    );

const CategorySection = <M>(
  h: H<M>,
  category: FeatureCategory,
): View.Content<M, never> =>
  h.section
    .class(CATEGORY)
    .key(category.name)
    .children(
      h.p.class(CATEGORY_LABEL).children(category.name),
      h.div
        .class(CARD_GRID)
        .children(
          category.features.map((feature) => FeatureTile(h, category, feature)),
        ),
    );

const CapabilityGroupBlock = <M>(
  h: H<M>,
  group: CapabilityGroup,
): View.Content<M, never> =>
  h.div
    .key(group.heading)
    .children(
      h.h3.class(GLANCE_HEADING).children(group.heading),
      h.ul
        .class(GLANCE_LIST)
        .children(
          group.items.map((item) =>
            h.li
              .key(item.text)
              .children(
                h.a
                  .attr("href", item.href)
                  .class(GLANCE_LINK)
                  .children(item.text),
              ),
          ),
        ),
    );

const AtAGlance = <M>(
  h: H<M>,
  groups: readonly CapabilityGroup[],
  limits: readonly string[],
  proMonthlyPrice: number,
): View.Content<M, never> =>
  h.section.class(GLANCE).children(
    h.h2.class(GLANCE_TITLE).children("GAIA features at a glance"),
    h.p
      .class(GLANCE_COPY)
      .children(
        "GAIA is a proactive personal AI assistant. This is everything it does today, in one list.",
      ),
    h.div.class(GLANCE_GRID).children(
      groups.map((group) => CapabilityGroupBlock(h, group)),
      h.div.children(
        h.h3.class(GLANCE_HEADING).children("What GAIA does not do"),
        h.ul
          .class(GLANCE_LIMITS)
          .children(limits.map((limit) => h.li.key(limit).children(limit))),
      ),
      h.div.children(
        h.h3.class(GLANCE_HEADING).children("Pricing and licence"),
        h.p
          .class(GLANCE_PRICING)
          .children(
            `Hosted GAIA is paid: Pro is $${proMonthlyPrice} a month per person, and GAIA Enterprise is priced on request. The code is source-available under the PolyForm Noncommercial license, so you can self-host it for personal, noncommercial use; for-profit self-hosting needs an enterprise licence. `,
            h.a
              .attr("href", "/pricing")
              .class(GLANCE_LINK)
              .children("See pricing"),
          ),
      ),
    ),
  );

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const FeaturesPageDef = Html.component({
  name: "MarketingFeaturesPage",
  props: FeaturesProps,
  model: FeaturesModel,
  message: FeaturesMessage,
});

export const FeaturesPageNoDeps = FeaturesPageDef.make({
  init: () => ({}),

  update: {
    NothingChanged: ($) => $.model,
  },

  /**
   * `display: contents` holds the three sibling blocks React renders with no
   * box of its own, so the layout is the page's own sections.
   */
  view: (h) =>
    h.div.class("contents").children(
      h.section
        .class(HERO)
        .children(
          HeroBackdrop(h),
          h.div
            .class("relative z-10 mb-6")
            .children(
              h.div
                .class(CHIP)
                .children(h.span.class(CHIP_CONTENT).children("Features")),
            ),
          h.h1.class(HERO_TITLE).children("Everything GAIA can do."),
          h.p
            .class(HERO_COPY)
            .children(
              "Everything GAIA can do across AI intelligence, productivity, automation, integrations, and every platform you use.",
            ),
          h.div.class("relative z-10").children(GetStartedButton(h)),
        ),
      h.div.class(GRID).children(
        h.div.class(GRID_SEARCH_ROW).children(SearchField(h)),
        h.props.categories.map((category) => CategorySection(h, category)),
      ),
      AtAGlance(h, h.props.groups, h.props.limits, h.props.proMonthlyPrice),
    ),
});

/** Nothing to provide: the page reads its content from props. */
export const FeaturesPage = FeaturesPageNoDeps;

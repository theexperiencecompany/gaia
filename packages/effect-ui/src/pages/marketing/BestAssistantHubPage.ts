import type { View } from "@effect/ui";
import { UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";
import { Breadcrumbs, FaqAccordion, FaqItemSchema } from "./detailSections";
import { LongTailTable } from "./longTailSections";

/**
 * The four `/best-ai-*` buyer's guides, ported 1:1 from
 * `apps/web/src/components/seo/BestAssistantHub.tsx` and the children it
 * composes: `BestHubSections` (`BestHubBreadcrumb`, `BestHubHeader`),
 * `BestHubRanking` (`BestHubIntro`, `BestHubTable`), `BestHubClosing`
 * (`BestHubPick`, `BestHubFaq`), `BestHubUseCases`, `BestHubRankedSections`
 * (`BestHubRunnersUp`, `RankedPickCard`), `BestHubGuideLinks`
 * (`BestHubComparisonLinks`, `BestHubAlternativeLinks`) and
 * `BestHubSiblingLinks`.
 *
 * The route resolves everything the hub derives: the ranked comparisons, the
 * canonical compare and alternative hrefs, the two guide-link groupings and the
 * sibling rankings. The page is the one template all four routes share, so a
 * copy change in a route's config reaches both branches.
 *
 * `BestHubIntro` and `BestHubUseCases` take React nodes in the React page, so
 * the copy arrives here as paragraphs of inline runs: a plain run is a string,
 * a link run is its `href`, label and the call site's own className
 * (`LINK_CLASS` differs per page).
 */

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

const LinkRunSchema = Schema.Struct({
  href: Schema.String,
  label: Schema.String,
  className: Schema.String,
  /** `aria-label` on the anchor when the link text alone is ambiguous. */
  ariaLabel: Schema.optional(Schema.String),
});

const InlineRunSchema = Schema.Union([
  Schema.Struct({ text: Schema.String }),
  LinkRunSchema,
]);

const ParagraphSchema = Schema.Struct({
  runs: Schema.Array(InlineRunSchema),
});

const UseCaseSectionSchema = Schema.Struct({
  heading: Schema.String,
  paragraphs: Schema.Array(ParagraphSchema),
});

const TableRowSchema = Schema.Struct({
  rank: Schema.String,
  assistant: Schema.String,
  bestFor: Schema.String,
  take: Schema.String,
});

const PickLinkSchema = Schema.Struct({
  href: Schema.String,
  label: Schema.String,
});

const RunnerUpSchema = Schema.Struct({
  slug: Schema.String,
  name: Schema.String,
  tagline: Schema.String,
  description: Schema.String,
  verdict: Schema.String,
  compareHref: Schema.String,
  alternativeHref: Schema.optional(Schema.String),
});

const GuideSchema = Schema.Struct({
  slug: Schema.String,
  name: Schema.String,
  tagline: Schema.optional(Schema.String),
  /** The hub's grouping key, resolved by the route from its category map. */
  category: Schema.String,
});

const SiblingSchema = Schema.Struct({
  path: Schema.String,
  title: Schema.String,
  description: Schema.String,
});

export const BestAssistantHubProps = Schema.Struct({
  breadcrumbName: Schema.String,
  heading: Schema.String,
  subheading: Schema.String,
  intro: Schema.Array(ParagraphSchema),
  tableTitle: Schema.String,
  tableAriaLabel: Schema.String,
  tableRows: Schema.Array(TableRowSchema),
  pickBody: Schema.String,
  pickLinks: Schema.Array(PickLinkSchema),
  useCaseSections: Schema.Array(UseCaseSectionSchema),
  runnersUp: Schema.Array(RunnerUpSchema),
  faqs: Schema.Array(FaqItemSchema),
  comparisonsTitle: Schema.String,
  comparisonOrder: Schema.Array(Schema.String),
  comparisons: Schema.Array(GuideSchema),
  alternativesTitle: Schema.String,
  alternativeOrder: Schema.Array(Schema.String),
  alternatives: Schema.Array(GuideSchema),
  siblings: Schema.Array(SiblingSchema),
});

export type BestAssistantHubProps = typeof BestAssistantHubProps.Type;

const BestAssistantHubModel = Schema.Struct({
  openFaq: Schema.NullOr(Schema.String),
});

export type BestAssistantHubModel = typeof BestAssistantHubModel.Type;

export const BestAssistantHubMessage = UiSchema.TaggedEnum({
  PressedFaq: { question: Schema.String },
});

type BestHubH = H<typeof BestAssistantHubMessage.Type>;

// ---------------------------------------------------------------------------
// Classes
// ---------------------------------------------------------------------------

const ARTICLE = "mx-auto max-w-4xl px-6 pt-36 pb-24";
const HEADER = "mb-12";
const TITLE = "mb-4 font-serif text-5xl font-normal text-white md:text-6xl";
const SUBHEADING = "text-xl leading-relaxed text-zinc-400";

const INTRO = "mb-16 space-y-5 text-lg leading-relaxed text-zinc-300";
const SECTION = "mb-16";
const SECTION_TITLE = "mb-6 text-3xl font-semibold text-white";
const SECTION_TITLE_TIGHT = "mb-4 text-3xl font-semibold text-white";
const SECTION_BODY = "space-y-4 text-lg leading-relaxed text-zinc-300";

const PICK = "mb-16 rounded-3xl bg-zinc-800 p-8";
const PICK_TITLE = "mb-4 text-2xl font-semibold text-white";
const PICK_BODY = "mb-4 text-lg leading-relaxed text-zinc-300";
const PICK_LINKS = "flex flex-wrap gap-4 text-sm";
const PICK_LINK =
  "text-zinc-400 underline underline-offset-2 hover:text-zinc-200";

const RUNNER_LIST = "mb-10 space-y-2 text-zinc-400";
const RUNNER_INDEX = "mr-2 text-zinc-500";
const RUNNER_LINK = "underline underline-offset-2 hover:text-zinc-200";
const RUNNER_STACK = "space-y-10";
const RUNNER_CARD = "scroll-mt-32 rounded-3xl bg-zinc-800 p-8";
const RUNNER_RANK = "mb-1 text-sm text-zinc-500";
const RUNNER_NAME = "mb-1 text-2xl font-semibold text-white";
const RUNNER_TAGLINE = "mb-4 text-sm text-zinc-500";
const RUNNER_DESCRIPTION = "mb-4 leading-relaxed text-zinc-300";
const RUNNER_VERDICT = "mb-6 leading-relaxed text-zinc-400";
const RUNNER_LINKS = "flex flex-wrap gap-x-6 gap-y-2 text-sm";
const RUNNER_LINK_CLASS =
  "text-zinc-300 underline underline-offset-2 hover:text-white";

const GUIDE_GROUPS =
  "columns-2 gap-6 text-sm leading-loose text-zinc-400 sm:columns-3";
const GUIDE_LIST = "contents";
const GUIDE_ITEM = "break-inside-avoid";
const GUIDE_LINK =
  "hover:text-zinc-200 hover:underline hover:underline-offset-2";
const GUIDE_INTRO = "mb-6 leading-relaxed text-zinc-400";
const GUIDE_INTRO_LINK = "underline underline-offset-2 hover:text-zinc-200";

const SIBLING_LIST = "space-y-2 text-zinc-400";
const SIBLING_LINK = "underline underline-offset-2 hover:text-zinc-200";
const SIBLING_DESCRIPTION = "text-zinc-500";

// The table's four columns, in the order `BestHubTable` passes them.
const TABLE_COLUMNS = [
  {
    label: "#",
    headerClassName: "text-zinc-500",
    cellClassName: "font-medium text-zinc-300",
  },
  {
    label: "Assistant",
    headerClassName: "text-primary",
    cellClassName: "font-medium text-white",
  },
  {
    label: "Best for",
    headerClassName: "text-zinc-500",
    cellClassName: "text-zinc-300",
  },
  {
    label: "The short version",
    headerClassName: "text-zinc-500",
    cellClassName: "text-zinc-400",
  },
] as const;

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

/**
 * One inline run: a plain string keeps React's bare text node, a link run
 * renders the anchor the route's `<Link>` becomes.
 */
const inlineRuns = (
  h: BestHubH,
  runs: BestAssistantHubProps["intro"][number]["runs"],
): ReadonlyArray<
  View.Content<typeof BestAssistantHubMessage.Type, never> | string
> =>
  runs.map((run) =>
    "text" in run
      ? run.text
      : h.a
          .attr("href", run.href)
          .attr("aria-label", run.ariaLabel ?? undefined)
          .class(run.className)
          .children(run.label),
  );

const RichSection = (
  h: BestHubH,
  section: BestAssistantHubProps["useCaseSections"][number],
): View.Content<typeof BestAssistantHubMessage.Type, never> =>
  h.section
    .key(section.heading)
    .class(SECTION)
    .children(
      h.h2.class(SECTION_TITLE_TIGHT).children(section.heading),
      h.div
        .class(SECTION_BODY)
        .children(
          section.paragraphs.map((paragraph) =>
            h.p.children(inlineRuns(h, paragraph.runs)),
          ),
        ),
    );

const RunnerUpCard = (
  h: BestHubH,
  pick: BestAssistantHubProps["runnersUp"][number],
  index: number,
  totalCount: number,
): View.Content<typeof BestAssistantHubMessage.Type, never> => {
  const rank = String(index + 2);

  return h.section
    .key(pick.slug)
    .attr("id", `pick-${pick.slug}`)
    .class(RUNNER_CARD)
    .children(
      h.p.class(RUNNER_RANK).children(`#${rank} of ${totalCount}`),
      h.h3.class(RUNNER_NAME).children(pick.name),
      h.p.class(RUNNER_TAGLINE).children(pick.tagline),
      h.p.class(RUNNER_DESCRIPTION).children(pick.description),
      h.p.class(RUNNER_VERDICT).children(pick.verdict),
      h.div
        .class(RUNNER_LINKS)
        .children(
          h.a
            .attr("href", pick.compareHref)
            .class(RUNNER_LINK_CLASS)
            .children(`GAIA vs ${pick.name}: full comparison`),
          pick.alternativeHref === undefined
            ? null
            : h.a
                .attr("href", pick.alternativeHref)
                .class(RUNNER_LINK_CLASS)
                .children(`Best ${pick.name} alternative guide`),
        ),
    );
};

type LinkedGuide = BestAssistantHubProps["comparisons"][number];

/**
 * `groupGuides` from `BestHubGuideLinks`: group by the compare hub's category,
 * ordered by `categoryOrder`, keeping the incoming (name-sorted) order inside
 * each group.
 */
const groupGuides = (
  guides: readonly LinkedGuide[],
  categoryOrder: readonly string[],
): ReadonlyArray<{
  readonly category: string;
  readonly guides: readonly LinkedGuide[];
}> => {
  const grouped = new Map<string, LinkedGuide[]>();

  for (const guide of guides) {
    const existing = grouped.get(guide.category);
    if (existing === undefined) {
      grouped.set(guide.category, [guide]);
    } else {
      existing.push(guide);
    }
  }

  const rank = (category: string) => {
    const index = categoryOrder.indexOf(category);
    return index === -1 ? categoryOrder.length : index;
  };

  return [...grouped.entries()]
    .sort(([a], [b]) => rank(a) - rank(b))
    .map(([category, groupGuidesList]) => ({
      category,
      guides: groupGuidesList,
    }));
};

const GuideGroups = (
  h: BestHubH,
  guides: BestAssistantHubProps["comparisons"],
  categoryOrder: readonly string[],
  href: (slug: string) => string,
  text: (guide: LinkedGuide) => string,
  ariaLabel: (guide: LinkedGuide) => string,
): View.Content<typeof BestAssistantHubMessage.Type, never> =>
  h.div.class(GUIDE_GROUPS).children(
    groupGuides(guides, categoryOrder).map((group) =>
      h.ul
        .key(group.category)
        .class(GUIDE_LIST)
        .children(
          group.guides.map((guide) =>
            h.li
              .key(guide.slug)
              .class(GUIDE_ITEM)
              .children(
                h.a
                  .attr("href", href(guide.slug))
                  .attr("aria-label", ariaLabel(guide))
                  .class(GUIDE_LINK)
                  .children(text(guide)),
              ),
          ),
        ),
    ),
  );

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const BestAssistantHubPageDef = Html.component({
  name: "MarketingBestAssistantHubPage",
  props: BestAssistantHubProps,
  model: BestAssistantHubModel,
  message: BestAssistantHubMessage,
});

export const BestAssistantHubPageNoDeps = BestAssistantHubPageDef.make({
  init: ($) => ({ openFaq: $.props.faqs[0]?.question ?? null }),

  update: {
    PressedFaq: ($, { question }) =>
      $.evolve({
        openFaq: $.model.openFaq === question ? null : question,
      }),
  },

  view: (h, model) => {
    const totalCount = h.props.runnersUp.length + 1;

    return h.article.class(ARTICLE).children(
      Breadcrumbs(h, "mb-8", [
        { label: "Home", href: "/" },
        { label: h.props.breadcrumbName, href: null },
      ]),
      h.header
        .class(HEADER)
        .children(
          h.h1.class(TITLE).children(h.props.heading),
          h.p.class(SUBHEADING).children(h.props.subheading),
        ),
      h.section
        .class(INTRO)
        .children(
          h.props.intro.map((paragraph) =>
            h.p.children(inlineRuns(h, paragraph.runs)),
          ),
        ),
      h.section.class(SECTION).children(
        h.h2.class(SECTION_TITLE).children(h.props.tableTitle),
        LongTailTable(h, {
          ariaLabel: h.props.tableAriaLabel,
          columns: [...TABLE_COLUMNS],
          rows: h.props.tableRows.map((row) => ({
            cells: [row.rank, row.assistant, row.bestFor, row.take],
          })),
        }),
      ),
      h.section.class(PICK).children(
        h.h2.class(PICK_TITLE).children("Our pick: GAIA"),
        h.p.class(PICK_BODY).children(h.props.pickBody),
        h.div.class(PICK_LINKS).children(
          h.props.pickLinks.map((link) =>
            h.a
              .key(link.href + link.label)
              .attr("href", link.href)
              .class(PICK_LINK)
              .children(link.label),
          ),
        ),
      ),
      h.props.useCaseSections.map((section) => RichSection(h, section)),
      h.section
        .class(SECTION)
        .children(
          h.h2
            .class(SECTION_TITLE)
            .children(`The ${h.props.runnersUp.length} runners-up, in order`),
          h.ol
            .class(RUNNER_LIST)
            .children(
              h.props.runnersUp.map((pick, index) =>
                h.li
                  .key(pick.slug)
                  .children(
                    h.span.class(RUNNER_INDEX).children(`${index + 2}.`),
                    h.a
                      .attr("href", `#pick-${pick.slug}`)
                      .class(RUNNER_LINK)
                      .children(pick.name),
                  ),
              ),
            ),
          h.div
            .class(RUNNER_STACK)
            .children(
              h.props.runnersUp.map((pick, index) =>
                RunnerUpCard(h, pick, index, totalCount),
              ),
            ),
        ),
      h.section.class(SECTION).children(
        h.h2.class(SECTION_TITLE).children("Common questions"),
        FaqAccordion(
          h,
          h.props.faqs,
          model.openFaq,
          (question) => BestAssistantHubMessage.PressedFaq({ question }),
          "best-hub-faq",
        ),
      ),
      h.section.class(SECTION).children(
        h.h2.class(SECTION_TITLE_TIGHT).children(h.props.comparisonsTitle),
        h.p
          .class(GUIDE_INTRO)
          .children(
            "We publish a full head-to-head for each tool below. Start from the ",
            h.a
              .attr("href", "/compare")
              .class(GUIDE_INTRO_LINK)
              .children("comparisons hub"),
            " or jump straight in:",
          ),
        GuideGroups(
          h,
          h.props.comparisons,
          h.props.comparisonOrder,
          (slug) => `/compare/${slug}`,
          (guide) => `GAIA vs ${guide.name}`,
          (guide) =>
            guide.tagline
              ? `GAIA vs ${guide.name}: ${guide.tagline}`
              : `GAIA vs ${guide.name} comparison`,
        ),
      ),
      h.section.class(SECTION).children(
        h.h2.class(SECTION_TITLE_TIGHT).children(h.props.alternativesTitle),
        h.p
          .class(GUIDE_INTRO)
          .children(
            "Migration-focused guides with fit scores and switch steps. Browse the ",
            h.a
              .attr("href", "/alternative-to")
              .class(GUIDE_INTRO_LINK)
              .children("alternatives hub"),
            " or jump straight in:",
          ),
        GuideGroups(
          h,
          h.props.alternatives,
          h.props.alternativeOrder,
          (slug) => `/alternative-to/${slug}`,
          (guide) => `${guide.name} alternatives`,
          (guide) => `${guide.name} alternatives guide`,
        ),
      ),
      h.section
        .class(SECTION)
        .children(
          h.h2.class(SECTION_TITLE_TIGHT).children("More buyer's guides"),
          h.ul
            .class(SIBLING_LIST)
            .children(
              h.props.siblings.map((sibling) =>
                h.li
                  .key(sibling.path)
                  .children(
                    h.a
                      .attr("href", sibling.path)
                      .class(SIBLING_LINK)
                      .children(sibling.title),
                    h.span
                      .class(SIBLING_DESCRIPTION)
                      .children(`: ${sibling.description}`),
                  ),
              ),
            ),
        ),
    );
  },
});

/** Nothing to provide: the page reads its content from props. */
export const BestAssistantHubPage = BestAssistantHubPageNoDeps;

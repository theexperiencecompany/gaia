import { UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";
import {
  formatRunCount,
  isSystemCreator,
  resolveCreatorAvatar,
  resolveCreatorName,
} from "../workflows/workflowPresentation";
import { iconSvg, WorkflowIcons } from "./hubIcons";

/**
 * `/use-cases`, ported 1:1 from
 * apps/web/src/app/[locale]/(landing)/use-cases/client.tsx,
 * `UseCaseSection.tsx`, `PublishWorkflowCTA.tsx` and the shared
 * `UnifiedWorkflowCard.tsx`.
 *
 * The route fetches the same explore and community catalogues the React page
 * reads (explore client-side there, both server-side here) and passes the card
 * fields the card renders. The category chips and their filter are the section's
 * one control; everything else is the settled resting frame, so the card's
 * entrance animation and the section's scroll-into-view are not ported.
 *
 * The "Your Workflows" chip renders the same empty state a signed-out React
 * visitor sees, because the Effect page has no session. The card's Create /
 * Insert Prompt button is painted as a button without its copy-to-account
 * action; the whole card still links to the use case.
 *
 * `next/image` is replaced by plain `<img>` at the same `src`, `width` and
 * `height`; `next/link` by the `<a href>` it renders.
 */

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

const CreatorSchema = Schema.Struct({
  id: Schema.optional(Schema.NullOr(Schema.String)),
  name: Schema.optional(Schema.NullOr(Schema.String)),
  avatar: Schema.optional(Schema.NullOr(Schema.String)),
});

const WorkflowStepSchema = Schema.Struct({ category: Schema.String });

const UseCaseCardSchema = Schema.Struct({
  id: Schema.String,
  title: Schema.String,
  description: Schema.String,
  actionType: Schema.String,
  icon: Schema.optional(Schema.NullOr(Schema.String)),
  iconColor: Schema.optional(Schema.NullOr(Schema.String)),
  slug: Schema.optional(Schema.NullOr(Schema.String)),
  steps: Schema.Array(WorkflowStepSchema),
  categories: Schema.Array(Schema.String),
  totalExecutions: Schema.Number,
  creator: Schema.optional(Schema.NullOr(CreatorSchema)),
});

const UseCasesPageProps = Schema.Struct({
  heading: Schema.String,
  paragraph: Schema.String,
  /** The chip keys in order: "all", "featured", "workflows", then the data's own. */
  categories: Schema.Array(Schema.String),
  cards: Schema.Array(UseCaseCardSchema),
  community: Schema.Struct({
    heading: Schema.String,
    subtitle: Schema.String,
    empty: Schema.String,
    cards: Schema.Array(UseCaseCardSchema),
  }),
  cta: Schema.Struct({
    title: Schema.String,
    description: Schema.String,
    linkLabel: Schema.String,
    href: Schema.String,
    imageSrc: Schema.String,
    imageWidth: Schema.Number,
    imageHeight: Schema.Number,
  }),
});

export type UseCaseCard = typeof UseCaseCardSchema.Type;
export type UseCasesPageProps = typeof UseCasesPageProps.Type;

const UseCasesModel = Schema.Struct({
  category: Schema.NullOr(Schema.String),
});

export type UseCasesModel = typeof UseCasesModel.Type;

export const UseCasesMessage = UiSchema.TaggedEnum({
  SelectedCategory: { category: Schema.String },
});

type UseCasesH = H<typeof UseCasesMessage.Type>;

// ---------------------------------------------------------------------------
// Classes
// ---------------------------------------------------------------------------

// HeroUI Chip size="lg": solid primary when selected, flat default otherwise,
// with the exact className the React category chip passes.
const CATEGORY_CHIP_BASE =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-2 h-8 text-medium rounded-full";
const CATEGORY_CHIP_SELECTED = `${CATEGORY_CHIP_BASE} bg-primary text-primary-foreground cursor-pointer capitalize font-light! backdrop-blur-2xl!`;
const CATEGORY_CHIP_UNSELECTED = `${CATEGORY_CHIP_BASE} bg-default/40 cursor-pointer capitalize bg-white/5! text-foreground-500 font-light! backdrop-blur-2xl!`;
const CATEGORY_CHIP_CONTENT = "flex-1 text-inherit font-normal px-2";
// Chip's hasStartContent compound variant for md/lg: the icon already spends
// the base's left padding, so the content span keeps 4px instead of 8.
const CATEGORY_CHIP_CONTENT_WITH_ICON = `${CATEGORY_CHIP_CONTENT} pl-1`;

// HeroUI Button color="primary" size="sm" variant="solid" + className
// "font-medium rounded-xl", computed from @heroui/theme.
const CARD_ACTION =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap min-w-max subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-3 min-w-16 h-8 text-tiny gap-2 [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-primary text-primary-foreground data-[hover=true]:opacity-hover font-medium rounded-xl";

// HeroUI Button color="primary" (default md/solid), no className.
const EMPTY_CREATE_BUTTON =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap min-w-max font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-4 min-w-20 h-10 text-small gap-2 rounded-medium [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-primary text-primary-foreground data-[hover=true]:opacity-hover";

// `RaisedButton` with color="#00bbff" and className="mt-5", merged by `cn`.
const CTA_BUTTON =
  "inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:bg-gradient-to-b before:to-transparent cursor-pointer transition-transform duration-200 active:scale-[0.96] subpixel-antialiased gap-2 h-10 px-4 py-2 rounded-xl before:rounded-xl mt-5 hover:bg-[color:var(--hover-bg)] before:border-[color:var(--border)] before:from-[color:var(--gradient)] hover:opacity-80";
const CTA_STYLE = {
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

const CARD_BASE =
  "group relative z-1 flex h-full min-h-fit w-full flex-col gap-2 rounded-3xl outline-1 bg-zinc-800/40 outline-zinc-800/50 backdrop-blur-lg p-4 transition-all select-none";
const CARD_CLICKABLE = "cursor-pointer hover:bg-zinc-700/50";
const CARD_TITLE = "line-clamp-2 text-lg font-medium";
const CARD_DESCRIPTION =
  "mt-1 line-clamp-2 min-h-8 flex-1 text-xs text-zinc-500";
const CARD_FOOTER = "mt-1 flex items-center justify-between gap-2";
const EXECUTIONS = "flex items-center gap-1 text-xs text-zinc-500";
const CREATOR = "flex items-center gap-1.5";
const CREATOR_TILE =
  "flex h-6 w-6 items-center justify-center overflow-hidden rounded-full";
const CREATOR_NAME = "truncate text-xs text-zinc-400";

const GRID =
  "mx-auto grid max-w-7xl grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-4 xl:grid-cols-4";
const CHIP_ROW =
  "mb-6 flex flex-nowrap overflow-x-auto [-ms-overflow-style:none] [scrollbar-width:none] [&::-webkit-scrollbar]:hidden mx-auto w-fit max-w-full items-center gap-2";

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

const categoryLabel = (category: string): string => {
  if (category === "all") return "All";
  if (category === "featured") return "Featured";
  if (category === "workflows") return "Your Workflows";
  return category;
};

/** `filterUseCases`: null is the featured fallback, "all" is everything. */
const filterCards = (
  cards: readonly UseCaseCard[],
  selected: string | null,
): readonly UseCaseCard[] => {
  if (selected === null) {
    return cards.filter((card) => card.categories.includes("featured"));
  }
  if (selected === "all") return cards;
  return cards.filter((card) => card.categories.includes(selected));
};

const CategoryChip = (h: UseCasesH, category: string, selected: boolean) => {
  const startContent =
    category === "featured"
      ? iconSvg(h, "StarAward01Icon", {
          width: 18,
          height: 18,
          className: "max-h-[80%]",
        })
      : category === "workflows"
        ? iconSvg(h, "WorkflowCircle03Icon", {
            width: 18,
            height: 18,
            className: "max-h-[80%]",
          })
        : null;

  return h.div
    .key(category)
    .class("shrink-0")
    .children(
      h.div
        .class(selected ? CATEGORY_CHIP_SELECTED : CATEGORY_CHIP_UNSELECTED)
        .on("click", UseCasesMessage.SelectedCategory({ category }))
        .children(
          startContent,
          h.span
            .class(
              startContent === null
                ? CATEGORY_CHIP_CONTENT
                : CATEGORY_CHIP_CONTENT_WITH_ICON,
            )
            .children(categoryLabel(category)),
        ),
    );
};

const CreatorBadge = (h: UseCasesH, card: UseCaseCard) => {
  const creator = card.creator;
  if (!creator) return null;

  const avatar = resolveCreatorAvatar(creator);
  const name = resolveCreatorName(creator);

  return h.div.class(CREATOR).children(
    h.div.class(CREATOR_TILE).children(
      avatar
        ? h.img
            .attr("src", avatar)
            .attr("alt", name)
            .attr("width", "100")
            .attr("height", "100")
            .class("object-contain")
        : iconSvg(h, "UserCircle02Icon", {
            width: 24,
            height: 24,
            className: "h-4 w-4 text-zinc-400",
          }),
    ),
    h.span.class(CREATOR_NAME).children(name),
  );
};

const UseCaseCardView = (
  h: UseCasesH,
  card: UseCaseCard,
  options: { readonly showCreator: boolean },
) => {
  const label = card.actionType === "prompt" ? "Insert Prompt" : "Create";
  const href =
    card.slug === null || card.slug === undefined
      ? null
      : `/use-cases/${card.slug}`;
  const showCreator = options.showCreator && !isSystemCreator(card.creator);

  return h.div
    .key(card.id)
    .class(`${CARD_BASE} ${href === null ? "" : CARD_CLICKABLE}`.trimEnd())
    .children(
      href === null
        ? null
        : h.a
            .attr("href", href)
            .attr("aria-label", card.title)
            .class("absolute inset-0 z-[1] rounded-3xl"),
      h.div
        .class("flex items-start justify-between")
        .children(
          h.div
            .class("flex items-center gap-2")
            .children(WorkflowIcons(h, card.steps, card.icon, card.iconColor)),
          h.div.class("flex items-center gap-2"),
        ),
      h.div.children(
        h.div
          .class("flex items-center gap-2")
          .children(h.h3.class(CARD_TITLE).children(card.title)),
        h.div.class(CARD_DESCRIPTION).children(card.description),
      ),
      h.div.class("mt-auto").children(
        h.div.class(CARD_FOOTER).children(
          h.div.class("min-w-0 space-y-1").children(
            showCreator ? CreatorBadge(h, card) : null,
            card.totalExecutions > 0
              ? h.div.class(EXECUTIONS).children(
                  iconSvg(h, "PlayIcon", {
                    width: 15,
                    height: 15,
                    className: "w-4 text-zinc-500",
                  }),
                  h.span
                    .class("text-nowrap")
                    .children(formatRunCount(card.totalExecutions)),
                )
              : null,
          ),
          h.div
            .class("flex items-center gap-3")
            .children(
              h.span
                .class("relative z-[2]")
                .children(
                  h.button
                    .attr("type", "button")
                    .attr("tabindex", "0")
                    .attr("data-react-aria-pressable", "true")
                    .class(CARD_ACTION)
                    .children(label),
                ),
            ),
        ),
      ),
    );
};

const YourWorkflowsEmpty = (h: UseCasesH) =>
  h.div
    .class("flex h-48 items-center justify-center")
    .children(
      h.div
        .class("text-center space-y-1")
        .children(
          h.p
            .class("text-lg text-foreground-600")
            .children("No workflows found"),
          h.p
            .class("text-sm text-foreground-400 mb-5")
            .children("Create your first workflow to get started"),
          h.a
            .attr("href", "/workflows")
            .children(
              h.button
                .attr("type", "button")
                .attr("tabindex", "0")
                .attr("data-react-aria-pressable", "true")
                .class(EMPTY_CREATE_BUTTON)
                .children("Create"),
            ),
        ),
    );

const ExploreGrid = (h: UseCasesH, cards: readonly UseCaseCard[]) =>
  h.div
    .class(GRID)
    .children(
      cards.map((card) =>
        h.div
          .key(card.id)
          .children(UseCaseCardView(h, card, { showCreator: false })),
      ),
    );

const CommunitySection = (
  h: UseCasesH,
  community: UseCasesPageProps["community"],
) =>
  h.div
    .attr("id", "community-section")
    .class("mt-22 space-y-6")
    .children(
      h.div
        .class("mb-14 text-center")
        .children(
          h.h2
            .class(
              "mb-1 font-serif text-3xl sm:text-5xl md:text-6xl font-normal",
            )
            .children(community.heading),
          h.p
            .class("mx-auto max-w-3xl text-lg text-zinc-300/80")
            .children(community.subtitle),
        ),
      community.cards.length === 0
        ? h.div
            .class("flex h-48 items-center justify-center")
            .children(
              h.div.class("text-foreground-500").children(community.empty),
            )
        : h.div
            .class(GRID)
            .children(
              community.cards.map((card) =>
                UseCaseCardView(h, card, { showCreator: true }),
              ),
            ),
    );

const PublishCta = (h: UseCasesH, cta: UseCasesPageProps["cta"]) =>
  h.div
    .class(
      "mx-auto mt-20 max-w-7xl rounded-4xl bg-black p-6 py-20 text-center relative overflow-hidden outline-zinc-900 outline-2",
    )
    .children(
      h.img
        .attr("src", cta.imageSrc)
        .attr("alt", "Blueprint image")
        .attr("width", String(cta.imageWidth))
        .attr("height", String(cta.imageHeight))
        .class(
          "absolute inset-0 z-0 h-full w-full object-cover opacity-50 blur-[3px]",
        ),
      h.div
        .class("mx-auto space-y-1")
        .children(
          h.h2
            .class(
              "font-serif text-6xl font-normal text-foreground relative z-[1]",
            )
            .children(cta.title),
          h.p.class("text-zinc-400 relative z-[1]").children(cta.description),
          h.a
            .attr("href", cta.href)
            .attr("target", "_blank")
            .attr("rel", "noopener noreferrer")
            .children(
              h.button
                .style(CTA_STYLE)
                .class(CTA_BUTTON)
                .children(cta.linkLabel),
            ),
        ),
    );

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const UseCasesPageDef = Html.component({
  name: "MarketingUseCasesPage",
  props: UseCasesPageProps,
  model: UseCasesModel,
  message: UseCasesMessage,
});

export const UseCasesPageNoDeps = UseCasesPageDef.make({
  init: () => ({ category: "featured" }),

  update: {
    // UseCaseSection's end state: a repeated Featured chip stays put, any
    // other repeated chip falls back to featured. The smooth scroll is not
    // ported.
    SelectedCategory: ($, { category }) => {
      if ($.model.category === category) {
        return category === "featured"
          ? $.model
          : $.evolve({ category: "featured" });
      }
      return $.evolve({ category });
    },
  },

  view: (h, model) => {
    const selected = model.category;
    const filtered = filterCards(h.props.cards, selected);
    const showExplore =
      filtered.length > 0 && selected !== null && selected !== "workflows";

    return h.div
      .class("contents")
      .children(
        h.div
          .class("relative z-1 container mx-auto pb-8 px-4 sm:px-6")
          .children(
            h.div
              .class("mb-8 text-center")
              .children(
                h.h1
                  .class(
                    "mb-1 font-serif text-4xl sm:text-6xl md:text-8xl font-normal",
                  )
                  .children(h.props.heading),
                h.p
                  .class("mx-auto max-w-3xl text-lg text-zinc-300/80")
                  .children(h.props.paragraph),
              ),
            h.div
              .class("w-full")
              .children(
                h.h2.class("sr-only").children("Use cases"),
                h.div
                  .class(CHIP_ROW)
                  .attr("tabindex", "0")
                  .attr("aria-label", "Use case categories")
                  .children(
                    h.props.categories.map((category) =>
                      CategoryChip(h, category, selected === category),
                    ),
                  ),
                showExplore
                  ? ExploreGrid(h, filtered)
                  : filtered.length === 0 &&
                      selected !== null &&
                      selected !== "workflows"
                    ? h.div.class("flex h-48 items-center justify-center")
                    : null,
                selected === "workflows" ? YourWorkflowsEmpty(h) : null,
              ),
            CommunitySection(h, h.props.community),
          ),
        PublishCta(h, h.props.cta),
      );
  },
});

/** Nothing to provide: the page reads its content from props. */
export const UseCasesPage = UseCasesPageNoDeps;

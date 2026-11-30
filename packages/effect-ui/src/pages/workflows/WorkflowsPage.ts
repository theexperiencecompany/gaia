import { Command, Component, Query } from "@effect/ui";
import { Html } from "@effect/ui/html";
import { Effect, Schema } from "effect";
import { AsyncResult } from "effect/reactivity";
import { Api, ApiError } from "../../services/Api";
import {
  type WorkflowsChild,
  type WorkflowsH,
  WorkflowsMessage,
} from "./messages";
import { WorkflowCard, type WorkflowCardData } from "./WorkflowCard";
import { iconSvg } from "./WorkflowIcons";

/**
 * The Workflows page body, ported 1:1 from
 * apps/web/src/features/workflows/components/WorkflowPage.tsx,
 * CommunityBanner.tsx, WorkflowSkeletons.tsx, UseCaseSection.tsx and the
 * shared card.
 *
 * The React page's header (WorkflowsHeader, set with useHeader) stays React and
 * is installed by the EffectWorkflowsBranch adapter. Not ported: the create/edit
 * modals, tooltips, React Aria hover/press states, the chip scroll-into-view,
 * and the integrations catalogue that custom trigger icons need. The card's
 * Create button links to the template's use-case page, where Create lives.
 */

export const TriggerConfigSchema = Schema.Struct({
  type: Schema.String,
  trigger_name: Schema.optional(Schema.NullOr(Schema.String)),
  cron_expression: Schema.optional(Schema.NullOr(Schema.String)),
  next_run: Schema.optional(Schema.NullOr(Schema.String)),
});

export const WorkflowStepSchema = Schema.Struct({ category: Schema.String });

export const WorkflowCreatorSchema = Schema.Struct({
  id: Schema.optional(Schema.NullOr(Schema.String)),
  name: Schema.optional(Schema.NullOr(Schema.String)),
  avatar: Schema.optional(Schema.NullOr(Schema.String)),
});

export const IntegrationRefSchema = Schema.Struct({
  id: Schema.String,
  name: Schema.String,
});

export const WorkflowSchema = Schema.Struct({
  id: Schema.String,
  title: Schema.String,
  description: Schema.String,
  steps: Schema.Array(WorkflowStepSchema),
  icon: Schema.optional(Schema.NullOr(Schema.String)),
  icon_color: Schema.optional(Schema.NullOr(Schema.String)),
  trigger_config: TriggerConfigSchema,
  activated: Schema.Boolean,
  total_executions: Schema.optional(Schema.NullOr(Schema.Number)),
  is_system_workflow: Schema.optional(Schema.NullOr(Schema.Boolean)),
  missing_integrations: Schema.optional(
    Schema.NullOr(Schema.Array(IntegrationRefSchema)),
  ),
  creator: Schema.optional(Schema.NullOr(WorkflowCreatorSchema)),
});

export type Workflow = typeof WorkflowSchema.Type;

export const PublicWorkflowSchema = Schema.Struct({
  id: Schema.String,
  title: Schema.String,
  description: Schema.String,
  slug: Schema.String,
  steps: Schema.Array(WorkflowStepSchema),
  icon: Schema.optional(Schema.NullOr(Schema.String)),
  icon_color: Schema.optional(Schema.NullOr(Schema.String)),
  categories: Schema.optional(Schema.NullOr(Schema.Array(Schema.String))),
  trigger_config: Schema.optional(Schema.NullOr(TriggerConfigSchema)),
  total_executions: Schema.optional(Schema.NullOr(Schema.Number)),
  creator: Schema.optional(Schema.NullOr(WorkflowCreatorSchema)),
});

export type PublicWorkflow = typeof PublicWorkflowSchema.Type;

const WorkflowListResponse = Schema.Struct({
  workflows: Schema.Array(WorkflowSchema),
});

const PublicWorkflowListResponse = Schema.Struct({
  workflows: Schema.Array(PublicWorkflowSchema),
  total: Schema.Number,
});

/** The user's workflows, fresh for a minute like the React query. */
export class ListWorkflows extends Query.Service<ListWorkflows>()(
  "Workflows/ListWorkflows",
  {
    success: Schema.Array(WorkflowSchema),
    error: ApiError,
    staleTime: "60 seconds",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api
          .request("/workflows", { method: "GET" }, WorkflowListResponse)
          .pipe(Effect.map((response) => response.workflows));
    }),
  );
}

/** The first page of the explore catalogue (25, offset 0), like the React page. */
export class ListExploreWorkflows extends Query.Service<ListExploreWorkflows>()(
  "Workflows/ListExploreWorkflows",
  {
    success: PublicWorkflowListResponse,
    error: ApiError,
    staleTime: "5 minutes",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api.request(
          "/workflows/explore?limit=25&offset=0",
          { method: "GET" },
          PublicWorkflowListResponse,
        );
    }),
  );
}

/** The first page of the community catalogue (12, offset 0). */
export class ListCommunityWorkflows extends Query.Service<ListCommunityWorkflows>()(
  "Workflows/ListCommunityWorkflows",
  {
    success: PublicWorkflowListResponse,
    error: ApiError,
    staleTime: "5 minutes",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return () =>
        api.request(
          "/workflows/community?limit=12&offset=0",
          { method: "GET" },
          PublicWorkflowListResponse,
        );
    }),
  );
}

/** Both grids' Try Again: refetch the list and the public catalogues. */
export class RefreshWorkflows extends Command.Service<RefreshWorkflows>()(
  "Workflows/RefreshWorkflows",
  {
    invalidates: () => [
      ListWorkflows,
      ListExploreWorkflows,
      ListCommunityWorkflows,
    ],
  },
) {
  static readonly layer = this.toLayer(Effect.succeed(() => Effect.void));
}

// HeroUI Button class strings computed from @heroui/theme.
const BUTTON_BASE =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 gap-2 [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none data-[hover=true]:opacity-hover";
const BUTTON_SECONDARY = `${BUTTON_BASE} px-4 min-w-20 h-10 text-small rounded-medium bg-default/40 text-default-700`;
const BUTTON_PRIMARY = `${BUTTON_BASE} px-4 min-w-20 h-10 text-small rounded-medium bg-primary text-primary-foreground`;
const BUTTON_TRY_AGAIN = `${BUTTON_BASE} px-3 min-w-16 h-8 text-tiny rounded-small bg-default/40 text-default-700`;

// HeroUI Skeleton class strings computed from @heroui/theme.
const SKELETON_BASE =
  "group relative overflow-hidden bg-content3 dark:bg-content2 pointer-events-none before:opacity-100 before:absolute before:inset-0 before:-translate-x-full before:border-t before:border-content4/30 before:bg-gradient-to-r before:from-transparent before:via-content4 dark:before:via-default-700/10 before:to-transparent after:opacity-100 after:absolute after:inset-0 after:-z-10 after:bg-content3 dark:after:bg-content2 data-[loaded=true]:pointer-events-auto data-[loaded=true]:overflow-visible data-[loaded=true]:!bg-transparent data-[loaded=true]:before:opacity-0 data-[loaded=true]:before:-z-10 data-[loaded=true]:before:animate-none data-[loaded=true]:after:opacity-0 before:animate-shimmer transition-background !duration-300";
const SKELETON_CONTENT =
  "opacity-0 group-data-[loaded=true]:opacity-100 transition-opacity motion-reduce:transition-none !duration-300";

const GRID_CLASS =
  "grid grid-cols-1 gap-6 @md:grid-cols-2 @3xl:grid-cols-3 @5xl:grid-cols-4";
const EXPLORE_GRID_CLASS =
  "grid grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-4 xl:grid-cols-4";

// HeroUI Chip size="lg": solid primary when selected, flat default otherwise,
// with the exact className the React category chip passes.
const CATEGORY_CHIP_BASE =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-2 h-8 text-medium rounded-full";
const CATEGORY_CHIP_SELECTED = `${CATEGORY_CHIP_BASE} bg-primary text-primary-foreground cursor-pointer capitalize font-light! backdrop-blur-2xl!`;
const CATEGORY_CHIP_UNSELECTED = `${CATEGORY_CHIP_BASE} bg-default/40 cursor-pointer bg-white/5! text-foreground-500 capitalize font-light! backdrop-blur-2xl!`;
const CATEGORY_CHIP_CONTENT = "flex-1 text-inherit font-normal px-2";

const Skeleton = (h: WorkflowsH, className: string) =>
  h.div
    .class(`${SKELETON_BASE} ${className}`)
    .children(h.div.class(SKELETON_CONTENT));

const WorkflowCardSkeleton = (h: WorkflowsH) =>
  h.div
    .class(
      "relative z-1 flex h-full min-h-fit w-full flex-col gap-2 rounded-3xl outline-1 bg-zinc-800 outline-zinc-800/70 p-4",
    )
    .children(
      h.div
        .class("flex items-start justify-between")
        .children(
          h.div
            .class("flex min-h-8 items-center gap-2")
            .children(
              Skeleton(h, "h-8 w-8 rounded-lg"),
              Skeleton(h, "h-8 w-8 rounded-lg"),
              Skeleton(h, "h-8 w-8 rounded-lg"),
            ),
        ),
      h.div.children(
        Skeleton(h, "mb-2 h-6 w-3/4 rounded-lg"),
        Skeleton(h, "h-4 w-full rounded-lg"),
        Skeleton(h, "mt-1 h-4 w-2/3 rounded-lg"),
      ),
      h.div
        .class("mt-auto")
        .children(
          h.div
            .class("mt-1 flex items-center justify-between gap-2")
            .children(
              h.div
                .class("space-y-1")
                .children(
                  Skeleton(h, "h-3 w-20 rounded-lg"),
                  Skeleton(h, "h-3 w-16 rounded-lg"),
                ),
              Skeleton(h, "h-8 w-20 rounded-lg"),
            ),
        ),
    );

const WorkflowListSkeleton = (h: WorkflowsH) =>
  h.div
    .class(GRID_CLASS)
    .children(
      Array.from({ length: 8 }, (_, index) =>
        WorkflowCardSkeleton(h).key(String(index)),
      ),
    );

const TryAgainButton = (h: WorkflowsH) =>
  h.button
    .attr("type", "button")
    .attr("tabindex", "0")
    .attr("data-react-aria-pressable", "true")
    .class(BUTTON_TRY_AGAIN)
    .on("click", WorkflowsMessage.PressedTryAgain())
    .children(
      iconSvg(h, "RedoIcon", {
        width: 24,
        height: 24,
        className: "h-4 w-4",
        decorative: true,
      }),
      "Try Again",
    );

const renderError = (h: WorkflowsH, message: string) =>
  h.div
    .class("flex flex-col items-center justify-center space-y-4 py-1")
    .children(
      h.p.class("text-foreground-400").children(message),
      TryAgainButton(h),
    );

const renderEmpty = (h: WorkflowsH, title: string, description: string) =>
  h.div
    .class(
      "flex flex-col items-center justify-center space-y-4 rounded-3xl bg-zinc-800/30 border-dashed border-2 border-zinc-800 py-16",
    )
    .children(
      h.div
        .class("text-center")
        .children(
          h.h3.class("text-lg font-medium text-zinc-300").children(title),
          h.p.class("mt-2 text-sm text-zinc-500").children(description),
        ),
    );

const renderSection = (
  h: WorkflowsH,
  title: string,
  description: string,
  children: WorkflowsChild,
  count?: number,
) =>
  h.div
    .class("mt-12 flex flex-col gap-3")
    .children(
      h.div
        .class("flex flex-col space-y-1")
        .children(
          h.div
            .class("flex items-center gap-2")
            .children(
              h.h2.class("text-2xl font-medium text-zinc-100").children(title),
              count !== undefined && count > 0
                ? h.span
                    .class(
                      "rounded-full bg-zinc-800 px-2.5 py-0.5 text-sm font-medium text-zinc-400",
                    )
                    .children(String(count))
                : null,
            ),
          h.p.class("font-light text-zinc-500").children(description),
        ),
      children,
    );

const userCardData = (workflow: Workflow): WorkflowCardData => ({
  id: workflow.id,
  title: workflow.title,
  description: workflow.description,
  steps: workflow.steps,
  icon: workflow.icon,
  iconColor: workflow.icon_color,
  totalExecutions: workflow.total_executions ?? 0,
  creator: workflow.creator,
  trigger: workflow.trigger_config,
  activated: workflow.activated,
  missingIntegrations: workflow.missing_integrations,
  isSystemWorkflow: workflow.is_system_workflow ?? false,
});

const publicCardData = (workflow: PublicWorkflow): WorkflowCardData => ({
  id: workflow.id,
  title: workflow.title,
  description: workflow.description,
  steps: workflow.steps,
  icon: workflow.icon,
  iconColor: workflow.icon_color,
  totalExecutions: workflow.total_executions ?? 0,
  creator: workflow.creator,
  trigger: workflow.trigger_config,
  activated: false,
  missingIntegrations: null,
  isSystemWorkflow: false,
});

/** `convertToUseCase` gives a public card with no categories the featured one. */
const publicCategories = (workflow: PublicWorkflow): readonly string[] =>
  workflow.categories ?? ["featured"];

/** The category chips useUseCaseCategories derives for this section. */
const exploreCategories = (
  workflows: readonly PublicWorkflow[],
): readonly string[] => {
  const dynamic = Array.from(
    new Set(workflows.flatMap((workflow) => publicCategories(workflow))),
  ).toSorted((a, b) => a.localeCompare(b));

  return [
    "all",
    "featured",
    ...dynamic.filter((category) => category !== "featured"),
  ];
};

/** `filterUseCases`: null is the featured fallback, "all" is everything. */
const filterExploreWorkflows = (
  workflows: readonly PublicWorkflow[],
  selected: string | null,
): readonly PublicWorkflow[] => {
  if (selected === null) {
    return workflows.filter((workflow) =>
      publicCategories(workflow).includes("featured"),
    );
  }
  if (selected === "all") return workflows;
  return workflows.filter((workflow) =>
    publicCategories(workflow).includes(selected),
  );
};

const categoryLabel = (category: string): string => {
  if (category === "all") return "All";
  if (category === "featured") return "Featured";
  if (category === "workflows") return "Your Workflows";
  return category;
};

const CategoryChip = (h: WorkflowsH, category: string, selected: boolean) => {
  const startContent =
    category === "featured"
      ? (iconSvg(h, "StarAward01Icon", { width: 18, height: 18 })?.class(
          "max-h-[80%]",
        ) ?? null)
      : category === "workflows"
        ? (iconSvg(h, "WorkflowCircle03Icon", { width: 18, height: 18 })?.class(
            "max-h-[80%]",
          ) ?? null)
        : null;

  return h.div
    .key(category)
    .class("shrink-0")
    .children(
      h.div
        .class(selected ? CATEGORY_CHIP_SELECTED : CATEGORY_CHIP_UNSELECTED)
        .on("click", WorkflowsMessage.SelectedCategory({ category }))
        .children(
          startContent ?? null,
          h.span
            .class(
              startContent === null
                ? CATEGORY_CHIP_CONTENT
                : `${CATEGORY_CHIP_CONTENT} pl-1`,
            )
            .children(categoryLabel(category)),
        ),
    );
};

const ExploreSection = (
  h: WorkflowsH,
  model: { readonly category: string | null },
  explore: readonly PublicWorkflow[],
) => {
  const selected = model.category;
  const filtered = filterExploreWorkflows(explore, selected);

  return h.div.class("w-full").children(
    h.div
      .class(
        "mb-6 flex flex-nowrap overflow-x-auto [-ms-overflow-style:none] [scrollbar-width:none] [&::-webkit-scrollbar]:hidden items-center gap-2",
      )
      .attr("tabindex", "0")
      .attr("aria-label", "Workflow categories")
      .children(
        exploreCategories(explore).map((category) =>
          CategoryChip(h, category, selected === category),
        ),
      ),
    filtered.length > 0 && selected !== null && selected !== "workflows"
      ? h.div
          .class(EXPLORE_GRID_CLASS)
          .children(
            filtered.map((workflow) =>
              h.div
                .key(workflow.id)
                .children(
                  WorkflowCard(
                    h,
                    publicCardData(workflow),
                    "explore",
                    `/use-cases/${workflow.slug}`,
                  ),
                ),
            ),
          )
      : filtered.length === 0 && selected !== null && selected !== "workflows"
        ? h.div.class("flex h-48 items-center justify-center")
        : null,
  );
};

const UserWorkflowGrid = (h: WorkflowsH, workflows: readonly Workflow[]) =>
  h.div
    .class("flex flex-col gap-6")
    .children(
      workflows.length === 0
        ? renderEmpty(
            h,
            "No workflows yet",
            "Create your first workflow to get started",
          )
        : h.div
            .class(GRID_CLASS)
            .children(
              workflows.map((workflow) =>
                WorkflowCard(
                  h,
                  userCardData(workflow),
                  "user",
                  `/workflows?id=${workflow.id}`,
                ),
              ),
            ),
    );

const CommunityBanner = (h: WorkflowsH) =>
  h.div.class("relative overflow-hidden rounded-3xl bg-zinc-800/50").children(
    h.div
      .class(
        "relative z-10 flex flex-wrap items-center justify-between gap-4 p-4",
      )
      .children(
        h.div.class("flex min-w-72 flex-1 items-center gap-4").children(
          h.div
            .class(
              "flex h-12 w-12 shrink-0 items-center justify-center rounded-xl bg-primary/20",
            )
            .children(
              iconSvg(h, "UserGroupIcon", {
                width: 24,
                height: 24,
                className: "h-6 w-6 text-primary",
              }),
            ),
          h.div.children(
            h.h3
              .class("text-lg font-medium text-white")
              .children("Explore the Community"),
            h.p
              .class("text-sm text-zinc-400")
              .children(
                "Discover community workflows or publish your own for others to use.",
              ),
          ),
        ),
        h.div.class("flex shrink-0 flex-wrap gap-3").children(
          h.a
            .attr("role", "button")
            .attr("tabindex", "0")
            .attr("data-react-aria-pressable", "true")
            .attr("href", "/use-cases")
            .class(BUTTON_SECONDARY)
            .children(
              "Browse Use Cases",
              iconSvg(h, "ArrowRight02Icon", {
                width: 24,
                height: 24,
                className: "h-4 w-4",
                decorative: true,
              }),
            ),
          h.button
            .attr("type", "button")
            .attr("tabindex", "0")
            .attr("data-react-aria-pressable", "true")
            .class(BUTTON_PRIMARY)
            .children(
              "Create New Workflow",
              iconSvg(h, "ZapIcon", {
                width: 24,
                height: 24,
                className: "h-4 w-4",
                decorative: true,
              }),
            ),
        ),
      ),
  );

const WorkflowsModel = Schema.Struct({
  category: Schema.NullOr(Schema.String),
});

const WorkflowsPageDef = Html.component({
  name: "WorkflowsPage",
  model: WorkflowsModel,
  message: WorkflowsMessage,
  queries: {
    workflows: { query: ListWorkflows, args: () => ({}) },
    explore: { query: ListExploreWorkflows, args: () => ({}) },
    community: { query: ListCommunityWorkflows, args: () => ({}) },
  },
});

export const WorkflowsPageNoDeps = WorkflowsPageDef.make({
  init: () => ({ category: "featured" }),

  update: {
    PressedTryAgain: ($) => $.run(RefreshWorkflows.make()),
    // handleCategoryClick's end state: a repeated non-featured chip falls back
    // to featured, while a repeated Featured chip stays put. The 50ms scroll
    // and the 100ms unselect/reselect flicker are not ported.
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
    const explore = AsyncResult.matchWithError(h.queries.explore, {
      onInitial: () => WorkflowListSkeleton(h),
      onError: () => null,
      onDefect: () => null,
      onSuccess: ({ value }) =>
        value.workflows.length > 0
          ? ExploreSection(h, model, value.workflows)
          : null,
    });

    const community = AsyncResult.matchWithError(h.queries.community, {
      onInitial: () => WorkflowListSkeleton(h),
      onError: (error) => renderError(h, error.message),
      onDefect: () => renderError(h, "Failed to fetch community workflows"),
      onSuccess: ({ value }) =>
        value.workflows.length === 0
          ? renderEmpty(
              h,
              "No community workflows yet",
              "Be the first to publish a workflow to the community",
            )
          : h.div
              .class(GRID_CLASS)
              .children(
                value.workflows.map((workflow) =>
                  WorkflowCard(
                    h,
                    publicCardData(workflow),
                    "community",
                    `/use-cases/${workflow.slug}`,
                  ),
                ),
              ),
    });

    return h.div
      .class("@container space-y-8 overflow-y-auto p-4 sm:p-6 md:p-8")
      .attr("tabindex", "0")
      .attr("aria-label", "Workflows")
      .children(
        h.div.class("mb-6").children(CommunityBanner(h)),
        AsyncResult.match(h.queries.workflows, {
          onInitial: () =>
            h.div
              .class("flex flex-col gap-6")
              .children(WorkflowListSkeleton(h)),
          onFailure: () =>
            h.div
              .class("flex flex-col gap-6")
              .children(renderError(h, "Failed to load workflows")),
          onSuccess: ({ value }) => UserWorkflowGrid(h, value),
        }),
        renderSection(
          h,
          "Explore & Discover",
          "See what's possible with real examples that actually work!",
          explore,
          AsyncResult.match(h.queries.explore, {
            onInitial: () => undefined,
            onFailure: () => undefined,
            onSuccess: ({ value }) => value.total,
          }),
        ),
        renderSection(
          h,
          "Community Workflows",
          "Check out what others have built and grab anything that looks useful!",
          community,
        ),
      );
  },
});

export const WorkflowsPage = WorkflowsPageNoDeps.pipe(
  Component.provide([
    ListWorkflows.layer,
    ListExploreWorkflows.layer,
    ListCommunityWorkflows.layer,
    RefreshWorkflows.layer,
  ]),
);

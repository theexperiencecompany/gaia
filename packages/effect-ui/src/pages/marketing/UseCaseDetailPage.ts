import { Command, Component, Query, UiSchema, type View } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Effect, Schema } from "effect";
import { AsyncResult } from "effect/reactivity";
import { Api, ApiError } from "../../services/Api";
import {
  WORKFLOW_ICON_BG_ALPHA,
  WORKFLOW_ICON_SLUGS,
} from "../workflows/workflowIconData.generated";
import {
  formatRunCount,
  getTriggerDisplayInfo,
  isSystemCreator,
  normalizeCategoryName,
  resolveCreatorAvatar,
  resolveCreatorName,
} from "../workflows/workflowPresentation";
import { DETAIL_GLYPHS } from "./detailIcons";
import { BreadcrumbSchema, heroBreadcrumbs } from "./heroBreadcrumbs";
import { iconSvg, toolCategoryIcon, WorkflowIcons } from "./hubIcons";

/**
 * `/use-cases/[slug]`, ported 1:1 from
 * apps/web/src/app/[locale]/(landing)/use-cases/[slug]/client.tsx and the
 * components it composes: UseCaseDetailLayout, MetaInfoCard, ToolsList,
 * ShareButton, WorkflowSteps/WorkflowStep, YouMightAlsoLike,
 * UnifiedWorkflowCard (variant="community") and PublishWorkflowCTA.
 *
 * The route resolves the curated explore workflow or the public community
 * workflow server-side and hands the page the same derived facts the React
 * client computes: title, prompt, creator, tools, steps, run count and
 * breadcrumbs. `FinalSection` stays React below the page.
 *
 * "You might also like" is the one fetched section: it issues the same
 * `/workflows/explore?limit=50&offset=0` request the React section makes on
 * mount and applies the same category-first, popularity-sorted slice of six.
 *
 * Painted without their actions, the resting-state contract the hub ports use:
 * "Add to your GAIA" (workflow creation needs auth), and the related cards'
 * "Create" button (the card still links to its use case). Share copies the
 * link and flips to "Copied link"; the toast and the 2s reset are not ported.
 * ToolsList paints its collapsed chip row; its expand toggle is not ported.
 *
 * `next/image` is replaced by plain `<img>` at the same `src`, `width` and
 * `height`; `next/link` by the `<a href>` it renders.
 */

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

const CreatorSchema = Schema.Struct({
  name: Schema.String,
  avatar: Schema.optional(Schema.NullOr(Schema.String)),
});

const ToolSchema = Schema.Struct({
  category: Schema.String,
});

const DetailStepSchema = Schema.Struct({
  id: Schema.String,
  title: Schema.String,
  description: Schema.String,
  category: Schema.String,
});

const UseCaseDetailProps = Schema.Struct({
  title: Schema.String,
  description: Schema.optional(Schema.NullOr(Schema.String)),
  prompt: Schema.optional(Schema.NullOr(Schema.String)),
  icon: Schema.optional(Schema.NullOr(Schema.String)),
  iconColor: Schema.optional(Schema.NullOr(Schema.String)),
  /** The canonical slug the share link and related filter use. */
  slug: Schema.String,
  shareUrl: Schema.String,
  breadcrumbs: Schema.Array(BreadcrumbSchema),
  creator: Schema.optional(Schema.NullOr(CreatorSchema)),
  tools: Schema.Array(ToolSchema),
  sourceIntegration: Schema.optional(
    Schema.NullOr(
      Schema.Struct({
        id: Schema.String,
        label: Schema.String,
      }),
    ),
  ),
  runCount: Schema.String,
  /** Shown only for a community workflow whose trigger is not manual. */
  trigger: Schema.optional(
    Schema.NullOr(
      Schema.Struct({
        type: Schema.String,
        triggerName: Schema.optional(Schema.NullOr(Schema.String)),
        cronExpression: Schema.optional(Schema.NullOr(Schema.String)),
      }),
    ),
  ),
  steps: Schema.Array(DetailStepSchema),
  categories: Schema.Array(Schema.String),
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

export type UseCaseDetailProps = typeof UseCaseDetailProps.Type;

const UseCaseDetailModel = Schema.Struct({
  copied: Schema.Boolean,
});

export type UseCaseDetailModel = typeof UseCaseDetailModel.Type;

export const UseCaseDetailMessage = UiSchema.TaggedEnum({
  PressedShare: {},
  CopiedShareLink: {},
  ShareCopyFailed: {},
});

type UseCaseDetailH = H<typeof UseCaseDetailMessage.Type>;

// ---------------------------------------------------------------------------
// Related workflows
// ---------------------------------------------------------------------------

const RelatedCreatorSchema = Schema.Struct({
  id: Schema.optional(Schema.NullOr(Schema.String)),
  name: Schema.optional(Schema.NullOr(Schema.String)),
  avatar: Schema.optional(Schema.NullOr(Schema.String)),
});

const RelatedWorkflowSchema = Schema.Struct({
  id: Schema.String,
  title: Schema.String,
  description: Schema.String,
  slug: Schema.optional(Schema.NullOr(Schema.String)),
  icon: Schema.optional(Schema.NullOr(Schema.String)),
  icon_color: Schema.optional(Schema.NullOr(Schema.String)),
  steps: Schema.Array(Schema.Struct({ category: Schema.String })),
  categories: Schema.optional(Schema.NullOr(Schema.Array(Schema.String))),
  total_executions: Schema.optional(Schema.NullOr(Schema.Number)),
  creator: Schema.optional(Schema.NullOr(RelatedCreatorSchema)),
});

type RelatedWorkflow = typeof RelatedWorkflowSchema.Type;

export type RelatedWorkflows = readonly RelatedWorkflow[];

/** GET /workflows/explore: the catalogue `YouMightAlsoLike` reads on mount. */
export class GetRelatedWorkflows extends Query.Service<GetRelatedWorkflows>()(
  "Marketing/GetRelatedWorkflows",
  {
    args: { limit: Schema.Number, offset: Schema.Number },
    success: Schema.Struct({ workflows: Schema.Array(RelatedWorkflowSchema) }),
    error: ApiError,
    staleTime: "60 seconds",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return (args: {
        readonly limit: number;
        readonly offset: number;
      }): Effect.Effect<
        { readonly workflows: readonly RelatedWorkflow[] },
        ApiError
      > =>
        api.request(
          `/workflows/explore?limit=${args.limit}&offset=${args.offset}`,
          { method: "GET" },
          Schema.Struct({ workflows: Schema.Array(RelatedWorkflowSchema) }),
        );
    }),
  );
}

/** `copyText`'s clipboard write, without the fallback path. */
export class CopyShareLink extends Command.Service<CopyShareLink>()(
  "Marketing/CopyShareLink",
  {
    args: { url: Schema.String },
    success: UseCaseDetailMessage,
  },
) {
  static readonly layer = this.toLayer(({ url }) =>
    Effect.tryPromise({
      try: () => navigator.clipboard.writeText(url),
      catch: () => undefined,
    }).pipe(
      Effect.match({
        onSuccess: () => UseCaseDetailMessage.CopiedShareLink(),
        onFailure: () => UseCaseDetailMessage.ShareCopyFailed(),
      }),
    ),
  );
}

/** The fetch settled with nothing to show, exactly when the React section renders null. */
const EMPTY_RELATED: RelatedWorkflows = [];

// ---------------------------------------------------------------------------
// Classes
// ---------------------------------------------------------------------------

// HeroUI Button variant="flat" (default color md), plus the call site's
// className, computed from @heroui/theme.
const SHARE_BUTTON =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-4 min-w-20 h-10 text-small gap-2 rounded-medium [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-default/40 data-[hover=true]:opacity-hover font-light text-zinc-400";

// `RaisedButton` with color="#00bbff" and className="shrink-0".
const ADD_BUTTON =
  "inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:bg-gradient-to-b before:to-transparent cursor-pointer transition-transform duration-200 active:scale-[0.96] subpixel-antialiased gap-2 h-10 px-4 py-2 rounded-xl before:rounded-xl shrink-0 hover:bg-[color:var(--hover-bg)] before:border-[color:var(--border)] before:from-[color:var(--gradient)] hover:opacity-80";

// PublishWorkflowCTA's `RaisedButton className="mt-5"`, same color.
const CTA_BUTTON =
  "inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:bg-gradient-to-b before:to-transparent cursor-pointer transition-transform duration-200 active:scale-[0.96] subpixel-antialiased gap-2 h-10 px-4 py-2 rounded-xl before:rounded-xl mt-5 hover:bg-[color:var(--hover-bg)] before:border-[color:var(--border)] before:from-[color:var(--gradient)] hover:opacity-80";

const RAISED_STYLE = {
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

const META_CARD = "flex items-center gap-2.5 rounded-2xl bg-zinc-900 px-4 py-2";
const META_LABEL = "text-xs text-zinc-500";
const META_VALUE = "text-sm font-medium text-foreground";

// UnifiedWorkflowCard variant="community" at rest (no blur), with the linked
// href and the creator byline.
const CARD_BASE =
  "group relative z-1 flex h-full min-h-fit w-full flex-col gap-2 rounded-3xl outline-1 bg-zinc-800 outline-zinc-800/70 p-4 transition-all select-none";
const CARD_CLICKABLE = "cursor-pointer hover:bg-zinc-700/50";
// HeroUI Button color="primary" size="sm" variant="solid" + "font-medium rounded-xl".
const CARD_ACTION =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-3 min-w-16 h-8 text-tiny gap-2 [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-primary text-primary-foreground data-[hover=true]:opacity-hover font-medium rounded-xl";

// WorkflowStep size="large": the category Chip after tailwind-merge.
const STEP_CHIP =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-7 rounded-medium bg-default/40 text-default-700 py-5! pl-2 space-x-1 truncate text-sm";
const CHIP_CONTENT = "flex-1 text-inherit font-normal px-2";

/** `getToolDisplayName` from libs/shared/ts/src/icons/tool-icon-config.ts. */
const TOOL_DISPLAY_NAMES: Readonly<Record<string, string>> = {
  gaia: "GAIA",
  gmail: "Gmail",
  googlecalendar: "Google Calendar",
  googledocs: "Google Docs",
  googlesheets: "Google Sheets",
  googledrive: "Google Drive",
  github: "GitHub",
  linkedin: "LinkedIn",
  whatsapp: "WhatsApp",
  youtube: "YouTube",
  todos: "Todos",
  reminders: "Reminders",
  documents: "Documents",
  memory: "Memory",
  search: "Search",
};

const toolDisplayName = (category: string): string => {
  const known = TOOL_DISPLAY_NAMES[normalizeCategoryName(category)];
  if (known) return known;
  return category
    .replaceAll("_", " ")
    .replace(/\b\w/g, (character) => character.toUpperCase());
};

/** The 18px glyph on the Share button, with the aria attributes its Button clone adds. */
const shareGlyph = (h: UseCaseDetailH, name: "Copy01Icon" | "Tick02Icon") => {
  const glyph = DETAIL_GLYPHS[name];
  const evenOdd = glyph?.evenOdd ?? [];

  return h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("aria-hidden", "true")
    .attrs({ focusable: "false" } as Record<string, string>)
    .attr("width", "18")
    .attr("height", "18")
    .attr("viewBox", "0 0 24 24")
    .attr("fill", "currentColor")
    .attr("stroke", "none")
    .attr("stroke-width", "0")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .children(
      (glyph?.paths ?? []).map((d, index) => {
        const path = h.path
          .key(String(index))
          .attr("d", d)
          .attr("fill", "currentColor");
        return evenOdd.includes(index)
          ? path.attr("fill-rule", "evenodd")
          : path;
      }),
    );
};

const ShareButton = (h: UseCaseDetailH, copied: boolean) =>
  h.button
    .attr("type", "button")
    .attr("tabindex", "0")
    .attr("data-react-aria-pressable", "true")
    .class(SHARE_BUTTON)
    .on("click", UseCaseDetailMessage.PressedShare())
    .children(
      shareGlyph(h, copied ? "Tick02Icon" : "Copy01Icon"),
      copied ? "Copied link" : "Share",
    );

const AddButton = (h: UseCaseDetailH) =>
  h.button.style(RAISED_STYLE).class(ADD_BUTTON).children("Add to your GAIA");

/** `renderHeroIcon`: the chosen workflow icon on its tinted rounded tile. */
const heroIcon = (
  h: UseCaseDetailH,
  icon: string | null,
  iconColor: string | null,
) => {
  if (icon === null || !WORKFLOW_ICON_SLUGS.includes(icon)) return null;
  const color = iconColor ?? "#72a3fe";

  return h.div
    .class("flex size-12 shrink-0 items-center justify-center rounded-xl")
    .style({ backgroundColor: `${color}${WORKFLOW_ICON_BG_ALPHA}` })
    .children(iconSvg(h, icon, { width: 26, height: 26, color }));
};

const MetaInfoCard = (
  h: UseCaseDetailH,
  icon: View.Content<typeof UseCaseDetailMessage.Type, never> | null,
  label: string,
  value: string | View.Content<typeof UseCaseDetailMessage.Type, never>,
) =>
  h.div
    .class(META_CARD)
    .children(
      icon,
      h.div
        .class("flex flex-col")
        .children(
          h.span.class(META_LABEL).children(label),
          h.span.class(META_VALUE).children(value),
        ),
    );

const CreatorCard = (
  h: UseCaseDetailH,
  creator: {
    readonly name: string;
    readonly avatar?: string | null | undefined;
  },
) =>
  MetaInfoCard(
    h,
    h.div
      .class(
        "flex h-6 w-6 shrink-0 items-center justify-center overflow-hidden rounded-full",
      )
      .children(
        creator.avatar
          ? h.img
              .attr("src", creator.avatar)
              .attr("alt", creator.name)
              .attr("width", "100")
              .attr("height", "100")
              .class("object-contain")
          : iconSvg(h, "UserCircle02Icon", {
              width: 24,
              height: 24,
              className: "h-6 w-6 text-zinc-300",
            }),
      ),
    "Created by",
    creator.name,
  );

/** `ToolsList` at rest: one chip row with up to three tilted icons. */
const ToolsCard = (
  h: UseCaseDetailH,
  tools: ReadonlyArray<{ readonly category: string }>,
) =>
  h.button
    .attr("type", "button")
    .class("inline-block")
    .children(
      h.div
        .class(
          "flex h-[52px] cursor-pointer items-center gap-2.5 rounded-2xl bg-zinc-900 px-4 py-2 transition-colors hover:bg-zinc-800",
        )
        .children(
          h.div.class("flex min-h-8 items-center -space-x-1.5").children(
            tools.slice(0, 3).map((tool, index) => {
              const icon = toolCategoryIcon(h, tool.category, {
                size: 25,
                showBackground: true,
              });
              if (!icon) return null;

              return h.div
                .key(tool.category)
                .class("relative flex min-w-8 items-center justify-center")
                .style({
                  rotate:
                    tools.length > 1
                      ? index % 2 === 0
                        ? "8deg"
                        : "-8deg"
                      : "0deg",
                  zIndex: String(index),
                })
                .children(icon);
            }),
          ),
          h.span
            .class("text-sm font-medium whitespace-nowrap text-foreground")
            .children(
              `${tools.length} ${tools.length === 1 ? "Tool" : "Tools"}`,
            ),
        ),
    );

const SourceIntegrationCard = (
  h: UseCaseDetailH,
  integration: { readonly id: string; readonly label: string },
) =>
  MetaInfoCard(
    h,
    toolCategoryIcon(h, integration.id, { size: 28, showBackground: false }),
    "Included with",
    integration.label,
  );

const TriggerCard = (
  h: UseCaseDetailH,
  trigger: {
    readonly type: string;
    readonly triggerName?: string | null | undefined;
    readonly cronExpression?: string | null | undefined;
  },
) => {
  const display = getTriggerDisplayInfo({
    type: trigger.type,
    trigger_name: trigger.triggerName,
    cron_expression: trigger.cronExpression,
  });

  return MetaInfoCard(
    h,
    display.integrationId
      ? toolCategoryIcon(h, display.integrationId, {
          size: 20,
          showBackground: false,
        })
      : null,
    "Trigger",
    h.span.class("capitalize").children(display.label),
  );
};

const RunCountCard = (h: UseCaseDetailH, runCount: string) =>
  MetaInfoCard(
    h,
    iconSvg(h, "PlayIcon", {
      width: 24,
      height: 24,
      className: "h-7 w-7 text-zinc-400",
    }),
    "Total runs",
    runCount,
  );

/** `WorkflowStep` at size="large" inside `WorkflowSteps`. */
const StepRow = (
  h: UseCaseDetailH,
  step: {
    readonly id: string;
    readonly title: string;
    readonly description: string;
    readonly category: string;
  },
  index: number,
) =>
  h.div
    .key(step.id)
    .class("relative flex items-start gap-5")
    .children(
      h.div
        .class(
          "relative z-10 mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-primary",
        )
        .children(
          h.span
            .class("text-sm font-semibold text-black")
            .children(String(index + 1)),
        ),
      h.div.class("flex-1 space-y-2").children(
        h.div.class("flex items-center gap-2").children(
          h.div
            .attr("title", toolDisplayName(step.category))
            .attr("aria-label", toolDisplayName(step.category))
            .class(STEP_CHIP)
            .children(
              h.div.class("max-h-[80%] min-w-fit").children(
                toolCategoryIcon(h, step.category, {
                  size: 22,
                  showBackground: false,
                }),
              ),
              h.span
                .class(CHIP_CONTENT)
                .children(toolDisplayName(step.category)),
            ),
        ),
        h.div
          .class("flex flex-col items-start")
          .children(
            h.h3
              .class("text-base leading-relaxed font-medium text-zinc-100")
              .children(step.title),
            h.p
              .class("text-sm leading-relaxed text-zinc-400")
              .children(step.description),
          ),
      ),
    );

const StepsPanel = (h: UseCaseDetailH, steps: UseCaseDetailProps["steps"]) =>
  h.div
    .class("w-fit shrink-0")
    .children(
      h.div
        .class("sticky top-8 rounded-3xl bg-zinc-900 p-6 pb-2")
        .children(
          h.h2
            .class("mb-2 text-sm font-medium text-zinc-500")
            .children("Steps"),
          h.div
            .class("relative pb-5")
            .children(
              h.div.class(
                "absolute top-5 bottom-8 left-[15px] w-px bg-linear-to-b from-primary via-primary/80 to-transparent",
              ),
              h.div
                .class("space-y-6")
                .children(steps.map((step, index) => StepRow(h, step, index))),
            ),
        ),
    );

const PromptCard = (h: UseCaseDetailH, prompt: string) =>
  h.div
    .class("h-full rounded-3xl bg-zinc-900 p-6")
    .children(
      h.div.class("mb-2 text-sm font-medium text-zinc-500").children("Prompt"),
      h.p.class("whitespace-pre-wrap text-zinc-300").children(prompt),
    );

/** `UnifiedWorkflowCard` variant="community", href set, creator shown. */
const RelatedCard = (h: UseCaseDetailH, workflow: RelatedWorkflow) => {
  const creator = workflow.creator ?? null;
  const href =
    workflow.slug === null || workflow.slug === undefined
      ? null
      : `/use-cases/${workflow.slug}`;
  const totalExecutions = workflow.total_executions ?? 0;
  const avatar = resolveCreatorAvatar(creator);
  const name = resolveCreatorName(creator);
  const cardClass = `${CARD_BASE} ${CARD_CLICKABLE}`;
  const card = h.div.key(workflow.id).class(cardClass);
  const linked =
    href === null ? card.attr("role", "button").attr("tabindex", "0") : card;

  return linked.children(
    href === null
      ? null
      : h.a
          .attr("href", href)
          .attr("aria-label", workflow.title)
          .class("absolute inset-0 z-[1] rounded-3xl"),
    h.div
      .class("flex items-start justify-between")
      .children(
        h.div
          .class("flex items-center gap-2")
          .children(
            WorkflowIcons(
              h,
              workflow.steps,
              workflow.icon,
              workflow.icon_color,
            ),
          ),
        h.div.class("flex items-center gap-2"),
      ),
    h.div.children(
      h.div
        .class("flex items-center gap-2")
        .children(
          h.h3
            .class("line-clamp-2 text-lg font-medium")
            .children(workflow.title),
        ),
      h.div
        .class("mt-1 line-clamp-2 min-h-8 flex-1 text-xs text-zinc-500")
        .children(workflow.description),
    ),
    h.div.class("mt-auto").children(
      h.div.class("mt-1 flex items-center justify-between gap-2").children(
        h.div.class("min-w-0 space-y-1").children(
          creator !== null && !isSystemCreator(creator)
            ? h.div.class("flex items-center gap-1.5").children(
                h.div
                  .class(
                    "flex h-6 w-6 items-center justify-center overflow-hidden rounded-full",
                  )
                  .children(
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
                h.span.class("truncate text-xs text-zinc-400").children(name),
              )
            : null,
          totalExecutions > 0
            ? h.div
                .class("flex items-center gap-1 text-xs text-zinc-500")
                .children(
                  iconSvg(h, "PlayIcon", {
                    width: 15,
                    height: 15,
                    className: "w-4 text-zinc-500",
                  }),
                  h.span
                    .class("text-nowrap")
                    .children(formatRunCount(totalExecutions)),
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
                  .children("Create"),
              ),
          ),
      ),
    ),
  );
};

/** `YouMightAlsoLike`'s filter, same-category first, popularity-sorted, six. */
const pickRelated = (
  workflows: RelatedWorkflows,
  currentId: string,
  categories: readonly string[],
): RelatedWorkflows => {
  const visible = workflows.filter((workflow) => workflow.id !== currentId);
  const byPopularity = (a: RelatedWorkflow, b: RelatedWorkflow) =>
    (b.total_executions ?? 0) - (a.total_executions ?? 0);

  if (categories.length === 0) {
    return [...visible].sort(byPopularity).slice(0, 6);
  }

  const categorySet = new Set(categories);
  const sameCategory = visible.filter((workflow) =>
    (workflow.categories ?? []).some((category) => categorySet.has(category)),
  );
  const other = visible.filter(
    (workflow) =>
      !(workflow.categories ?? []).some((category) =>
        categorySet.has(category),
      ),
  );

  return [
    ...[...sameCategory].sort(byPopularity).slice(0, 6),
    ...[...other].sort(byPopularity),
  ].slice(0, 6);
};

const RelatedSection = (h: UseCaseDetailH, related: RelatedWorkflows) =>
  related.length === 0
    ? null
    : h.div
        .class("mx-auto max-w-5xl")
        .children(
          h.div.class("my-20 border border-t border-zinc-900"),
          h.div
            .class("mx-auto space-y-6")
            .children(
              h.h2
                .class(
                  "mx-auto text-center font-serif text-6xl font-normal text-foreground",
                )
                .children("You might also like"),
              h.div
                .class("grid grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-3")
                .children(related.map((workflow) => RelatedCard(h, workflow))),
            ),
        );

const PublishCta = (h: UseCaseDetailH, cta: UseCaseDetailProps["cta"]) =>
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
                .style(RAISED_STYLE)
                .class(CTA_BUTTON)
                .children(cta.linkLabel),
            ),
        ),
    );

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const UseCaseDetailPageDef = Html.component({
  name: "MarketingUseCaseDetailPage",
  props: UseCaseDetailProps,
  model: UseCaseDetailModel,
  message: UseCaseDetailMessage,
  queries: {
    related: {
      query: GetRelatedWorkflows,
      args: () => ({ limit: 50, offset: 0 }),
    },
  },
});

export const UseCaseDetailPageNoDeps = UseCaseDetailPageDef.make({
  init: () => ({ copied: false }),

  update: {
    PressedShare: ($) => $.run(CopyShareLink.make({ url: $.props.shareUrl })),
    CopiedShareLink: ($) => $.evolve({ copied: true }),
    ShareCopyFailed: ($) => $.model,
  },

  view: (h, model) => {
    const related = AsyncResult.matchWithError(h.queries.related, {
      onInitial: () => EMPTY_RELATED,
      onError: () => EMPTY_RELATED,
      onDefect: () => EMPTY_RELATED,
      onSuccess: ({ value }) =>
        pickRelated(value.workflows, h.props.slug, h.props.categories),
    });

    return h.div
      .class(
        "flex min-h-screen w-full justify-center overflow-y-auto pt-34 pb-20 relative z-[1]",
      )
      .children(
        h.div
          .class("mx-auto w-full max-w-7xl space-y-5 px-4 sm:px-6")
          .children(
            heroBreadcrumbs(h, h.props.breadcrumbs, "mb-3"),
            h.div
              .class("flex w-full items-start justify-between gap-2")
              .children(
                h.div
                  .class("flex-1 space-y-2")
                  .children(
                    h.div
                      .class("flex items-center gap-4")
                      .children(
                        heroIcon(
                          h,
                          h.props.icon ?? null,
                          h.props.iconColor ?? null,
                        ),
                        h.h1
                          .class("text-5xl font-normal text-foreground")
                          .children(h.props.title),
                      ),
                    h.props.description
                      ? h.p
                          .class(
                            "text-lg leading-relaxed text-zinc-500 max-w-5xl mt-6",
                          )
                          .children(h.props.description)
                      : null,
                  ),
                h.div
                  .class("flex items-center gap-3")
                  .children(ShareButton(h, model.copied), AddButton(h)),
              ),
            h.div
              .class("flex min-h-[40vh] flex-col gap-8")
              .children(
                h.div
                  .class("flex flex-wrap items-start gap-2")
                  .children(
                    h.props.creator ? CreatorCard(h, h.props.creator) : null,
                    h.props.tools.length > 0
                      ? ToolsCard(h, h.props.tools)
                      : null,
                    h.props.sourceIntegration
                      ? SourceIntegrationCard(h, h.props.sourceIntegration)
                      : null,
                    RunCountCard(h, h.props.runCount),
                    h.props.trigger ? TriggerCard(h, h.props.trigger) : null,
                  ),
                h.div
                  .class("grid gap-8 lg:grid-cols-3")
                  .children(
                    h.props.prompt
                      ? h.div
                          .class("lg:col-span-2")
                          .children(PromptCard(h, h.props.prompt))
                      : null,
                    h.props.steps.length > 0
                      ? StepsPanel(h, h.props.steps)
                      : null,
                  ),
              ),
            RelatedSection(h, related),
            PublishCta(h, h.props.cta),
          ),
      );
  },
});

export const UseCaseDetailPage = UseCaseDetailPageNoDeps.pipe(
  Component.provide([GetRelatedWorkflows.layer, CopyShareLink.layer]),
);

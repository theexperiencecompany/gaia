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
import { iconSvg, toolCategoryIcon } from "./WorkflowIcons";
import {
  WORKFLOW_ICON_BG_ALPHA,
  WORKFLOW_ICON_SLUGS,
} from "./workflowIconData.generated";
import {
  getNextRunDisplay,
  getTriggerDisplayInfo,
  titleCaseTriggerLabel,
} from "./workflowPresentation";

/**
 * A single workflow at rest, ported from the read-only surfaces of
 * apps/web/src/features/workflows/components/workflow-modal/:
 * WorkflowHeader.tsx (icon tile, title, description, status chip),
 * WorkflowTriggerSection.tsx ("When should this run?"),
 * WorkflowDescriptionField.tsx (Instructions), WorkflowStepsPanel.tsx and
 * WorkflowStepsPreviewCard.tsx (the steps card), plus the shared
 * WorkflowStep.tsx / TriggerDisplay markup.
 *
 * The React route (`app/[locale]/(main)/workflows/[id]/page.tsx`) is a
 * permanentRedirect to `/workflows?id=<id>`, which opens the edit modal, so
 * there is no page-level React DOM to diff against: the DOM below is the
 * modal's form column and steps panel, laid out as a page.
 *
 * Not ported, all React: the edit modal (the Edit action links to
 * `/workflows?id=<id>`, which opens it), run, delete, activation toggle,
 * step regeneration, the AI prompt generator and the missing-integrations
 * Connect banner (it needs the OAuth connect flow).
 */

export const WorkflowDetailStepSchema = Schema.Struct({
  id: Schema.optional(Schema.NullOr(Schema.String)),
  title: Schema.String,
  category: Schema.String,
  description: Schema.String,
});

export const WorkflowDetailTriggerSchema = Schema.Struct({
  type: Schema.String,
  trigger_name: Schema.optional(Schema.NullOr(Schema.String)),
  cron_expression: Schema.optional(Schema.NullOr(Schema.String)),
  next_run: Schema.optional(Schema.NullOr(Schema.String)),
});

export const WorkflowDetailCreatorSchema = Schema.Struct({
  id: Schema.optional(Schema.NullOr(Schema.String)),
  name: Schema.optional(Schema.NullOr(Schema.String)),
  avatar: Schema.optional(Schema.NullOr(Schema.String)),
});

export const WorkflowDetailSchema = Schema.Struct({
  id: Schema.String,
  title: Schema.String,
  description: Schema.String,
  prompt: Schema.optional(Schema.NullOr(Schema.String)),
  steps: Schema.Array(WorkflowDetailStepSchema),
  icon: Schema.optional(Schema.NullOr(Schema.String)),
  icon_color: Schema.optional(Schema.NullOr(Schema.String)),
  trigger_config: WorkflowDetailTriggerSchema,
  activated: Schema.Boolean,
  total_executions: Schema.optional(Schema.NullOr(Schema.Number)),
  is_system_workflow: Schema.optional(Schema.NullOr(Schema.Boolean)),
  is_public: Schema.optional(Schema.NullOr(Schema.Boolean)),
  missing_integrations: Schema.optional(
    Schema.NullOr(
      Schema.Array(Schema.Struct({ id: Schema.String, name: Schema.String })),
    ),
  ),
  creator: Schema.optional(Schema.NullOr(WorkflowDetailCreatorSchema)),
});

export type WorkflowDetail = typeof WorkflowDetailSchema.Type;

export type WorkflowDetailStep = typeof WorkflowDetailStepSchema.Type;

const WorkflowResponse = Schema.Struct({
  workflow: WorkflowDetailSchema,
  message: Schema.optional(Schema.String),
});

/** The workflow id is not this user's, or does not exist. */
export class WorkflowNotFound extends Schema.TaggedError<WorkflowNotFound>()(
  "WorkflowNotFound",
  { id: Schema.String },
) {}

/** GET /workflows/{id}; a 404 becomes WorkflowNotFound, not a raw ApiError. */
export class GetWorkflow extends Query.Service<GetWorkflow>()(
  "Workflows/GetWorkflow",
  {
    args: { id: Schema.String },
    success: WorkflowDetailSchema,
    error: Schema.Union([ApiError, WorkflowNotFound]),
    staleTime: "60 seconds",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return (args: {
        readonly id: string;
      }): Effect.Effect<WorkflowDetail, ApiError | WorkflowNotFound> =>
        api
          .request(
            `/workflows/${encodeURIComponent(args.id)}`,
            { method: "GET" },
            WorkflowResponse,
          )
          .pipe(
            Effect.map((response): WorkflowDetail => response.workflow),
            Effect.catchTag(
              "ApiError",
              (error): Effect.Effect<never, ApiError | WorkflowNotFound> =>
                error.status === 404
                  ? Effect.fail(new WorkflowNotFound({ id: args.id }))
                  : Effect.fail(error),
            ),
          );
    }),
  );
}

/** The error state's Try Again: refetch this workflow. */
export class RefreshWorkflow extends Command.Service<RefreshWorkflow>()(
  "Workflows/RefreshWorkflow",
  {
    invalidates: () => [GetWorkflow],
  },
) {
  static readonly layer = this.toLayer(Effect.succeed(() => Effect.void));
}

// HeroUI Button size="sm" variant="flat" computed from @heroui/theme.
const BUTTON_BASE =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 gap-2 [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none data-[hover=true]:opacity-hover";
const BUTTON_FLAT_SMALL = `${BUTTON_BASE} px-3 min-w-16 h-8 text-tiny rounded-small bg-default/40 text-default-700`;

// HeroUI Skeleton class strings computed from @heroui/theme.
const SKELETON_BASE =
  "group relative overflow-hidden bg-content3 dark:bg-content2 pointer-events-none before:opacity-100 before:absolute before:inset-0 before:-translate-x-full before:border-t before:border-content4/30 before:bg-gradient-to-r before:from-transparent before:via-content4 dark:before:via-default-700/10 before:to-transparent after:opacity-100 after:absolute after:inset-0 after:-z-10 after:bg-content3 dark:after:bg-content2 data-[loaded=true]:pointer-events-auto data-[loaded=true]:overflow-visible data-[loaded=true]:!bg-transparent data-[loaded=true]:before:opacity-0 data-[loaded=true]:before:-z-10 data-[loaded=true]:before:animate-none data-[loaded=true]:after:opacity-0 before:animate-shimmer transition-background !duration-300";
const SKELETON_CONTENT =
  "opacity-0 group-data-[loaded=true]:opacity-100 transition-opacity motion-reduce:transition-none !duration-300";

// HeroUI Chip class strings, after the tailwind-merge HeroUI applies to
// base + className.
// Chip size="sm" variant="flat" color="success" + base "bg-success/15".
const CHIP_ACTIVE =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-6 rounded-full text-success-700 dark:text-success bg-success/15";
// Same chip with color="default" + base "bg-zinc-800".
const CHIP_PAUSED =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-6 rounded-full text-default-700 bg-zinc-800";
// NeedsSetupChip: size="sm" variant="flat" color="warning" radius="sm".
const CHIP_NEEDS_SETUP =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-6 rounded-small bg-warning/20 text-warning-700 dark:text-warning cursor-default";
const CHIP_CONTENT = "flex-1 text-inherit px-1 text-xs font-medium";
// TriggerDisplay's manual chip: size="sm" variant="flat" radius="sm" className="text-xs".
const CHIP_MANUAL =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-6 rounded-small bg-default/40 text-default-700 text-xs";
const CHIP_DEFAULT_CONTENT = "flex-1 text-inherit font-normal px-1";
// WorkflowStep's category chip: radius="md" variant="flat" + the step's className.
const STEP_CHIP =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-7 rounded-medium bg-default/40 text-default-700 py-4! pl-2 space-x-1 truncate text-xs";
const STEP_CHIP_CONTENT = "flex-1 text-inherit font-normal px-2";
// WorkflowStepsPreviewCard's surface, shared by the read-only steps cards.
const STEPS_CARD_SURFACE =
  "flex min-h-0 w-full flex-col overflow-hidden rounded-2xl bg-zinc-800/50 p-4 lg:h-full";

/** WORKFLOW_ICON_COLORS[6] from the web icon catalog. */
const DEFAULT_WORKFLOW_ICON_COLOR = "#72a3fe";

/** getToolDisplayName from libs/shared/ts/src/icons/tool-icon-config.ts. */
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

const normalizeCategoryName = (name: string): string =>
  name
    .toLowerCase()
    .trim()
    .replace(/[\s-]+/g, "_")
    .replace(/_+/g, "_")
    .replace(/(?:^_|_$)/g, "");

const toolDisplayName = (category: string): string => {
  const known = TOOL_DISPLAY_NAMES[normalizeCategoryName(category)];
  if (known) return known;
  return category.replaceAll("_", " ").replace(/\b\w/g, (c) => c.toUpperCase());
};

const Skeleton = (h: WorkflowsH, className: string) =>
  h.div
    .class(`${SKELETON_BASE} ${className}`)
    .children(h.div.class(SKELETON_CONTENT));

const TryAgainButton = (h: WorkflowsH) =>
  h.button
    .attr("type", "button")
    .attr("tabindex", "0")
    .attr("data-react-aria-pressable", "true")
    .class(BUTTON_FLAT_SMALL)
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

const DetailFrame = (h: WorkflowsH, children: WorkflowsChild) =>
  h.div
    .class("@container space-y-8 overflow-y-auto p-4 sm:p-6 md:p-8")
    .attr("tabindex", "0")
    .attr("aria-label", "Workflow")
    .children(children);

const renderError = (h: WorkflowsH, message: string) =>
  DetailFrame(
    h,
    h.div
      .class("flex flex-col items-center justify-center space-y-4 py-1")
      .children(
        h.p.class("text-foreground-400").children(message),
        TryAgainButton(h),
      ),
  );

const renderNotFound = (h: WorkflowsH, id: string) =>
  DetailFrame(
    h,
    h.div
      .class("flex flex-col items-center justify-center space-y-4 py-1")
      .children(
        h.p.class("text-foreground-400").children("Workflow not found"),
        h.a
          .attr("role", "button")
          .attr("tabindex", "0")
          .attr("data-react-aria-pressable", "true")
          .attr("href", "/workflows")
          .attr("aria-label", `Back to workflows from ${id}`)
          .class(BUTTON_FLAT_SMALL)
          .children("Back to workflows"),
      ),
  );

const renderLoading = (h: WorkflowsH) =>
  DetailFrame(
    h,
    h.div
      .class("flex flex-col gap-6 lg:flex-row lg:gap-8")
      .children(
        h.div
          .class("min-w-0 flex-1 space-y-8")
          .children(
            h.div
              .class("space-y-1")
              .children(
                h.div
                  .class("flex items-start gap-3")
                  .children(
                    Skeleton(h, "size-10 shrink-0 rounded-lg"),
                    h.div
                      .class("min-w-0 flex-1 space-y-2")
                      .children(
                        Skeleton(h, "h-8 w-1/2 rounded-lg"),
                        Skeleton(h, "h-4 w-3/4 rounded-lg"),
                      ),
                  ),
              ),
            h.div
              .class("space-y-2")
              .children(
                Skeleton(h, "h-7 w-40 rounded-lg"),
                Skeleton(h, "h-4 w-2/3 rounded-lg"),
              ),
            h.div
              .class("space-y-2")
              .children(
                Skeleton(h, "h-7 w-24 rounded-lg"),
                Skeleton(h, "h-24 w-full rounded-medium"),
              ),
          ),
        h.div
          .class("flex min-h-0 shrink-0 flex-col lg:w-88 lg:pb-6")
          .children(
            h.div
              .class(STEPS_CARD_SURFACE)
              .children(
                h.div
                  .class("mb-1 flex items-center gap-2 px-2 pt-1")
                  .children(Skeleton(h, "h-4 w-16 rounded-lg")),
                h.div
                  .class("space-y-4 px-2 py-2")
                  .children(
                    Skeleton(h, "h-16 w-full rounded-lg"),
                    Skeleton(h, "h-16 w-full rounded-lg"),
                    Skeleton(h, "h-16 w-full rounded-lg"),
                  ),
              ),
          ),
      ),
  );

const WorkflowIconTile = (h: WorkflowsH, workflow: WorkflowDetail) => {
  if (!workflow.icon || !WORKFLOW_ICON_SLUGS.includes(workflow.icon))
    return null;
  const color = workflow.icon_color ?? DEFAULT_WORKFLOW_ICON_COLOR;

  return h.div
    .class(
      "-mt-0.5 flex size-10 shrink-0 items-center justify-center rounded-lg",
    )
    .style({ backgroundColor: `${color}${WORKFLOW_ICON_BG_ALPHA}` })
    .children(iconSvg(h, workflow.icon, { width: 20, height: 20, color }));
};

/** WorkflowHeader's status chip; Needs setup wins over Active/Paused. */
const StatusChip = (h: WorkflowsH, workflow: WorkflowDetail) => {
  if ((workflow.missing_integrations?.length ?? 0) > 0) {
    return h.div
      .class(CHIP_NEEDS_SETUP)
      .children(
        iconSvg(h, "Alert01Icon", { width: 13, height: 13 }),
        h.span.class(CHIP_DEFAULT_CONTENT).children("Needs setup"),
      );
  }

  return h.div
    .class(workflow.activated ? CHIP_ACTIVE : CHIP_PAUSED)
    .children(
      h.span
        .class(CHIP_CONTENT)
        .children(workflow.activated ? "Active" : "Paused"),
    );
};

const EditLink = (h: WorkflowsH, workflow: WorkflowDetail) =>
  h.a
    .attr("role", "button")
    .attr("tabindex", "0")
    .attr("data-react-aria-pressable", "true")
    .attr("href", `/workflows?id=${encodeURIComponent(workflow.id)}`)
    .attr("aria-label", "Edit workflow")
    .class(BUTTON_FLAT_SMALL)
    .children(
      iconSvg(h, "PencilEdit01Icon", {
        width: 24,
        height: 24,
        className: "h-4 w-4",
        decorative: true,
      }),
      "Edit",
    );

const TriggerIcon = (
  h: WorkflowsH,
  triggerType: string,
  integrationId: string | null,
) => {
  if (integrationId) {
    const integrationIcon = toolCategoryIcon(h, integrationId, {
      size: 16,
      showBackground: false,
    });
    if (integrationIcon) {
      return h.div.class("flex items-center").children(integrationIcon);
    }
  }

  const categoryIcon = toolCategoryIcon(h, triggerType, {
    size: 16,
    showBackground: false,
  });
  if (categoryIcon) {
    return h.div.class("flex items-center").children(categoryIcon);
  }

  if (triggerType === "schedule") {
    return iconSvg(h, "DateTimeIcon", { width: 16, height: 16 });
  }

  return iconSvg(h, "Mail01Icon", { width: 16, height: 16 });
};

/** TriggerDisplay from WorkflowCardComponents.tsx. */
const TriggerRow = (h: WorkflowsH, workflow: WorkflowDetail) => {
  const trigger = workflow.trigger_config;
  const display = getTriggerDisplayInfo(trigger);
  const label = titleCaseTriggerLabel(display.label);
  const nextRun = getNextRunDisplay(trigger);

  if (label === "Manual Trigger" || !label) {
    return h.div
      .class(CHIP_MANUAL)
      .children(h.span.class(CHIP_DEFAULT_CONTENT).children("Manual"));
  }

  return h.div
    .class("flex items-center gap-1 text-xs text-zinc-500")
    .children(
      h.div
        .class("w-4")
        .children(TriggerIcon(h, trigger.type, display.integrationId)),
      h.span.children(`${label}${nextRun ? ` (${nextRun})` : ""}`),
    );
};

/** WorkflowSection from workflow-modal/WorkflowSection.tsx. */
const Section = (h: WorkflowsH, label: string, children: WorkflowsChild) =>
  h.section
    .class("space-y-2")
    .children(
      h.div
        .class("flex min-h-7 items-center justify-between gap-2")
        .children(
          h.h3.class("text-sm font-medium text-zinc-200").children(label),
        ),
      children,
    );

const INSTRUCTIONS_PLACEHOLDER =
  "E.g.: Every morning, check my unread emails for action items, review my calendar, then send me a 3-bullet briefing via Slack";

const Instructions = (h: WorkflowsH, workflow: WorkflowDetail) => {
  // workflowToFormData falls back prompt -> description -> title.
  const text =
    workflow.prompt?.trim() ||
    workflow.description?.trim() ||
    workflow.title.trim();

  return Section(
    h,
    "Instructions",
    text.length > 0
      ? h.div
          .class(
            "min-h-24 max-h-72 overflow-y-auto rounded-medium bg-default-100 px-3 py-2 text-sm leading-relaxed",
          )
          .children(text)
      : h.div
          .class(
            "min-h-24 whitespace-pre-wrap rounded-medium bg-default-100 px-3 py-2 text-sm leading-relaxed text-default-500",
          )
          .children(INSTRUCTIONS_PLACEHOLDER),
  );
};

/** WorkflowStep.tsx (size="small"), including its category chip. */
const Step = (h: WorkflowsH, step: WorkflowDetailStep, index: number) =>
  h.div
    .key(step.id ?? String(index))
    .class("relative flex items-start gap-5")
    .children(
      h.div
        .class(
          "relative z-10 mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-primary",
        )
        .children(
          h.span
            .class("text-xs font-semibold text-black")
            .children(String(index + 1)),
        ),
      h.div.class("flex-1 space-y-2").children(
        h.div.class("flex items-center gap-2").children(
          h.div
            .class(STEP_CHIP)
            .attr("title", toolDisplayName(step.category))
            .attr("aria-label", toolDisplayName(step.category))
            .children(
              h.div.class("min-w-fit").children(
                toolCategoryIcon(h, step.category, {
                  size: 17,
                  showBackground: false,
                }),
              ),
              h.span
                .class(STEP_CHIP_CONTENT)
                .children(toolDisplayName(step.category)),
            ),
        ),
        h.div
          .class("flex flex-col items-start")
          .children(
            h.h3
              .class("text-sm leading-relaxed font-medium text-zinc-100")
              .children(step.title),
            h.p
              .class("text-xs leading-relaxed text-zinc-400")
              .children(step.description),
          ),
      ),
    );

/** WorkflowSteps.tsx: the gradient timeline and the numbered steps. */
const Steps = (h: WorkflowsH, steps: readonly WorkflowDetailStep[]) =>
  h.div
    .class("relative pb-5")
    .children(
      h.div.class(
        "absolute top-4 bottom-8 left-[13px] w-px bg-linear-to-b from-primary via-primary/80 to-transparent",
      ),
      h.div
        .class("space-y-6")
        .children(steps.map((step, index) => Step(h, step, index))),
    );

/** The empty branch of WorkflowStepsPanel, without its Generate button. */
const EmptySteps = (h: WorkflowsH) =>
  h.div
    .class("flex flex-col items-center justify-center gap-3 py-10 text-center")
    .children(
      h.div.class("rounded-full bg-zinc-800/60 p-3").children(
        iconSvg(h, "RedoIcon", {
          width: 20,
          height: 20,
          className: "h-5 w-5 text-zinc-500",
        }),
      ),
      h.div.children(
        h.p.class("text-sm font-medium text-zinc-300").children("No steps yet"),
        h.p
          .class("mt-0.5 text-xs text-zinc-500")
          .children("Generate a plan for this workflow"),
      ),
    );

/** WorkflowStepsPreviewCard.tsx with its STEPS_CARD_SURFACE. */
const StepsCard = (h: WorkflowsH, workflow: WorkflowDetail) =>
  h.div
    .class("flex min-h-0 shrink-0 flex-col lg:w-88 lg:pb-6")
    .children(
      h.div
        .class(STEPS_CARD_SURFACE)
        .children(
          h.div
            .class("mb-1 flex items-center gap-2 px-2 pt-1")
            .children(
              h.span
                .class("text-sm font-medium text-zinc-200")
                .children("Steps"),
            ),
          h.div
            .class("scrollbar-hover min-h-0 flex-1 overflow-y-auto px-2 py-2")
            .children(
              workflow.steps.length > 0
                ? Steps(h, workflow.steps)
                : EmptySteps(h),
            ),
        ),
    );

const WorkflowDetailPageDef = Html.component({
  name: "WorkflowDetailPage",
  props: Schema.Struct({ id: Schema.String }),
  model: Schema.Struct({}),
  message: WorkflowsMessage,
  queries: {
    workflow: { query: GetWorkflow, args: ($) => ({ id: $.props.id }) },
  },
});

export const WorkflowDetailPageNoDeps = WorkflowDetailPageDef.make({
  init: () => ({}),

  update: {
    PressedTryAgain: ($) => $.run(RefreshWorkflow.make()),
    SelectedCategory: ($) => $.model,
  },

  view: (h) =>
    AsyncResult.matchWithError(h.queries.workflow, {
      onInitial: () => renderLoading(h),
      onError: (error) =>
        error._tag === "WorkflowNotFound"
          ? renderNotFound(h, error.id)
          : renderError(h, "Failed to load workflow"),
      onDefect: () => renderError(h, "Failed to load workflow"),
      onSuccess: ({ value }) =>
        DetailFrame(
          h,
          h.div
            .class("flex flex-col gap-6 lg:flex-row lg:gap-8")
            .children(
              h.div
                .class("min-w-0 flex-1 space-y-8")
                .children(
                  h.div
                    .class("space-y-1")
                    .children(
                      h.div
                        .class("flex items-start gap-3")
                        .children(
                          WorkflowIconTile(h, value),
                          h.h1
                            .class(
                              "min-w-0 flex-1 text-2xl font-semibold text-white",
                            )
                            .children(value.title),
                          h.div
                            .class("flex shrink-0 items-center gap-2 pt-1.5")
                            .children(StatusChip(h, value), EditLink(h, value)),
                        ),
                      value.description.length > 0
                        ? h.p
                            .class("text-sm text-zinc-300")
                            .children(value.description)
                        : h.p
                            .class("text-sm text-foreground-500")
                            .children("Add a short description..."),
                    ),
                  Section(h, "When should this run?", TriggerRow(h, value)),
                  Instructions(h, value),
                ),
              StepsCard(h, value),
            ),
        ),
    }),
});

export const WorkflowDetailPage = WorkflowDetailPageNoDeps.pipe(
  Component.provide([GetWorkflow.layer, RefreshWorkflow.layer]),
);

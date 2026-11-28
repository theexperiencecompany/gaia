import type { WorkflowsChild, WorkflowsH } from "./messages";
import { iconSvg, toolCategoryIcon, WorkflowIcons } from "./WorkflowIcons";
import {
  formatRunCount,
  getNextRunDisplay,
  getTriggerDisplayInfo,
  isSystemCreator,
  resolveCreatorAvatar,
  resolveCreatorName,
  type TriggerConfigLike,
  titleCaseTriggerLabel,
} from "./workflowPresentation";

/**
 * The workflow card, ported 1:1 from
 * apps/web/src/features/workflows/components/shared/UnifiedWorkflowCard.tsx
 * and WorkflowCardComponents.tsx.
 *
 * The card is a link here (the same absolute-overlay anchor the React card uses
 * when it is given `href`): a user card goes back to the React page's `?id=`
 * deep link, which opens the React edit modal, and a public card goes to its
 * use-case page. The Create button on public cards is that same navigation; the
 * in-place copy/prompt action stays React.
 */

export interface WorkflowCreatorView {
  readonly id?: string | null | undefined;
  readonly name?: string | null | undefined;
  readonly avatar?: string | null | undefined;
}

export interface IntegrationRefView {
  readonly id: string;
  readonly name: string;
}

export interface WorkflowCardData {
  readonly id: string;
  readonly title: string;
  readonly description: string;
  readonly steps: readonly { readonly category: string }[];
  readonly icon?: string | null | undefined;
  readonly iconColor?: string | null | undefined;
  readonly totalExecutions: number;
  readonly creator?: WorkflowCreatorView | null | undefined;
  readonly trigger?: TriggerConfigLike | null | undefined;
  readonly activated: boolean;
  readonly missingIntegrations?:
    | readonly IntegrationRefView[]
    | null
    | undefined;
  readonly isSystemWorkflow?: boolean | null | undefined;
}

export type WorkflowCardVariant = "user" | "community" | "explore";

// HeroUI Chip class strings computed from @heroui/theme (flat, sm).
const CHIP_CONTENT = "flex-1 text-inherit font-normal px-1";
const CHIP_BASE =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-6";
const CHIP_MANUAL = `${CHIP_BASE} rounded-small bg-default/40 text-default-700 text-xs`;
const CHIP_ACTIVATED = `${CHIP_BASE} text-tiny rounded-small bg-success/20 text-success-700 dark:text-success`;
const CHIP_DEACTIVATED = `${CHIP_BASE} text-tiny rounded-small bg-danger/20 text-danger-600 dark:text-danger-500`;
const CHIP_NEEDS_SETUP = `${CHIP_BASE} text-tiny rounded-small bg-warning/20 text-warning-700 dark:text-warning cursor-default`;
const CHIP_SYSTEM = `${CHIP_BASE} text-tiny rounded-full bg-primary/20 text-primary`;

// HeroUI Button color="primary" size="sm" variant="solid" + className
// "font-medium rounded-xl", computed from @heroui/theme.
const CARD_ACTION =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 px-3 min-w-16 h-8 text-tiny gap-2 [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none bg-primary text-primary-foreground data-[hover=true]:opacity-hover font-medium rounded-xl";

const Chip = (
  h: WorkflowsH,
  className: string,
  children: WorkflowsChild,
  start?: WorkflowsChild,
) =>
  h.div
    .class(className)
    .children(start ?? null, h.span.class(CHIP_CONTENT).children(children));

const TriggerIcon = (
  h: WorkflowsH,
  triggerType: string,
  integrationId: string | null,
) => {
  // The React card passes the connected integration's id first, then falls back
  // to the trigger type. The integrations catalogue is not ported, so only
  // registry ids that are also tool categories resolve here.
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

const TriggerDisplay = (h: WorkflowsH, trigger: TriggerConfigLike) => {
  const display = getTriggerDisplayInfo(trigger);
  const label = titleCaseTriggerLabel(display.label);
  const nextRun = getNextRunDisplay(trigger);

  if (label === "Manual Trigger" || !label) {
    return Chip(h, CHIP_MANUAL, "Manual");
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

const CreatorAvatar = (h: WorkflowsH, creator: WorkflowCreatorView) => {
  const avatarSrc = resolveCreatorAvatar(creator);
  const displayName = resolveCreatorName(creator);

  return h.div.class("flex items-center gap-1.5").children(
    h.div
      .class(
        "flex h-6 w-6 items-center justify-center overflow-hidden rounded-full",
      )
      .children(
        avatarSrc
          ? h.img
              .attr("src", avatarSrc)
              .attr("alt", displayName)
              .attr("width", "100")
              .attr("height", "100")
              .class("object-contain")
          : iconSvg(h, "UserCircle02Icon", {
              width: 24,
              height: 24,
              className: "h-4 w-4 text-zinc-400",
            }),
      ),
    h.span.class("truncate text-xs text-zinc-400").children(displayName),
  );
};

export const WorkflowCard = (
  h: WorkflowsH,
  workflow: WorkflowCardData,
  variant: WorkflowCardVariant,
  href: string,
) => {
  const showTrigger = variant === "user";
  const showActivation = variant === "user";
  const showCreator =
    variant === "community" &&
    !!workflow.creator &&
    !isSystemCreator(workflow.creator);
  const missingIntegrations = workflow.missingIntegrations ?? [];

  return h.div
    .key(workflow.id)
    .class(
      "group relative z-1 flex h-full min-h-fit w-full flex-col gap-2 rounded-3xl outline-1 bg-zinc-800 outline-zinc-800/70 p-4 transition-all select-none cursor-pointer hover:bg-zinc-700/50",
    )
    .children(
      h.a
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
                workflow.iconColor,
              ),
            ),
          h.div
            .class("flex items-center gap-2")
            .children(
              missingIntegrations.length > 0
                ? Chip(
                    h,
                    CHIP_NEEDS_SETUP,
                    "Needs setup",
                    iconSvg(h, "Alert01Icon", { width: 13, height: 13 }),
                  )
                : showActivation
                  ? Chip(
                      h,
                      workflow.activated ? CHIP_ACTIVATED : CHIP_DEACTIVATED,
                      workflow.activated ? "Activated" : "Deactivated",
                    )
                  : null,
            ),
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
            showCreator && workflow.creator
              ? CreatorAvatar(h, workflow.creator)
              : null,
            showTrigger && workflow.trigger
              ? TriggerDisplay(h, workflow.trigger)
              : null,
            workflow.totalExecutions > 0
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
                      .children(formatRunCount(workflow.totalExecutions)),
                  )
              : null,
          ),
          h.div.class("flex items-center gap-3").children(
            workflow.isSystemWorkflow
              ? Chip(
                  h,
                  CHIP_SYSTEM,
                  h.span.class("pl-0.5").children("System"),
                  h.img
                    .attr("src", "/brand/gaia_logo.svg")
                    .attr("alt", "GAIA")
                    .attr("width", "14")
                    .attr("height", "14"),
                )
              : null,
            // The React card's primary action copies the template into the
            // user's workflows. That action stays React; here the same button
            // navigates to the template's use-case page, where Create lives.
            variant === "user"
              ? null
              : h.span
                  .class("relative z-[2]")
                  .children(
                    h.a
                      .attr("role", "button")
                      .attr("tabindex", "0")
                      .attr("data-react-aria-pressable", "true")
                      .attr("href", href)
                      .class(CARD_ACTION)
                      .children("Create"),
                  ),
          ),
        ),
      ),
    );
};

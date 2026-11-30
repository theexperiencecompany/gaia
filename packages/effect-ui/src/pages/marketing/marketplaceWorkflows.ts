import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import {
  WORKFLOW_ICON_ALIASES,
  WORKFLOW_ICON_SHAPES,
  WORKFLOW_TOOL_ICONS,
} from "../workflows/workflowIconData.generated";
import type {
  MarketplaceDetailH,
  MarketplaceDetailMessage,
  MarketplaceDetailMessageType,
  RelatedWorkflow,
} from "./marketplaceDetail.types";
import {
  SECTION_COPY,
  SECTION_TITLE,
  VIEW_MORE_CARD,
  VIEW_MORE_ICON,
  VIEW_MORE_LABEL,
  WORKFLOW_ACTIONS,
  WORKFLOW_BUTTON,
  WORKFLOW_BYLINE,
  WORKFLOW_CARD,
  WORKFLOW_CREATOR,
  WORKFLOW_CREATOR_AVATAR,
  WORKFLOW_CREATOR_NAME,
  WORKFLOW_DESCRIPTION,
  WORKFLOW_EXECUTIONS,
  WORKFLOW_FOOTER,
  WORKFLOW_FOOTER_ROW,
  WORKFLOW_GRID,
  WORKFLOW_ICONS_ROW,
  WORKFLOW_LINK,
  WORKFLOW_RIGHT,
  WORKFLOW_SECTION,
  WORKFLOW_TITLE,
  WORKFLOW_TOP,
} from "./marketplaceDetailClasses";
import { glyph, imageIcon } from "./marketplaceUi";

/**
 * `WorkflowIcons`: a custom icon when the workflow has one, else its step
 * categories' icons, rotated and overlapped.
 */
const workflowIcons = (
  h: MarketplaceDetailH,
  workflow: RelatedWorkflow,
  iconSize = 25,
  maxIcons = 3,
): View.Content<MarketplaceDetailMessageType, never> => {
  const categories = [...new Set(workflow.steps.map((step) => step.category))];
  const display = categories.slice(0, maxIcons);
  const custom =
    workflow.icon === undefined || workflow.icon === null
      ? null
      : workflowCustomIcon(
          h,
          workflow.icon,
          workflow.icon_color ?? null,
          iconSize,
        );

  if (custom !== null) {
    return h.div
      .class("flex min-h-8 items-center ")
      .children(
        h.div
          .class("relative flex min-w-8 items-center justify-center")
          .children(
            h.div
              .class("relative rounded-lg p-1")
              .children(
                h.div
                  .class("absolute inset-0 rounded-lg bg-zinc-700/60")
                  .style(
                    workflow.icon_color === undefined ||
                      workflow.icon_color === null
                      ? {}
                      : { backgroundColor: `${workflow.icon_color}26` },
                  ),
                h.div.class("relative").children(custom),
              ),
          ),
      );
  }

  return h.div.class("flex min-h-8 items-center -space-x-1.5 ").children(
    display.map((category, index) =>
      h.div
        .key(category)
        .class("relative flex min-w-8 items-center justify-center")
        .style({
          rotate:
            display.length > 1 ? (index % 2 === 0 ? "8deg" : "-8deg") : "0deg",
          zIndex: String(index),
        })
        .children(workflowStepIcon(h, category, iconSize)),
    ),
    categories.length > maxIcons
      ? h.div
          .class(
            "z-0 flex items-center justify-center rounded-lg bg-zinc-700/60 text-foreground-500",
          )
          .style({
            width: `${iconSize + 7}px`,
            height: `${iconSize + 7}px`,
            minWidth: `${iconSize + 7}px`,
            minHeight: `${iconSize + 7}px`,
            fontSize: `${Math.max(10, iconSize * 0.5)}px`,
          })
          .children(`+${categories.length - maxIcons}`)
      : null,
  );
};

/** The generated icon shapes are `path`/`circle`/`rect`/... elements. */
const shapeElement = <M>(h: H<M>, tag: string) => {
  switch (tag) {
    case "path":
      return h.path;
    case "circle":
      return h.circle;
    case "rect":
      return h.rect;
    case "ellipse":
      return h.ellipse;
    case "line":
      return h.line;
    case "polyline":
      return h.polyline;
    case "polygon":
      return h.polygon;
    default:
      return null;
  }
};

/** One vendored gaia-icons shape, its attributes as the component spreads them. */
const workflowIconShape = <M>(
  h: H<M>,
  slug: string,
  size: number,
  className?: string,
  color?: string | null,
): View.Content<M, never> | null => {
  const shape = WORKFLOW_ICON_SHAPES[slug];
  if (shape === undefined) return null;

  const base = h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", String(size))
    .attr("height", String(size))
    .attr("viewBox", shape.viewBox)
    .attr("fill", "currentColor")
    .attr("stroke", "none")
    .attr("stroke-width", "0")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round");
  const styled =
    color === undefined || color === null ? base : base.style({ color });
  const svg = className === undefined ? styled : styled.class(className);

  return svg.children(
    shape.elements.map((element, index) => {
      const builder = shapeElement(h, element.tag);
      return builder === null
        ? null
        : builder
            .key(String(index))
            .attrs(element.attrs as Record<string, string>);
    }),
  ) as View.Content<M, never>;
};

/** `WorkflowIcons`' explicit icon branch: the user-chosen icon in its tile. */
const workflowCustomIcon = (
  h: MarketplaceDetailH,
  slug: string,
  color: string | null,
  size: number,
): View.Content<typeof MarketplaceDetailMessage.Type, never> | null =>
  workflowIconShape(h, slug, size, undefined, color);

/**
 * `WorkflowIcons`' step-category branch: `getToolCategoryIcon` with its
 * background tile, the logo for image tools and the vendored shape otherwise.
 */
const workflowStepIcon = (
  h: MarketplaceDetailH,
  category: string,
  size: number,
): View.Content<typeof MarketplaceDetailMessage.Type, never> | null => {
  const normalized = category.toLowerCase().replace(/\s+/g, "_");
  const key =
    WORKFLOW_ICON_ALIASES[normalized] ??
    WORKFLOW_ICON_ALIASES[category] ??
    normalized;
  const entry = WORKFLOW_TOOL_ICONS[key];
  if (entry === undefined) return null;

  const icon =
    entry.isImage && entry.logoPath !== null
      ? imageIcon(h, entry.logoPath, `${category} Icon`, size)
      : entry.isImage
        ? null
        : workflowIconShape(h, entry.icon, size, entry.iconColor);

  if (icon === null) return null;

  return h.div
    .class("relative rounded-lg p-1")
    .children(
      h.div.class(`absolute inset-0 rounded-lg ${entry.bgColor} `),
      h.div.class("relative").children(icon),
    );
};

const workflowCard = (
  h: MarketplaceDetailH,
  workflow: RelatedWorkflow,
): View.Content<MarketplaceDetailMessageType, never> => {
  const creator = workflow.creator ?? null;
  const executions = workflow.total_executions ?? 0;
  const avatar = creator?.avatar ?? null;
  const creatorName = creator?.name?.trim() || "Unknown";
  // `isSystemCreator`: a workflow the product provisioned carries no byline.
  const showsByline = creator !== null && creator.id !== "system";

  const byline = showsByline
    ? h.div
        .class(WORKFLOW_CREATOR)
        .children(
          h.div
            .class(WORKFLOW_CREATOR_AVATAR)
            .children(
              avatar === null
                ? glyph(h, "UserCircle02Icon", 16, "h-4 w-4 text-zinc-400")
                : h.img
                    .attr("src", avatar)
                    .attr("alt", creatorName)
                    .attr("width", "100")
                    .attr("height", "100")
                    .class("object-contain"),
            ),
          h.span.class(WORKFLOW_CREATOR_NAME).children(creatorName),
        )
    : null;

  const runs =
    executions > 0
      ? h.div
          .class(WORKFLOW_EXECUTIONS)
          .children(
            glyph(h, "PlayIcon", 15, "w-4 text-zinc-500"),
            h.span.class("text-nowrap").children(formatRunCount(executions)),
          )
      : null;

  return h.div
    .key(workflow.id)
    .class(WORKFLOW_CARD)
    .children(
      h.a
        .attr("href", `/use-cases/${workflow.slug}`)
        .attr("aria-label", workflow.title)
        .class(WORKFLOW_LINK),
      h.div
        .class(WORKFLOW_TOP)
        .children(
          h.div.class(WORKFLOW_ICONS_ROW).children(workflowIcons(h, workflow)),
          h.div.class(WORKFLOW_RIGHT),
        ),
      h.div.children(
        h.div
          .class("flex items-center gap-2")
          .children(h.h3.class(WORKFLOW_TITLE).children(workflow.title)),
        h.div.class(WORKFLOW_DESCRIPTION).children(workflow.description),
      ),
      h.div
        .class(WORKFLOW_FOOTER)
        .children(
          h.div
            .class(WORKFLOW_FOOTER_ROW)
            .children(
              h.div.class(WORKFLOW_BYLINE).children(byline, runs),
              h.div
                .class(WORKFLOW_ACTIONS)
                .children(
                  h.span
                    .class("relative z-[2]")
                    .children(
                      h.button
                        .attr("type", "button")
                        .attr("tabindex", "0")
                        .attr("data-react-aria-pressable", "true")
                        .class(WORKFLOW_BUTTON)
                        .children("Create"),
                    ),
                ),
            ),
        ),
    );
};

/** `formatRunCount` from libs/shared/ts/src/utils/formatters.ts. */
const formatRunCount = (count: number): string => {
  if (count === 0) return "Never run";
  if (count === 1) return "Ran once";
  return `${formatCompactNumber(count)} runs`;
};

const formatCompactNumber = (count: number): string => {
  if (count < 1000) return String(count);
  if (count < 1_000_000) {
    const thousands = count / 1000;
    return `${thousands >= 100 ? Math.round(thousands) : Number(thousands.toFixed(1))}k`;
  }
  const millions = count / 1_000_000;
  return `${millions >= 100 ? Math.round(millions) : Number(millions.toFixed(1))}M`;
};

const viewMoreCard = (
  h: MarketplaceDetailH,
): View.Content<MarketplaceDetailMessageType, never> =>
  h.a
    .attr("href", "/use-cases")
    .attr("aria-label", "View more workflows")
    .class(VIEW_MORE_CARD)
    .children(
      glyph(h, "CircleArrowUpRightIcon", 28, VIEW_MORE_ICON),
      h.span.class(VIEW_MORE_LABEL).children("View more"),
    );

export const relatedWorkflows = (
  h: MarketplaceDetailH,
  workflows: readonly RelatedWorkflow[],
): View.Content<MarketplaceDetailMessageType, never> | null => {
  if (workflows.length === 0) return null;

  return h.section.class(WORKFLOW_SECTION).children(
    h.div.children(
      h.h2.class(SECTION_TITLE).children("Workflows that use this integration"),
      h.p
        .class(SECTION_COPY)
        .children(
          "Featured and community workflows that automate this integration with GAIA. Clone any of them in one click.",
        ),
    ),
    h.div.class(WORKFLOW_GRID).children(
      workflows.map((workflow) => workflowCard(h, workflow)),
      viewMoreCard(h),
    ),
  );
};

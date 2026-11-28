import type { WorkflowsH } from "./messages";
import {
  WORKFLOW_ICON_BG_ALPHA,
  WORKFLOW_ICON_SHAPES,
  WORKFLOW_ICON_SLUGS,
} from "./workflowIconData.generated";
import { resolveToolIcon } from "./workflowPresentation";

/**
 * The card's icon cluster, ported from
 * apps/web/src/features/workflows/components/shared/WorkflowIcons.tsx and
 * apps/web/src/features/chat/utils/toolIcons.tsx.
 *
 * The React version renders gaia-icons components. Every glyph the workflow
 * icon catalog and the tool icon config reference is inlined from
 * workflowIconData.generated.ts, so the tiles match; a slug outside the catalog
 * falls back to the step icons exactly as the React version does, and a catalog
 * slug with no shape (none today) falls back to the generic tools glyph.
 */

interface IconSize {
  readonly width: number;
  readonly height: number;
  readonly className?: string | undefined;
  readonly color?: string | undefined;
  /** Sets aria-hidden/focusable the way HeroUI's Button clones its icons. */
  readonly decorative?: boolean | undefined;
}

export const iconSvg = (h: WorkflowsH, name: string, size: IconSize) => {
  const shape = WORKFLOW_ICON_SHAPES[name];
  if (!shape) return null;

  const svg = h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", String(size.width))
    .attr("height", String(size.height))
    .attr("viewBox", shape.viewBox)
    .attr("fill", "currentColor")
    .attr("stroke", "none")
    .attr("stroke-width", "0")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .class(size.className ?? "");

  const accessible = size.decorative
    ? svg
        .attr("aria-hidden", "true")
        .attrs({ focusable: "false" } as Record<string, string>)
    : svg;

  const withColor = size.color
    ? accessible.style({ color: size.color })
    : accessible;

  return withColor.children(
    shape.elements.map((element, index) => {
      const path = h.path
        .key(String(index))
        .attr("d", element.attrs.d ?? "")
        .attr("fill", element.attrs.fill ?? "currentColor");
      const fillRule = element.attrs["fill-rule"];
      return fillRule ? path.attr("fill-rule", fillRule) : path;
    }),
  );
};

/** The AutoInvertIcon markup toolIcons.tsx puts inside an image icon. */
const autoInvertIcon = (
  h: WorkflowsH,
  src: string,
  alt: string,
  size: number,
) => {
  const isSvg = src.toLowerCase().endsWith(".svg");
  const classes = "aspect-square rounded-[18%] object-contain";

  if (isSvg) {
    return h.img
      .attr("alt", alt)
      .attr("width", String(size))
      .attr("height", String(size))
      .class(classes)
      .attr("src", src);
  }

  return h.img
    .attr("alt", alt)
    .attr("width", String(size * 3))
    .attr("height", String(size * 3))
    .class(classes)
    .style({ width: `${size}px`, height: `${size}px` })
    .attr("src", src);
};

/**
 * `getToolCategoryIcon`: resolves the category to an image logo or an inline
 * glyph, wrapped in the same rounded background tile when asked.
 */
export const toolCategoryIcon = (
  h: WorkflowsH,
  category: string,
  options: { readonly size: number; readonly showBackground: boolean },
) => {
  const config = resolveToolIcon(category);
  if (!config) return null;

  const icon =
    config.isImage && config.logoPath
      ? autoInvertIcon(h, config.logoPath, `${category} Icon`, options.size)
      : iconSvg(h, config.icon, {
          width: options.size,
          height: options.size,
          className: config.iconColor,
        });

  if (!icon) return null;
  if (!options.showBackground) return icon;

  return h.div
    .class("relative rounded-lg p-1")
    .children(
      h.div.class(`absolute inset-0 rounded-lg ${config.bgColor}`),
      h.div.class("relative").children(icon),
    );
};

const CUSTOM_ICON_SIZE = 25;
const MAX_ICONS = 3;

/** The user-chosen icon tile, with the generic tools glyph as its fallback. */
export const customWorkflowIcon = (
  h: WorkflowsH,
  slug: string,
  iconColor: string | null | undefined,
) => {
  const glyph =
    iconSvg(h, slug, {
      width: CUSTOM_ICON_SIZE,
      height: CUSTOM_ICON_SIZE,
      color: iconColor ?? undefined,
    }) ??
    iconSvg(h, "ToolsIcon", {
      width: CUSTOM_ICON_SIZE,
      height: CUSTOM_ICON_SIZE,
      color: iconColor ?? undefined,
    });

  if (!glyph) return null;

  const background = h.div.class("absolute inset-0 rounded-lg bg-zinc-700/60");
  const tinted = iconColor
    ? background.style({
        backgroundColor: `${iconColor}${WORKFLOW_ICON_BG_ALPHA}`,
      })
    : background;

  return h.div
    .class("flex min-h-8 items-center ")
    .children(
      h.div
        .class("relative flex min-w-8 items-center justify-center")
        .children(
          h.div
            .class("relative rounded-lg p-1")
            .children(tinted, h.div.class("relative").children(glyph)),
        ),
    );
};

/** WorkflowIcons, with the same rotation, overlap and +N badge. */
export const WorkflowIcons = (
  h: WorkflowsH,
  steps: readonly { readonly category: string }[],
  icon: string | null | undefined,
  iconColor: string | null | undefined,
) => {
  const categories = [...new Set(steps.map((step) => step.category))];
  const displayIcons = categories.slice(0, MAX_ICONS);

  if (icon && WORKFLOW_ICON_SLUGS.includes(icon)) {
    const custom = customWorkflowIcon(h, icon, iconColor);
    if (custom) return custom;
  }

  return h.div.class("flex min-h-8 items-center -space-x-1.5 ").children(
    displayIcons.map((category, index) => {
      const glyph = toolCategoryIcon(h, category, {
        size: CUSTOM_ICON_SIZE,
        showBackground: true,
      });
      if (!glyph) return null;

      return h.div
        .key(category)
        .class("relative flex min-w-8 items-center justify-center")
        .style({
          rotate:
            displayIcons.length > 1
              ? index % 2 === 0
                ? "8deg"
                : "-8deg"
              : "0deg",
          zIndex: String(index),
        })
        .children(glyph);
    }),
    categories.length > MAX_ICONS
      ? h.div
          .class(
            "z-0 flex items-center justify-center rounded-lg bg-zinc-700/60 text-foreground-500",
          )
          .style({
            width: "32px",
            height: "32px",
            minWidth: "32px",
            minHeight: "32px",
            fontSize: "12.5px",
          })
          .children(`+${categories.length - MAX_ICONS}`)
      : null,
  );
};

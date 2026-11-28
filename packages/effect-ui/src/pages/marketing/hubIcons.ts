import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import {
  WORKFLOW_ICON_BG_ALPHA,
  WORKFLOW_ICON_SHAPES,
  WORKFLOW_ICON_SLUGS,
  type WorkflowIconShape,
} from "../workflows/workflowIconData.generated";
import { resolveToolIcon } from "../workflows/workflowPresentation";

/**
 * Icons for the content-hub index pages, ported from GAIA's `@icons`
 * solid-rounded set and the workflow card's icon helpers.
 *
 * The workflow glyphs and tool-icon config are the data the Workflows page
 * already inlines; this module reuses that generated file read-only and adds
 * the one glyph the hubs draw themselves (`CircleArrowRight02Icon`, the arrow
 * on every persona card). Nothing here is React.
 */

const HUB_SHAPES: Readonly<Record<string, WorkflowIconShape>> = {
  CircleArrowRight02Icon: {
    viewBox: "0 0 24 24",
    elements: [
      {
        tag: "path",
        attrs: {
          d: "M12 1.25C17.9371 1.25 22.75 6.06294 22.75 12C22.75 17.9371 17.9371 22.75 12 22.75C6.06294 22.75 1.25 17.9371 1.25 12C1.25 6.06294 6.06294 1.25 12 1.25ZM13.0928 7.69434C12.6481 7.36719 12.0227 7.46273 11.6953 7.90723C11.3882 8.32417 11.4524 8.89999 11.8281 9.24023C11.9202 9.30979 12.2724 9.58081 12.4316 9.70508C12.7514 9.95461 13.1747 10.2945 13.5947 10.6592C13.7252 10.7725 13.8525 10.8872 13.9756 11H8C7.44773 11 7.00002 11.4477 7 12C7.00001 12.5523 7.44772 13 8 13H13.9756C13.8525 13.1128 13.7252 13.2275 13.5947 13.3408C13.1747 13.7055 12.7514 14.0454 12.4316 14.2949C12.2724 14.4192 11.9202 14.6902 11.8281 14.7598C11.4525 15.0999 11.3876 15.6759 11.6943 16.0928C12.0218 16.5373 12.6481 16.6328 13.0928 16.3057C13.1921 16.2307 13.4933 16.0028 13.6621 15.8711C13.9986 15.6085 14.4503 15.2456 14.9053 14.8506C15.3553 14.4599 15.831 14.0177 16.2021 13.5977C16.3866 13.3888 16.567 13.1623 16.7061 12.9316C16.8286 12.7283 17 12.3938 17 12L16.9922 11.8555C16.9577 11.5248 16.8133 11.2463 16.7061 11.0684C16.567 10.8377 16.3866 10.6112 16.2021 10.4023C15.831 9.98232 15.3553 9.54012 14.9053 9.14941C14.4503 8.75441 13.9986 8.39151 13.6621 8.12891C13.4933 7.99719 13.1921 7.76934 13.0928 7.69434Z",
          fill: "currentColor",
        },
      },
    ],
  },
};

const shape = (name: string): WorkflowIconShape | undefined =>
  HUB_SHAPES[name] ?? WORKFLOW_ICON_SHAPES[name];

interface IconSize {
  readonly width: number;
  readonly height: number;
  readonly className?: string | undefined;
  readonly color?: string | undefined;
}

/** One gaia-icons glyph, with the attributes the component puts on its `<svg>`. */
export const iconSvg = <M>(
  h: H<M>,
  name: string,
  size: IconSize,
): View.Content<M, never> | null => {
  const glyph = shape(name);
  if (!glyph) return null;

  const svg = h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", String(size.width))
    .attr("height", String(size.height))
    .attr("viewBox", glyph.viewBox)
    .attr("fill", "currentColor")
    .attr("stroke", "none")
    .attr("stroke-width", "0")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round");
  const withClass =
    size.className === undefined ? svg : svg.class(size.className);
  const withColor =
    size.color === undefined
      ? withClass
      : withClass.style({ color: size.color });

  return withColor.children(
    glyph.elements.map((element, index) => {
      const path = h.path
        .key(String(index))
        .attr("d", element.attrs.d ?? "")
        .attr("fill", element.attrs.fill ?? "currentColor");
      const fillRule = element.attrs["fill-rule"];
      return fillRule ? path.attr("fill-rule", fillRule) : path;
    }),
  );
};

/** The `AutoInvertIcon` markup toolIcons.tsx puts inside an image icon. */
const autoInvertIcon = <M>(
  h: H<M>,
  src: string,
  alt: string,
  size: number,
): View.Content<M, never> => {
  const classes = "aspect-square rounded-[18%] object-contain";

  if (src.toLowerCase().endsWith(".svg")) {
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
 * `getToolCategoryIcon`: resolves a step category to a logo or an inline glyph,
 * wrapped in the same rounded background tile when asked.
 */
export const toolCategoryIcon = <M>(
  h: H<M>,
  category: string,
  options: { readonly size: number; readonly showBackground: boolean },
): View.Content<M, never> | null => {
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
const customWorkflowIcon = <M>(
  h: H<M>,
  slug: string,
  iconColor: string | null | undefined,
): View.Content<M, never> | null => {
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

/** `WorkflowIcons`, with the same rotation, overlap and +N badge. */
export const WorkflowIcons = <M>(
  h: H<M>,
  steps: readonly { readonly category: string }[],
  icon: string | null | undefined,
  iconColor: string | null | undefined,
): View.Content<M, never> => {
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

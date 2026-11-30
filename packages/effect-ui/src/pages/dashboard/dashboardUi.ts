import type { View } from "@effect/ui";
import type { Todo } from "../../domain/Todo";
import type { DashboardH, DashboardMessage } from "./dashboard.types";
import { CHEVRON_RIGHT_PATH, DISCORD_PATH, GLYPHS } from "./icons";

// ---------------------------------------------------------------------------
// Shared class strings
// ---------------------------------------------------------------------------

/**
 * HeroUI Chip size="sm" radius="sm" variant="flat". The class strings are the
 * merged output of the chip theme and each caller's className, so the DOM
 * keeps the chip's own classes exactly.
 */
const CHIP_BASE =
  "relative max-w-fit min-w-min justify-between box-border whitespace-nowrap h-6 text-tiny rounded-small";
export const CHIP_DEFAULT = `${CHIP_BASE} bg-default/40 flex items-center text-zinc-400 px-1`;
export const CHIP_SUCCESS = `${CHIP_BASE} bg-success/20 dark:text-success flex items-center text-zinc-400 px-1`;
export const CHIP_DANGER = `${CHIP_BASE} bg-danger/20 dark:text-danger-500 flex items-center text-zinc-400 px-1`;
export const CHIP_PRIMARY = `${CHIP_BASE} bg-primary/20 flex items-center text-zinc-400 px-1`;
export const CHIP_WARNING = `${CHIP_BASE} bg-warning/20 dark:text-warning flex items-center text-zinc-400 px-1`;
export const CHIP_TRACKED = `${CHIP_BASE} bg-primary/20 flex items-center text-primary px-1`;
export const CHIP_PLAIN = `${CHIP_BASE} bg-default/40 inline-flex items-center text-zinc-400 px-1`;
export const CHIP_CONTENT = "flex-1 text-inherit font-normal px-1 pl-0.5";
export const CHIP_ICON = "max-h-[80%] mx-1";

export const PRIORITY_CHIP: Record<Todo["priority"], string | null> = {
  high: "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap h-6 text-tiny rounded-small px-2 text-red-400 bg-red-400/10",
  medium:
    "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap h-6 text-tiny rounded-small px-2 text-yellow-400 bg-yellow-400/10",
  low: "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap h-6 text-tiny rounded-small px-2 text-blue-400 bg-blue-400/10",
  none: null,
};

export const CHECKBOX_BASE =
  "relative inline-flex items-center justify-center shrink-0 overflow-hidden before:content-[''] before:absolute before:inset-0 before:border-solid before:border-2 before:box-border before:border-default after:content-[''] after:absolute after:inset-0 after:scale-50 after:opacity-0 after:origin-center group-data-[selected=true]:after:scale-100 group-data-[selected=true]:after:opacity-100 group-data-[hover=true]:before:bg-default-100 outline-solid outline-transparent group-data-[focus-visible=true]:z-10 group-data-[focus-visible=true]:ring-2 group-data-[focus-visible=true]:ring-focus group-data-[focus-visible=true]:ring-offset-2 group-data-[focus-visible=true]:ring-offset-background w-5 h-5 me-2 rounded-full before:rounded-full after:rounded-full before:transition-colors group-data-[pressed=true]:scale-95 transition-transform after:transition-transform-opacity after:!ease-linear after:!duration-200 motion-reduce:transition-none";

/** `useTodoItem`'s `color` prop: the checked fill follows the todo's priority. */
export const CHECKBOX_COLOR: Record<Todo["priority"], string> = {
  high: "after:bg-danger after:text-danger-foreground text-danger-foreground",
  medium:
    "after:bg-warning after:text-warning-foreground text-warning-foreground",
  low: "after:bg-primary after:text-primary-foreground text-primary-foreground",
  none: "after:bg-default after:text-default-foreground text-default-foreground",
};

export const PRIORITY_RING: Record<Todo["priority"], string> = {
  high: "border-red-500",
  medium: "border-yellow-500",
  low: "border-blue-500",
  none: "border-zinc-500",
};

// HeroUI Button's shared base and the sizes used on the page.
const BUTTON_BASE =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 transition-transform-colors-opacity motion-reduce:transition-none";
const ASK_GAIA_BUTTON = `${BUTTON_BASE} text-tiny gap-2 rounded-small px-3 min-w-16 h-8 bg-default/40 text-zinc-400 text-xs [&>svg]:max-w-[theme(spacing.8)]`;
export const REFRESH_BUTTON = `${BUTTON_BASE} text-tiny gap-2 rounded-small px-0 !gap-0 min-w-8 w-8 h-8 bg-transparent data-[hover=true]:bg-default/40 min-w-0 text-zinc-400 transition-colors duration-200 hover:bg-zinc-800`;
export const CONNECT_BUTTON = `${BUTTON_BASE} px-4 min-w-20 h-10 text-small gap-2 rounded-medium bg-primary text-primary-foreground mt-2 px-4`;

// HeroUI Skeleton (`@heroui/theme` skeleton()), as `Skeleton` renders it.
export const SKELETON_BASE =
  "group relative overflow-hidden bg-content3 dark:bg-content2 pointer-events-none before:opacity-100 before:absolute before:inset-0 before:-translate-x-full before:border-t before:border-content4/30 before:bg-gradient-to-r before:from-transparent before:via-content4 dark:before:via-default-700/10 before:to-transparent after:opacity-100 after:absolute after:inset-0 after:-z-10 after:bg-content3 dark:after:bg-content2 data-[loaded=true]:pointer-events-auto data-[loaded=true]:overflow-visible data-[loaded=true]:!bg-transparent data-[loaded=true]:before:opacity-0 data-[loaded=true]:before:-z-10 data-[loaded=true]:before:animate-none data-[loaded=true]:after:opacity-0 before:animate-shimmer transition-background !duration-300";
export const SKELETON_CONTENT =
  "opacity-0 group-data-[loaded=true]:opacity-100 transition-opacity motion-reduce:transition-none !duration-300";

// shadcn `Button` from the demo composer, with its size/variant overrides
// merged in (tailwind-merge drops the conflicting defaults).
const SHADCN_BUTTON =
  "inline-flex items-center active:scale-95 transition-all! duration-300 justify-center gap-2 whitespace-nowrap text-sm font-medium disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg:not([class*='size-'])]:size-4 shrink-0 [&_svg]:shrink-0 outline-none focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px] aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40 aria-invalid:border-destructive cursor-pointer";
export const SHADCN_ICON_BUTTON = `${SHADCN_BUTTON} size-9`;

// ---------------------------------------------------------------------------
// Small building blocks
// ---------------------------------------------------------------------------

export const glyph = (
  h: DashboardH,
  name: string,
  className?: string,
  width = 24,
  height = 24,
) =>
  h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", String(width))
    .attr("height", String(height))
    .attr("viewBox", "0 0 24 24")
    .attr("fill", "currentColor")
    .attr("stroke", "none")
    .attr("stroke-width", "0")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .class(className)
    .children(
      (GLYPHS[name] ?? GLYPHS.Tools ?? []).map((path) =>
        h.path
          .attr("d", path.d)
          .attr("fill", "currentColor")
          .attr("fill-rule", path.fillRule),
      ),
    );

export const brandIcon = (
  h: DashboardH,
  paths: readonly { readonly d: string; readonly fill: string }[],
  width: number,
  height: number,
  viewBox: string,
) =>
  h.svg
    .attr("fill", "transparent")
    .attr("height", String(height))
    .attr("width", String(width))
    .attr("viewBox", viewBox)
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .children(
      paths.map((path) => h.path.attr("d", path.d).attr("fill", path.fill)),
    );

export const discordIcon = (h: DashboardH, width: number, height: number) =>
  h.svg
    .attr("aria-hidden", "true")
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", String(width))
    .attr("height", String(height))
    .attr("fill", "currentColor")
    .attr("color", "#5865f2")
    .attr("viewBox", "0 0 16 16")
    .children(h.path.attr("d", DISCORD_PATH));

export const chevronRight = (h: DashboardH) =>
  h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", "20")
    .attr("height", "20")
    .attr("viewBox", "0 0 24 24")
    .attr("fill", "none")
    .attr("stroke", "currentColor")
    .attr("stroke-width", "2")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .class("text-zinc-400")
    .children(h.path.attr("d", CHEVRON_RIGHT_PATH));

export const checkIcon = (h: DashboardH) =>
  h.svg
    .attr("aria-hidden", "true")
    .attr("fill", "none")
    .attr("role", "presentation")
    .attr("stroke", "currentColor")
    .attr("stroke-dasharray", "22")
    .attr("stroke-dashoffset", "66")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .attr("stroke-width", "2")
    .attr("viewBox", "0 0 17 18")
    .class(
      "z-10 opacity-0 group-data-[selected=true]:opacity-100 pointer-events-none w-4 h-3 transition-opacity motion-reduce:transition-none",
    )
    .children(h.polyline.attr("points", "1 9 7 14 15 4"));

export const chip = (
  h: DashboardH,
  className: string,
  icon: View.Content<typeof DashboardMessage.Type, never> | null,
  label: string,
  color?: string | undefined,
) =>
  h.div
    .class(className)
    .style({ color })
    .children(icon, h.span.class(CHIP_CONTENT).children(label));

export const capitalize = (value: string) =>
  value.charAt(0).toUpperCase() + value.slice(1);

export const emptyIcon = (h: DashboardH, name: string) =>
  h.div
    .class("mb-2 opacity-50")
    .children(glyph(h, name, "h-6 w-6 text-zinc-500"));

/** HeroUI Spinner size="md" color="default". */
export const spinnerMd = (h: DashboardH) =>
  h.div
    .attr("aria-label", "Loading")
    .class("relative inline-flex flex-col gap-2 items-center justify-center")
    .children(
      h.div
        .class("relative flex w-8 h-8")
        .children(
          h.i.class(
            "absolute w-full h-full rounded-full border-3 border-b-default animate-spinner-ease-spin border-solid border-t-transparent border-l-transparent border-r-transparent",
          ),
          h.i.class(
            "absolute w-full h-full rounded-full border-3 border-b-default opacity-75 animate-spinner-linear-spin border-dotted border-t-transparent border-l-transparent border-r-transparent",
          ),
        ),
    );

export const avatar = (h: DashboardH, picture: string, name: string) =>
  h.span
    .attr("tabindex", "-1")
    .attr("data-hover", "false")
    .attr("data-focus", "false")
    .attr("data-focus-visible", "false")
    .class(
      "flex relative justify-center items-center box-border overflow-hidden align-middle text-white z-0 w-8 h-8 text-tiny bg-default text-default-foreground rounded-full shrink-0 ml-1 hover:scale-120 rotate-6 transition",
    )
    .children(
      h.img
        .attr("src", picture)
        .attr("alt", name)
        .attr("data-loaded", "true")
        .class(
          "flex object-cover w-full h-full transition-opacity !duration-500 opacity-0 data-[loaded=true]:opacity-100",
        ),
    );

// ---------------------------------------------------------------------------
// CardAction trigger (the dropdown contents are not ported)
// ---------------------------------------------------------------------------

export const askGaiaButton = (h: DashboardH) =>
  h.button
    .attr("type", "button")
    .class(ASK_GAIA_BUTTON)
    .children(
      "Ask GAIA",
      h.svg
        .attr("xmlns", "http://www.w3.org/2000/svg")
        .attr("width", "24")
        .attr("height", "24")
        .attr("viewBox", "0 0 24 24")
        .attr("fill", "currentColor")
        .attr("stroke", "none")
        .attr("stroke-width", "0")
        .class("h-3.5 w-3.5")
        .children(
          ...(GLYPHS.ArrowUpRight01 ?? []).map((path) =>
            h.path
              .attr("d", path.d)
              .attr("fill", "currentColor")
              .attr("fill-rule", path.fillRule),
          ),
        ),
    );

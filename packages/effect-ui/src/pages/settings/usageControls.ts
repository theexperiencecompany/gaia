import type { View } from "@effect/ui";
import { DAY_RANGES } from "./usageData";
import type { IconPath } from "./usageIcons";
import { INFO_PATHS } from "./usageIcons";
import type { Message, SettingsUsageH } from "./usageModel";

export const CARD = "rounded-2xl bg-zinc-900/60";

const TAB_LIST =
  "relative flex h-fit gap-2 items-center flex-nowrap overflow-x-scroll scrollbar-hide rounded-full bg-zinc-800/80 p-0.5";
const TAB_BUTTON =
  "z-0 w-full py-1 flex group relative justify-center items-center cursor-pointer transition-opacity tap-highlight-transparent data-[disabled=true]:cursor-not-allowed data-[disabled=true]:opacity-30 data-[hover-unselected=true]:opacity-disabled outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 text-tiny rounded-full h-6";
const TAB_CONTENT =
  "relative z-10 whitespace-nowrap transition-colors text-xs font-medium";
const SELECTED_PILL = "bg-zinc-700 shadow-small";

export const ICON_BUTTON_BASE =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 text-tiny gap-2 px-0 !gap-0 transition-transform-colors-opacity motion-reduce:transition-none bg-transparent";

export const CHIP_BASE =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-6 text-tiny rounded-full";

export const icon = (
  h: SettingsUsageH,
  paths: readonly IconPath[],
  className: string,
  size: number,
): View.Content<Message, never> =>
  h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", String(size))
    .attr("height", String(size))
    .attr("viewBox", "0 0 24 24")
    .attr("fill", "currentColor")
    .attr("stroke", "none")
    .attr("stroke-width", "0")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .attr("aria-hidden", "true")
    .class(className)
    .children(
      paths.map((path) =>
        h.path
          .attr("d", path.d)
          .attr("fill", "currentColor")
          .attr("fill-rule", path.evenOdd === true ? "evenodd" : undefined),
      ),
    );

export const InfoTip = (h: SettingsUsageH): View.Content<Message, never> =>
  h.span
    .class("cursor-default text-zinc-600 transition-colors hover:text-zinc-400")
    .children(icon(h, INFO_PATHS, "", 15));

/** HeroUI's `Tabs` pill group, with the selected tab carrying the cursor. */
export const PillTabs = (
  h: SettingsUsageH,
  options: {
    readonly ariaLabel?: string;
    readonly className?: string;
    readonly tabClassName: string;
    readonly items: readonly { readonly key: string; readonly label: string }[];
    readonly selected: string;
    readonly onSelect: (key: string) => Message | undefined;
  },
): View.Content<Message, never> =>
  h.div
    .attr("data-slot", "base")
    .attr("aria-label", options.ariaLabel)
    .class(
      `inline-flex${options.className === undefined ? "" : ` ${options.className}`}`,
    )
    .children(
      h.div
        .attr("data-slot", "tabList")
        .attr("role", "tablist")
        .attr("aria-orientation", "horizontal")
        .attr("aria-label", options.ariaLabel)
        .class(TAB_LIST)
        .children(
          options.items.map((item) => {
            const selected = item.key === options.selected;
            return h.button
              .key(item.key)
              .attr("type", "button")
              .attr("role", "tab")
              .attr("data-key", item.key)
              .attr("data-selected", selected ? "true" : "false")
              .attr("aria-selected", selected ? "true" : "false")
              .attr("data-slot", "tab")
              .class(
                `${TAB_BUTTON} ${options.tabClassName}${
                  selected ? ` ${SELECTED_PILL}` : ""
                }`,
              )
              .on("click", () => options.onSelect(item.key))
              .children(
                h.div
                  .attr("data-slot", "tabContent")
                  .class(
                    `${TAB_CONTENT} ${
                      selected ? "text-zinc-100" : "text-zinc-500"
                    }`,
                  )
                  .children(item.label),
              );
          }),
        ),
    );

export const HERO_TABS = [
  { key: "month", label: "Month" },
  { key: "day", label: "Today" },
] as const;

export const TOOL_TABS = [
  { key: "day", label: "Today" },
  { key: "month", label: "Month" },
] as const;

export const METRIC_TABS = [
  { key: "actions", label: "Actions" },
  { key: "tokens", label: "Tokens" },
] as const;

export const RANGE_TABS = DAY_RANGES.map((range) => ({
  key: range.key,
  label: range.label,
}));

/** The chart wrapper `ChartContainer` renders around every Recharts child. */
export const CHART_CONTAINER_CLASS =
  "flex aspect-square size-32 justify-center text-xs [&_.recharts-surface]:outline-hidden";

import type { H } from "@effect/ui/html/Html";

/**
 * HeroUI controls the settings pages render, rebuilt from the exact class
 * strings `@heroui/theme` resolves for each prop set (button, chip, input,
 * select). The rendered DOM matches the React components; only the selectors
 * HeroUI drives from JavaScript are rewritten, as in `SettingsAccountPage`:
 * `data-[hover=true]:` → `hover:`, `group-data-[focus=true]:` →
 * `focus-within:`, and `data-[focus-visible=true]:` → `has-[:focus-visible]:`
 * on the select trigger. The inert `data-*` variants are still emitted, so a
 * class list stays readable beside the React call it came from.
 *
 * A select is a native `<select>` laid transparent over the HeroUI trigger.
 * The closed trigger is pixel-identical; the browser's own picker replaces
 * HeroUI's popover (the popover is React-only surface, like the toasts).
 */

export const BUTTON_BASE =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none outline-solid outline-transparent select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 [&>svg]:max-w-[theme(spacing.8)] transition-transform-colors-opacity motion-reduce:transition-none hover:opacity-hover";
export const BUTTON_SM = "px-3 min-w-16 h-8 text-tiny gap-2 rounded-small";
export const BUTTON_MD = "px-4 min-w-20 h-10 text-small gap-2 rounded-medium";
export const BUTTON_SOLID_PRIMARY = "bg-primary text-primary-foreground";
export const BUTTON_SOLID_DEFAULT = "bg-default text-default-foreground";
export const BUTTON_FLAT_DANGER =
  "bg-danger/20 text-danger-600 dark:text-danger-500";
/** `size="sm" variant="flat"` with the Preferences page's own colors. */
export const BUTTON_FLAT_MUTED =
  "border-zinc-700 bg-zinc-800/50 text-zinc-300 hover:bg-zinc-700/50";
/** `size="sm" variant="flat"` plus `rounded-xl`, as the Approvals row draws it. */
export const BUTTON_FLAT_SM_ROUNDED_XL =
  "bg-default/40 text-default-700 rounded-xl";
export const BUTTON_DISABLED = "opacity-disabled pointer-events-none";

// HeroUI resolves `labelPlacement` to "outside" for an Input without a label,
// so the wrapper sits in a `mainWrapper` div and the base keeps its own classes.
export const INPUT_BASE_CLASS =
  "group flex flex-col data-[hidden=true]:hidden w-full relative justify-end data-[has-label=true]:mt-[calc(var(--heroui-font-size-small)_+_10px)]";
export const INPUT_MAIN_WRAPPER_CLASS = "h-full flex flex-col";
export const INPUT_CLASS =
  "w-full font-normal bg-transparent !outline-solid placeholder:text-foreground-500 focus-visible:outline-solid outline-transparent data-[has-start-content=true]:ps-1.5 data-[has-end-content=true]:pe-1.5 data-[type=color]:rounded-none file:cursor-pointer file:bg-transparent file:border-0 autofill:bg-transparent bg-clip-text dark:autofill:[-webkit-text-fill-color:hsl(var(--heroui-foreground))] [&::-ms-reveal]:hidden text-small group-data-[has-value=true]:text-default-foreground";
export const INPUT_WRAPPER_CLASS =
  "relative w-full inline-flex tap-highlight-transparent flex-row items-center shadow-xs px-3 gap-3 bg-default-100 hover:bg-default-200 focus-within:bg-default-100 h-10 min-h-10 rounded-medium transition-background motion-reduce:transition-none !duration-150 outline-solid outline-transparent has-[:focus-visible]:z-10 has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-focus has-[:focus-visible]:ring-offset-2 has-[:focus-visible]:ring-offset-background";
/**
 * The same wrapper for an Input whose `classNames.inputWrapper` sets its own
 * background: `tailwind-merge` drops `bg-default-100` for `bg-zinc-800/50`, as
 * `CustomResponseStyleInput` renders it.
 */
export const INPUT_WRAPPER_CUSTOM_BG_CLASS =
  "relative w-full inline-flex tap-highlight-transparent flex-row items-center shadow-xs px-3 gap-3 hover:bg-default-200 focus-within:bg-default-100 h-10 min-h-10 rounded-medium transition-background motion-reduce:transition-none !duration-150 outline-solid outline-transparent has-[:focus-visible]:z-10 has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-focus has-[:focus-visible]:ring-offset-2 has-[:focus-visible]:ring-offset-background bg-zinc-800/50 hover:bg-zinc-700/50";
export const INPUT_INNER_WRAPPER_CLASS =
  "inline-flex w-full items-center h-full box-border";

export type SettingsSelectOption = {
  readonly value: string;
  readonly label: string;
};

const SELECT_BASE_MD =
  "group flex flex-col w-full transition-background motion-reduce:transition-none !duration-150 group relative justify-end data-[has-label=true]:mt-[calc(var(--heroui-font-size-small)_+_10px)]";
const SELECT_BASE_SM =
  "group flex flex-col transition-background motion-reduce:transition-none !duration-150 group relative justify-end data-[has-label=true]:mt-[calc(var(--heroui-font-size-small)_+_8px)]";

const SELECT_TRIGGER_MD =
  "relative px-3 gap-3 w-full inline-flex flex-row items-center shadow-xs tap-highlight-transparent group-focus-within:bg-default-200 h-10 rounded-medium group-hover:bg-default-200 outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 bg-zinc-800/50 group-hover:bg-zinc-700/50 cursor-pointer min-h-[36px] group-has-[:focus-visible]:outline-focus group-has-[:focus-visible]:outline-2 group-has-[:focus-visible]:outline-offset-2";
const SELECT_TRIGGER_SM =
  "relative gap-3 w-full inline-flex flex-row items-center shadow-xs tap-highlight-transparent group-focus-within:bg-default-200 h-8 min-h-8 px-2 rounded-small bg-default-100 group-hover:bg-default-200 outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 group-has-[:focus-visible]:outline-focus group-has-[:focus-visible]:outline-2 group-has-[:focus-visible]:outline-offset-2";

const SELECT_INNER_WRAPPER =
  "inline-flex h-fit w-[calc(100%_-theme(spacing.6))] min-h-4 items-center gap-1.5 box-border";

const SELECT_VALUE_MD =
  "font-normal w-full text-start truncate group-data-[has-value=true]:text-default-foreground text-white text-sm";
const SELECT_VALUE_SM =
  "text-foreground-500 font-normal w-full text-start text-small truncate group-data-[has-value=true]:text-default-foreground";

const SELECTOR_ICON =
  "absolute end-3 w-4 h-4 transition-transform duration-150 ease motion-reduce:transition-none data-[open=true]:rotate-180";

const NATIVE_SELECT =
  "absolute inset-0 z-10 h-full w-full cursor-pointer appearance-none border-0 bg-transparent p-0 opacity-0 outline-none disabled:cursor-default";

/** The `ChevronDownIcon` HeroUI puts in a select trigger. */
const ChevronDown = <M>(h: H<M>) =>
  h.svg
    .attr("aria-hidden", "true")
    .attr("fill", "none")
    .attr("height", "1em")
    .attr("role", "presentation")
    .attr("stroke", "currentColor")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round")
    .attr("stroke-width", "1.5")
    .attr("viewBox", "0 0 24 24")
    .attr("width", "1em")
    .attr("data-slot", "selectorIcon")
    .attr("data-open", "false")
    .class(SELECTOR_ICON)
    .children(h.path.attr("d", "m6 9 6 6 6-6"));

export const SettingsSelect = <M>(
  h: H<M>,
  options: {
    /** The native select's accessible name; React leaves it unnamed. */
    readonly ariaLabel: string;
    readonly placeholder: string;
    /** The selected key, or `""` for none. A key outside `items` shows the placeholder. */
    readonly value: string;
    readonly items: readonly SettingsSelectOption[];
    readonly size?: "md" | "sm";
    readonly className?: string;
    readonly disabled?: boolean;
    readonly onSelect: (value: string) => M;
  },
) => {
  const size = options.size ?? "md";
  const disabled = options.disabled === true;
  const selected = options.items.find((item) => item.value === options.value);
  const shown = selected === undefined ? options.placeholder : selected.label;
  const base =
    size === "md"
      ? `${SELECT_BASE_MD}${
          options.className === undefined ? "" : ` ${options.className}`
        }`
      : `${SELECT_BASE_SM}${
          options.className === undefined ? " w-full" : ` ${options.className}`
        }`;

  return h.div
    .attr("data-slot", "base")
    .attr("data-filled", "true")
    .attr("data-has-value", selected === undefined ? "false" : "true")
    .attr("data-has-label", "false")
    .attr("data-has-helper", "false")
    .attr("data-has-end-content", "false")
    .attr("data-invalid", "false")
    .attr("data-has-label-outside", "false")
    .class(`${base}${disabled ? " opacity-disabled pointer-events-none" : ""}`)
    .children(
      h.div
        .attr("data-slot", "mainWrapper")
        .class("w-full flex flex-col")
        .children(
          h.div
            .attr("data-slot", "trigger")
            .attr("data-open", "false")
            .attr("data-disabled", disabled ? "true" : "false")
            .attr("data-focus", "false")
            .attr("data-pressed", "false")
            .attr("data-focus-visible", "false")
            .attr("data-hover", "false")
            .class(
              `${size === "md" ? SELECT_TRIGGER_MD : SELECT_TRIGGER_SM}${
                disabled ? " pointer-events-none" : ""
              }`,
            )
            .children(
              h.div
                .attr("data-slot", "innerWrapper")
                .class(SELECT_INNER_WRAPPER)
                .children(
                  h.span
                    .attr("data-slot", "value")
                    .class(size === "md" ? SELECT_VALUE_MD : SELECT_VALUE_SM)
                    .children(shown),
                ),
              ChevronDown(h),
            ),
        ),
      // HeroUI's HiddenSelect, made the visible control: transparent, over the
      // trigger, so the browser's picker drives the page.
      h.select
        .attr("data-slot", "nativeSelect")
        .attr("aria-label", options.ariaLabel)
        .disabled(disabled)
        .value(options.value)
        .class(NATIVE_SELECT)
        .on("change", ({ value }) => options.onSelect(value))
        .children(
          // React's placeholder is not a pickable item; the hidden select's
          // empty option is disabled for the same reason.
          h.option
            .attr("value", "")
            .disabled(true)
            .children(options.placeholder),
          options.items.map((item) =>
            h.option
              .key(item.value)
              .attr("value", item.value)
              .children(item.label),
          ),
        ),
    );
};

const CHIP_BASE_SM_FLAT_SUCCESS =
  "relative max-w-fit min-w-min inline-flex items-center justify-between box-border whitespace-nowrap px-1 h-6 text-tiny rounded-full bg-success/20 text-success-700 dark:text-success";

/** The `size="sm" variant="flat" color="success"` Chip the Approvals header draws. */
export const SettingsChip = <M>(h: H<M>, label: string) =>
  h.div
    .class(CHIP_BASE_SM_FLAT_SUCCESS)
    .children(
      h.span.class("flex-1 text-inherit font-normal px-1").children(label),
    );

import { glyph } from "./icons";
import type { Option } from "./onboarding.types";
import type { OnboardingH, OnboardingMessage } from "./onboardingModel";
import {
  CHIP_BASE,
  CHIP_CONTENT,
  CHIP_DISABLED,
  CHIP_END_ICON,
  CHIP_ICON,
  OPTION_STYLE,
  TINTS,
} from "./onboardingStyles";

const OptionChip = (
  h: OnboardingH,
  option: Option,
  options: {
    readonly selected: boolean;
    readonly disabled: boolean;
    readonly note: string | null;
    readonly onSelect: () => OnboardingMessage;
  },
) => {
  const style = OPTION_STYLE[option.value];
  const tint = TINTS[style?.tint ?? "indigo"];
  const button = h.button
    .attr("type", "button")
    .attr("aria-pressed", options.selected ? "true" : "false")
    .class(
      `${CHIP_BASE} cursor-pointer ${
        options.selected ? tint.active : tint.idle
      }${options.disabled ? ` ${CHIP_DISABLED}` : ""}`,
    )
    .on("click", options.onSelect)
    .children(
      glyph(h, style?.glyph ?? "Sparkles", CHIP_ICON),
      h.span.class(CHIP_CONTENT).children(option.label),
      options.note === null ? null : glyph(h, "Sparkles", CHIP_END_ICON),
    );

  return h.div.key(option.value).children(
    h.span
      .attr(
        "style",
        `z-index:${options.selected ? 1 : 0};${
          options.selected ? "transform:scale(1.04)" : ""
        }`,
      )
      .class("relative inline-block")
      .children(button),
  );
};

export const ChipRow = (
  h: OnboardingH,
  options: {
    readonly label: string;
    readonly items: readonly Option[];
    readonly isSelected: (value: string) => boolean;
    readonly isDisabled?: (value: string) => boolean;
    readonly note?: (value: string) => string | null;
    readonly onSelect: (value: string) => OnboardingMessage;
  },
) =>
  h
    .fieldset()
    .attr("aria-label", options.label)
    .class("flex w-full min-w-0 flex-wrap justify-end gap-2.5")
    .children(
      options.items.map((option) =>
        OptionChip(h, option, {
          selected: options.isSelected(option.value),
          disabled:
            !options.isSelected(option.value) &&
            (options.isDisabled?.(option.value) ?? false),
          note: options.note?.(option.value) ?? null,
          onSelect: () => options.onSelect(option.value),
        }),
      ),
    );

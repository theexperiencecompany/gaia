/**
 * A row of tinted icon chips, one per option, that pop in like a typed reply.
 * The onboarding questions and the public /demo share it.
 */

import { Chip, Tooltip } from "@heroui/react";
import { SparklesIcon } from "@icons";
import * as m from "motion/react-m";
import { shapeVariants } from "@/components/shared/shape";
import { EASE_OUT_QUART } from "../constants/motion";
import { OPTION_STYLE } from "../constants/optionStyle";
import type { OptionValue } from "../constants/options.types";

interface OptionChipsProps {
  /** Row alignment: answers sit right, like a reply; the demo centres them. */
  align?: "end" | "center";
  label: string;
  options: readonly { value: OptionValue; label: string }[];
  isSelected: (value: string) => boolean;
  /** Chips that can no longer be picked (the Q2 cap); selected ones stay live. */
  isDisabled?: (value: string) => boolean;
  /** Tooltip for chips picked for this person; the chip gets a sparkle. */
  personalisedNote?: (value: string) => string | null;
  onSelect: (value: string) => void;
}

const CHIP_STAGGER_SECONDS = 0.035;

export function OptionChips({
  align = "end",
  label,
  options,
  isSelected,
  isDisabled,
  personalisedNote,
  onSelect,
}: OptionChipsProps) {
  return (
    // <fieldset> is the semantic grouping element; `min-w-0` defeats its UA
    // `min-inline-size: min-content`, which would otherwise stop the pills wrapping.
    <fieldset
      aria-label={label}
      className={`flex w-full min-w-0 flex-wrap gap-2.5 ${align === "end" ? "justify-end" : "justify-center"}`}
    >
      {options.map((option, index) => {
        const selected = isSelected(option.value);
        const disabled = !selected && (isDisabled?.(option.value) ?? false);
        const note = personalisedNote?.(option.value) ?? null;
        const { icon: Icon, tint } = OPTION_STYLE[option.value];
        const chip = (
          <Chip<"button">
            size="lg"
            variant="tertiary"
            aria-pressed={selected}
            aria-disabled={disabled}
            render={(props) => <button type="button" {...props} />}
            onClick={() => {
              if (!disabled) onSelect(option.value);
            }}
            // One pastel per option, on the fill, the text and the icon; the
            // fill goes solid when picked. Founder's call, not a theme override.
            className={shapeVariants({
              shape: "pill",
              className: `cursor-pointer ${selected ? tint.active : tint.idle} ${disabled ? "pointer-events-none opacity-50" : ""}`,
            })}
          >
            <Icon className="size-4 shrink-0" />
            <Chip.Label className="font-medium">{option.label}</Chip.Label>
            {note ? <SparklesIcon className="size-3.5 shrink-0" /> : null}
          </Chip>
        );
        return (
          // Chips arrive one after another, like a reply being typed out, and
          // give a little under the finger when pressed.
          <m.div
            key={option.value}
            initial={{ opacity: 0, y: 6, scale: 0.96 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            whileTap={{ scale: 0.95 }}
            transition={{
              delay: index * CHIP_STAGGER_SECONDS,
              duration: 0.3,
              ease: EASE_OUT_QUART,
            }}
          >
            {/* A picked chip lifts a touch, the same for every chip: the
                tooltip wrapper on the personalised ones must not be the only
                thing that makes a selection feel like one. */}
            <m.span
              className="relative inline-block"
              style={{ zIndex: selected ? 1 : 0 }}
              animate={{ scale: selected ? 1.04 : 1 }}
              transition={{ type: "spring", stiffness: 500, damping: 28 }}
            >
              {note ? (
                <Tooltip delay={200}>
                  <Tooltip.Trigger>{chip}</Tooltip.Trigger>
                  <Tooltip.Content placement="top">{note}</Tooltip.Content>
                </Tooltip>
              ) : (
                chip
              )}
            </m.span>
          </m.div>
        );
      })}
    </fieldset>
  );
}

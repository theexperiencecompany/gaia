import { Component, Mount } from "@effect/ui";
import { Effect } from "effect";
import { glyph } from "./icons";
import type { OnboardingH, OnboardingMessage } from "./onboardingModel";
import {
  CTA_CLASS,
  INPUT_BASE,
  INPUT_CLASS,
  INPUT_HELPER_WRAPPER,
  INPUT_INNER_WRAPPER,
  INPUT_MAIN_WRAPPER,
  INPUT_WRAPPER,
} from "./onboardingStyles";

export const CtaButton = (
  h: OnboardingH,
  options: {
    readonly label: string;
    readonly disabled?: boolean;
    readonly onClick: () => OnboardingMessage;
  },
) =>
  h.button
    .disabled(options.disabled === true)
    .attr(
      "style",
      "background-color:#00bbff;color:#000000;border-color:rgba(0, 187, 255, 0.5);--hover-bg:rgba(0, 187, 255, 0.9);--border:rgba(255, 255, 255, 0.6);--gradient:rgba(255, 255, 255, 0.3);--shadow-color:rgba(0, 187, 255, 0.2);box-shadow:0 4px 5px 0px var(--shadow-color);transition:all 0.2s ease-in-out",
    )
    .class(CTA_CLASS)
    .on("click", options.onClick)
    .children(options.label, glyph(h, "CircleArrowRight02", "size-4"));

export const FocusOwnWords = Mount.make(
  "Onboarding/FocusOwnWords",
  {},
  (node: HTMLInputElement) =>
    Effect.sync(() => {
      node.focus();
      return Component.noop;
    }),
);

export const OwnWordsInput = (
  h: OnboardingH,
  options: {
    readonly label: string;
    readonly placeholder: string;
    readonly maxLength: number;
    readonly value: string;
    readonly onChange: (value: string) => OnboardingMessage;
    readonly onSubmit: () => OnboardingMessage;
  },
) => {
  const remaining = options.maxLength - options.value.length;
  const isAtLimit = remaining <= 0;
  const showsCounter = remaining <= 10;
  const helper = isAtLimit
    ? h.div
        .attr("data-slot", "error-message")
        .class("text-tiny text-danger")
        .children(`Keep it under ${options.maxLength} characters`)
    : showsCounter
      ? h.div
          .attr("data-slot", "description")
          .class("text-tiny text-foreground-400")
          .children(`${options.value.length}/${options.maxLength}`)
      : null;

  return h.div
    .attr("data-slot", "base")
    .attr("data-filled", "true")
    .attr("data-has-label", "false")
    .attr("data-has-helper", helper === null ? "false" : "true")
    .attr("data-invalid", isAtLimit ? "true" : "false")
    .class(INPUT_BASE)
    .children(
      h.div
        .attr("data-slot", "main-wrapper")
        .class(INPUT_MAIN_WRAPPER)
        .children(
          h.div
            .attr("data-slot", "input-wrapper")
            .attr("data-hover", "false")
            .attr("data-focus", "false")
            .attr("data-focus-visible", "false")
            .attr("style", "cursor:text")
            .class(INPUT_WRAPPER)
            .children(
              h.div
                .attr("data-slot", "inner-wrapper")
                .class(INPUT_INNER_WRAPPER)
                .children(
                  h.input
                    .attr("type", "text")
                    .attr("data-slot", "input")
                    .attr("data-type", "text")
                    .attr(
                      "data-filled",
                      options.value === "" ? "false" : "true",
                    )
                    .attr("data-has-start-content", "false")
                    .attr("data-has-end-content", "false")
                    .attr("aria-label", options.label)
                    .attr("placeholder", options.placeholder)
                    .attr("maxlength", String(options.maxLength))
                    .attr("aria-invalid", isAtLimit ? "true" : "false")
                    .value(options.value)
                    .class(INPUT_CLASS)
                    .on("input", ({ value }) => options.onChange(value))
                    .on("keydown", ({ key, composing }) => {
                      if (composing) return undefined;
                      return key === "Enter" ? options.onSubmit() : undefined;
                    })
                    .onMount(FocusOwnWords()),
                ),
            ),
          helper === null
            ? null
            : h.div
                .attr("data-slot", "helper-wrapper")
                .class(INPUT_HELPER_WRAPPER)
                .children(helper),
        ),
    );
};

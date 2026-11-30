import type { View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import {
  BUTTON_DISABLED,
  ERROR_ROW,
  HELPER_DESCRIPTION,
  HELPER_WRAPPER,
  INPUT_FADED_BASE,
  INPUT_FADED_CONTROL,
  INPUT_FADED_INNER,
  INPUT_FADED_LABEL,
  INPUT_FADED_WRAPPER,
  INPUT_FLAT_BASE,
  INPUT_FLAT_CONTROL,
  INPUT_FLAT_INNER,
  INPUT_FLAT_LABEL,
  INPUT_FLAT_WRAPPER,
  PRIMARY_BUTTON,
  REQUIRED_MARK,
  SPINNER_BASE,
  SPINNER_CIRCLE1,
  SPINNER_CIRCLE2,
  SPINNER_WRAPPER,
} from "./authContent";
import { authIcon } from "./authIcons";

/**
 * HeroUI's single-line `Input` as the auth forms configure it: the label sits
 * inside the box, the helper slot carries a description or an error, and an
 * optional end content holds the password toggle. The DOM is the one
 * `useInput` builds: a `base` div, the `input-wrapper`, the `label`, the
 * `inner-wrapper` with the input, then the helper wrapper.
 */

const inputTheme = (variant: "faded" | "flat") =>
  variant === "faded"
    ? {
        base: INPUT_FADED_BASE,
        label: INPUT_FADED_LABEL,
        wrapper: INPUT_FADED_WRAPPER,
        inner: INPUT_FADED_INNER,
        control: INPUT_FADED_CONTROL,
      }
    : {
        base: INPUT_FLAT_BASE,
        label: INPUT_FLAT_LABEL,
        wrapper: INPUT_FLAT_WRAPPER,
        inner: INPUT_FLAT_INNER,
        control: INPUT_FLAT_CONTROL,
      };

export interface TextFieldOptions<M> {
  readonly id: string;
  readonly label: string;
  readonly placeholder: string;
  readonly value: string;
  readonly variant?: "faded" | "flat";
  readonly type?: "text" | "email" | "password";
  readonly autoComplete?: string;
  readonly required?: boolean;
  /** HeroUI's `isDisabled`: the fields React disables while `isSubmitting`. */
  readonly disabled?: boolean;
  /** HeroUI's `description`, painted in the helper slot. */
  readonly description?: string;
  readonly endContent?: (h: H<M>) => View.Content<M, never>;
  readonly onInput?: (value: string) => M;
}

const fieldClasses = (
  theme: ReturnType<typeof inputTheme>,
  state: {
    readonly disabled: boolean;
    readonly filled: boolean;
    readonly required: boolean;
  },
) => {
  // `isRequired` adds HeroUI's three marker utilities to the label; without it
  // the label is the same string with the marker taken out.
  const label = state.required
    ? theme.label
    : theme.label.replace(`${REQUIRED_MARK} `, "");

  // `isDisabled` adds these utilities in the position HeroUI's variants put
  // them, so a submitting form paints the same field React disables.
  return {
    base: `${theme.base}${state.disabled ? ` ${BUTTON_DISABLED}` : ""}${
      state.filled ? " is-filled" : ""
    }`,
    label: state.disabled
      ? label.replace("cursor-text", "cursor-text pointer-events-none")
      : label,
    wrapper: state.disabled
      ? theme.wrapper.replace(
          "!duration-150",
          "pointer-events-none !duration-150",
        )
      : theme.wrapper,
  };
};

export const textField = <M>(
  h: H<M>,
  options: TextFieldOptions<M>,
): View.Content<M, never> => {
  const theme = inputTheme(options.variant ?? "faded");
  const filled = options.value !== "";
  const hasPlaceholder = options.placeholder !== "";
  const hasHelper = options.description !== undefined;
  const required = options.required === true;
  const disabled = options.disabled === true;
  const errorId = `${options.id}-error`;
  const classes = fieldClasses(theme, { disabled, filled, required });

  return (
    h.div
      .attr("data-slot", "base")
      .attr("data-filled", filled || hasPlaceholder ? "true" : undefined)
      .attr("data-filled-within", filled || hasPlaceholder ? "true" : undefined)
      .attr("data-required", required ? "true" : undefined)
      .attr("data-has-elements", "true")
      .attr("data-has-helper", hasHelper ? "true" : undefined)
      .attr("data-has-label", "true")
      .attr("data-disabled", disabled ? "true" : undefined)
      // Settled state: a placeholder makes `isPlaceholderShown` true, so HeroUI
      // omits the attribute on a field that is empty and has one.
      .attr("data-has-value", hasPlaceholder ? undefined : "true")
      .class(classes.base)
      .children(
        h.div
          .attr("data-slot", "input-wrapper")
          .class(classes.wrapper)
          .style({ cursor: "text" })
          .children(
            h.label
              .attr("data-slot", "label")
              .attr("id", `${options.id}-label`)
              .attr("for", options.id)
              .class(classes.label)
              .children(options.label),
            h.div
              .attr("data-slot", "inner-wrapper")
              .class(theme.inner)
              .children(
                h.input
                  .attr("data-slot", "input")
                  .attr("data-filled", filled ? "true" : undefined)
                  .attr("data-filled-within", filled ? "true" : undefined)
                  .attr(
                    "data-has-end-content",
                    options.endContent === undefined ? undefined : "true",
                  )
                  .attr("data-type", options.type ?? "text")
                  .attr("id", options.id)
                  .attr("type", options.type ?? "text")
                  .attr("autocomplete", options.autoComplete)
                  .attr("required", required ? "" : undefined)
                  .attr("disabled", disabled ? "" : undefined)
                  .attr("tabindex", "0")
                  .attr("aria-labelledby", `${options.id}-label`)
                  .attr("aria-describedby", hasHelper ? errorId : undefined)
                  .attr(
                    "placeholder",
                    hasPlaceholder ? options.placeholder : undefined,
                  )
                  .class(filled ? `${theme.control} is-filled` : theme.control)
                  .value(options.value)
                  .on("input", ({ value }) =>
                    options.onInput === undefined
                      ? undefined
                      : options.onInput(value),
                  ),
                options.endContent === undefined
                  ? undefined
                  : options.endContent(h),
              ),
          ),
        hasHelper
          ? h.div
              .attr("data-slot", "helper-wrapper")
              .class(HELPER_WRAPPER)
              .children(
                h.div
                  .attr("id", errorId)
                  .attr("data-slot", "description")
                  .class(HELPER_DESCRIPTION)
                  .children(options.description ?? ""),
              )
          : undefined,
      )
  );
};

/** `SecretInput`: the password field plus its show/hide toggle. */
export const secretField = <M>(
  h: H<M>,
  options: Omit<TextFieldOptions<M>, "type" | "endContent"> & {
    readonly revealed: boolean;
    readonly onToggle: M;
    readonly toggleClass: string;
  },
): View.Content<M, never> =>
  textField(h, {
    ...options,
    type: options.revealed ? "text" : "password",
    endContent: (h) =>
      h.button
        .attr("type", "button")
        .attr("data-react-aria-pressable", "true")
        .attr("aria-label", `${options.revealed ? "Hide" : "Show"} password`)
        .class(options.toggleClass)
        .on("click", options.onToggle)
        .children(
          authIcon(h, options.revealed ? "ViewOffSlash" : "View", {
            size: 16,
          }),
        ),
  });

/** `FormError`: the inline error row, announced to screen readers. */
export const formError = <M>(
  h: H<M>,
  message: string,
): View.Content<M, never> =>
  h.div
    .attr("role", "alert")
    .class(ERROR_ROW)
    .children(
      authIcon(h, "Alert01", { height: 17, className: "shrink-0" }),
      message,
    );

/** `Spinner color="primary"` at its default size and variant. */
export const spinner = <M>(h: H<M>): View.Content<M, never> =>
  h.div
    .attr("aria-label", "Loading")
    .class(SPINNER_BASE)
    .children(
      h.div
        .class(SPINNER_WRAPPER)
        .children(h.i.class(SPINNER_CIRCLE1), h.i.class(SPINNER_CIRCLE2)),
    );

/**
 * The spinner a loading HeroUI Button draws before its label:
 * `Spinner color="current" size="sm"`.
 */
export const buttonSpinner = <M>(h: H<M>): View.Content<M, never> =>
  h.div
    .attr("aria-label", "Loading")
    .class(SPINNER_BASE)
    .children(
      h.div
        .class("relative flex w-5 h-5")
        .children(
          h.i.class(
            "absolute w-full h-full rounded-full border-2 border-b-current animate-spinner-ease-spin border-solid border-t-transparent border-l-transparent border-r-transparent",
          ),
          h.i.class(
            "absolute w-full h-full rounded-full border-2 border-b-current opacity-75 animate-spinner-linear-spin border-dotted border-t-transparent border-l-transparent border-r-transparent",
          ),
        ),
    );

/** `Button type="submit" isLoading`: the spinner, then the label, and disabled. */
export const primarySubmitButton = <M>(
  h: H<M>,
  options: { readonly label: string; readonly submitting: boolean },
): View.Content<M, never> => {
  const { submitting } = options;
  return h.button
    .attr("type", "submit")
    .attr("data-react-aria-pressable", "true")
    .attr("data-disabled", submitting ? "true" : undefined)
    .attr("data-loading", submitting ? "true" : undefined)
    .attr("disabled", submitting ? "" : undefined)
    .class(
      submitting
        ? PRIMARY_BUTTON.replace(
            "rounded-medium ",
            `rounded-medium ${BUTTON_DISABLED} `,
          )
        : PRIMARY_BUTTON,
    )
    .children(submitting ? buttonSpinner(h) : undefined, options.label);
};

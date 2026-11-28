import { UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";
import {
  FORGOT_BUTTON,
  FORGOT_ROW,
  FORM_STACK,
  LOGIN_COPY,
  PRIMARY_BUTTON,
  SECRET_TOGGLE,
  SIGNUP_LINK,
} from "./authContent";
import { formError, secretField, textField } from "./authFields";
import { authIcon } from "./authIcons";
import { authShell } from "./authShell";

/**
 * `/login` in local-auth mode, ported 1:1 from
 * `apps/web/src/features/auth/components/LoginForm.tsx` and the `AuthShell`
 * the route wraps it in. The hosted route paints `RedirectLoader` instead and
 * never mounts this page.
 *
 * The form is painted, not wired: `onSubmit` hands the credentials to
 * `authApi.localLogin` and its session cookie, which is React-only surface
 * here. The browser's own `required` validation and the native email rule run
 * before `submit` fires, exactly as they do in React, so an empty field never
 * reaches the handler in either tree. Submitting valid credentials paints
 * nothing new, and `isSubmitting` never turns on because no request starts.
 * The reset-password modal behind "Forgot password?" is not ported.
 */

export const LoginModel = Schema.Struct({
  email: Schema.String,
  password: Schema.String,
  revealed: Schema.Boolean,
  error: Schema.String,
});

export type LoginModel = typeof LoginModel.Type;

export const LoginMessage = UiSchema.TaggedEnum({
  UpdatedEmail: { value: Schema.String },
  UpdatedPassword: { value: Schema.String },
  ToggledPassword: {},
  PressedSubmit: {},
});

type LoginH = H<typeof LoginMessage.Type>;

const LoginProps = Schema.Struct({
  /** `getTimeOfDay()` at mount, the wallpaper `AuthShell` picks. */
  timeOfDay: Schema.Literals(["morning", "day", "evening", "night"]),
});

export type LoginProps = typeof LoginProps.Type;

const LoginPageDef = Html.component({
  name: "AuthLoginPage",
  props: LoginProps,
  model: LoginModel,
  message: LoginMessage,
});

const form = (h: LoginH, model: LoginModel) =>
  h.form
    .class(FORM_STACK)
    .on("submit", LoginMessage.PressedSubmit(), { preventDefault: true })
    .children(
      textField(h, {
        id: "login-email",
        label: LOGIN_COPY.emailLabel,
        placeholder: LOGIN_COPY.emailPlaceholder,
        value: model.email,
        type: "email",
        autoComplete: "email",
        required: true,
        onInput: (value) => LoginMessage.UpdatedEmail({ value }),
      }),
      secretField(h, {
        id: "login-password",
        label: LOGIN_COPY.passwordLabel,
        placeholder: "",
        value: model.password,
        autoComplete: "current-password",
        required: true,
        revealed: model.revealed,
        toggleClass: SECRET_TOGGLE,
        onToggle: LoginMessage.ToggledPassword(),
        onInput: (value) => LoginMessage.UpdatedPassword({ value }),
      }),
      h.div.class(FORGOT_ROW).children(
        h.button
          .attr("type", "button")
          .attr("data-react-aria-pressable", "true")
          .class(FORGOT_BUTTON)
          .children(
            LOGIN_COPY.forgot,
            authIcon(h, "ArrowRight02", {
              size: 14,
              ariaHidden: true,
            }),
          ),
      ),
      model.error === "" ? undefined : formError(h, model.error),
      h.button
        .attr("type", "submit")
        .attr("data-react-aria-pressable", "true")
        .class(PRIMARY_BUTTON)
        .children(LOGIN_COPY.submit),
      h.a
        .attr("href", "/signup")
        .class(SIGNUP_LINK)
        .children(LOGIN_COPY.signup),
    );

export const LoginPageNoDeps = LoginPageDef.make({
  init: () => ({
    email: "",
    password: "",
    revealed: false,
    error: "",
  }),

  update: {
    UpdatedEmail: ($, { value }) => $.evolve({ email: value }),
    UpdatedPassword: ($, { value }) => $.evolve({ password: value }),
    ToggledPassword: ($) => $.evolve({ revealed: !$.model.revealed }),
    // `onSubmit` returns before `localLogin` for an empty field; the browser
    // already blocked that case, so the handler has nothing left to do.
    PressedSubmit: ($) => $.model,
  },

  view: (h, model) =>
    authShell(h, {
      title: LOGIN_COPY.title,
      subtitle: LOGIN_COPY.subtitle,
      timeOfDay: h.props.timeOfDay,
      children: (h) => form(h, model),
    }),
});

/** No queries or Commands: the form's submit is painted, not wired. */
export const LoginPage = LoginPageNoDeps;

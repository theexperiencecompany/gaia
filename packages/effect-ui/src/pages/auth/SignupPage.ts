import { UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";
import {
  CLOSED_NOTICE,
  CLOSED_STACK,
  FORM_STACK,
  MIN_PASSWORD_LENGTH,
  PASSWORD_TOO_SHORT,
  PRIMARY_BUTTON,
  PRIMARY_LINK,
  SECRET_TOGGLE,
  SIGNUP_COPY,
} from "./authContent";
import { formError, secretField, textField } from "./authFields";
import { authIcon } from "./authIcons";
import { authShell } from "./authShell";

/**
 * `/signup` in local-auth mode, ported 1:1 from
 * `apps/web/src/features/auth/components/{SignupForm,RegistrationClosedNotice}.tsx`
 * and the `AuthShell` the route wraps them in.
 *
 * The route resolves `SignupMode` on the server (`first_account`, `member` or
 * `closed`) and passes it here, so the title, the subtitle and the closed
 * notice are the route's values, not this page's guesses.
 *
 * The form is painted, not wired: a password shorter than
 * `MIN_PASSWORD_LENGTH` raises React's own message, and a long enough one
 * stops at `authApi.localSignup`, which is React-only surface here. The
 * registration-closed and invite-invalid errors only exist after that call, so
 * neither can be reached from local state. `onCreated` and the setup-wizard
 * embed are not ported.
 */

export const SignupMode = Schema.Literals([
  "first_account",
  "member",
  "closed",
]);

export type SignupMode = typeof SignupMode.Type;

export const SignupModel = Schema.Struct({
  name: Schema.String,
  email: Schema.String,
  password: Schema.String,
  revealed: Schema.Boolean,
  error: Schema.String,
});

export type SignupModel = typeof SignupModel.Type;

export const SignupMessage = UiSchema.TaggedEnum({
  UpdatedName: { value: Schema.String },
  UpdatedEmail: { value: Schema.String },
  UpdatedPassword: { value: Schema.String },
  ToggledPassword: {},
  PressedSubmit: {},
});

type SignupH = H<typeof SignupMessage.Type>;

const SignupProps = Schema.Struct({
  mode: SignupMode,
  timeOfDay: Schema.Literals(["morning", "day", "evening", "night"]),
});

export type SignupProps = typeof SignupProps.Type;

const SignupPageDef = Html.component({
  name: "AuthSignupPage",
  props: SignupProps,
  model: SignupModel,
  message: SignupMessage,
});

const SUBTITLES: Readonly<Record<SignupMode, string>> = {
  first_account: SIGNUP_COPY.firstAccountSubtitle,
  member: SIGNUP_COPY.memberSubtitle,
  closed: SIGNUP_COPY.closedSubtitle,
};

const registrationClosed = (h: SignupH) =>
  h.div
    .attr("role", "alert")
    .class(CLOSED_STACK)
    .children(
      h.div
        .class(CLOSED_NOTICE)
        .children(
          authIcon(h, "Alert01", { height: 17, className: "shrink-0" }),
          SIGNUP_COPY.closedNotice,
        ),
      h.a
        .attr("href", "/login")
        .class(PRIMARY_LINK)
        .children(SIGNUP_COPY.signInInstead),
    );

const form = (h: SignupH, model: SignupModel) =>
  h.form
    .class(FORM_STACK)
    .on("submit", SignupMessage.PressedSubmit(), { preventDefault: true })
    .children(
      textField(h, {
        id: "signup-name",
        label: SIGNUP_COPY.nameLabel,
        placeholder: SIGNUP_COPY.namePlaceholder,
        value: model.name,
        autoComplete: "name",
        onInput: (value) => SignupMessage.UpdatedName({ value }),
      }),
      textField(h, {
        id: "signup-email",
        label: SIGNUP_COPY.emailLabel,
        placeholder: SIGNUP_COPY.emailPlaceholder,
        value: model.email,
        type: "email",
        autoComplete: "email",
        required: true,
        onInput: (value) => SignupMessage.UpdatedEmail({ value }),
      }),
      secretField(h, {
        id: "signup-password",
        label: SIGNUP_COPY.passwordLabel,
        placeholder: "",
        value: model.password,
        autoComplete: "new-password",
        description: SIGNUP_COPY.passwordDescription,
        required: true,
        revealed: model.revealed,
        toggleClass: SECRET_TOGGLE,
        onToggle: SignupMessage.ToggledPassword(),
        onInput: (value) => SignupMessage.UpdatedPassword({ value }),
      }),
      model.error === "" ? undefined : formError(h, model.error),
      h.button
        .attr("type", "submit")
        .attr("data-react-aria-pressable", "true")
        .class(PRIMARY_BUTTON)
        .children(SIGNUP_COPY.submit),
    );

export const SignupPageNoDeps = SignupPageDef.make({
  init: () => ({
    name: "",
    email: "",
    password: "",
    revealed: false,
    error: "",
  }),

  update: {
    UpdatedName: ($, { value }) => $.evolve({ name: value }),
    UpdatedEmail: ($, { value }) => $.evolve({ email: value }),
    UpdatedPassword: ($, { value }) => $.evolve({ password: value }),
    ToggledPassword: ($) => $.evolve({ revealed: !$.model.revealed }),
    // The hook checks the password before it reaches the API: too short keeps
    // the message, long enough clears it and stops at the unwired signup call.
    PressedSubmit: ($) =>
      $.model.password.length < MIN_PASSWORD_LENGTH
        ? $.evolve({ error: PASSWORD_TOO_SHORT })
        : $.model.error === ""
          ? $.model
          : $.evolve({ error: "" }),
  },

  view: (h, model) => {
    const mode = h.props.mode;
    return authShell(h, {
      title: mode === "closed" ? SIGNUP_COPY.closedTitle : SIGNUP_COPY.title,
      subtitle: SUBTITLES[mode],
      timeOfDay: h.props.timeOfDay,
      children: (h) =>
        mode === "closed" ? registrationClosed(h) : form(h, model),
    });
  },
});

/** No queries or Commands: `localSignup` is React-only surface. */
export const SignupPage = SignupPageNoDeps;

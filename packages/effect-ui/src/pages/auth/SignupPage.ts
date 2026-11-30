import { Command, Component, UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Effect, Schema } from "effect";
import { Api, type ApiError, type ApiShape } from "../../services/Api";
import {
  CLOSED_NOTICE,
  CLOSED_STACK,
  FORM_STACK,
  MIN_PASSWORD_LENGTH,
  PASSWORD_TOO_SHORT,
  PRIMARY_LINK,
  SECRET_TOGGLE,
  SIGNUP_COPY,
} from "./authContent";
import {
  formError,
  primarySubmitButton,
  secretField,
  textField,
} from "./authFields";
import { authIcon } from "./authIcons";
import { authShell } from "./authShell";
import {
  AUTH_ERROR_CODES,
  localAuthFailure,
  SessionResponse,
} from "./authWire";

/**
 * `/signup` in local-auth mode, ported 1:1 from
 * `apps/web/src/features/auth/components/{SignupForm,RegistrationClosedNotice}.tsx`
 * and the `AuthShell` the route wraps them in.
 *
 * The route resolves `SignupMode` on the server (`first_account`, `member` or
 * `closed`) and passes it here, so the title, the subtitle and the closed
 * notice are the route's values, not this page's guesses. The invite token from
 * `?invite=` rides along in the body, as `authApi.localSignup` sends it.
 *
 * The form posts `name`, `email`, `password` and `invite` to
 * `POST /auth/signup`. A password shorter than `MIN_PASSWORD_LENGTH` raises
 * React's own message before any request; `registration_closed` repaints the
 * notice in place, `invite_invalid` paints React's invite copy, and any other
 * failure paints the envelope's message. Success sends the first account to
 * `/setup` and a member to `/c`, the endpoints React's `/redirect` resolves to.
 * `onCreated` and the setup-wizard embed are not ported.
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
  submitting: Schema.Boolean,
  registrationClosed: Schema.Boolean,
});

export type SignupModel = typeof SignupModel.Type;

export const SignupMessage = UiSchema.TaggedEnum({
  UpdatedName: { value: Schema.String },
  UpdatedEmail: { value: Schema.String },
  UpdatedPassword: { value: Schema.String },
  ToggledPassword: {},
  PressedSubmit: {},
  SucceededSignup: {},
  ClosedRegistration: {},
  InvalidInvite: {},
  FailedSignup: { message: Schema.String },
});

type SignupH = H<typeof SignupMessage.Type>;

const SignupProps = Schema.Struct({
  mode: SignupMode,
  /** `?invite=` from the route; `null` when the link carries none. */
  invite: Schema.NullOr(Schema.String),
  timeOfDay: Schema.Literals(["morning", "day", "evening", "night"]),
});

export type SignupProps = typeof SignupProps.Type;

export interface SignupArgs {
  readonly name: string;
  readonly email: string;
  readonly password: string;
  readonly invite: string | null;
  readonly redirectTo: "/setup" | "/c";
}

/**
 * `authApi.localSignup`'s request: the trimmed name and email, with `""` and a
 * missing invite both absent from the body. Success navigates to the route's
 * target, and the two 403 codes keep their own messages.
 */
export const requestLocalSignup = (
  api: ApiShape,
  { name, email, password, invite, redirectTo }: SignupArgs,
) =>
  api
    .request(
      "/auth/signup",
      {
        method: "POST",
        // The backend treats an empty and an absent name alike, so "" never
        // goes on the wire, as in `authApi.localSignup`.
        body: JSON.stringify({
          name: name.trim() === "" ? undefined : name.trim(),
          email,
          password,
          invite: invite ?? undefined,
        }),
      },
      SessionResponse,
    )
    .pipe(
      Effect.match({
        onSuccess: () => {
          if (typeof window !== "undefined") {
            window.location.assign(redirectTo);
          }
          return SignupMessage.SucceededSignup();
        },
        onFailure: (error: ApiError) => {
          const failure = localAuthFailure(error);
          if (failure.code === AUTH_ERROR_CODES.registrationClosed) {
            return SignupMessage.ClosedRegistration();
          }
          if (failure.code === AUTH_ERROR_CODES.inviteInvalid) {
            return SignupMessage.InvalidInvite();
          }
          return SignupMessage.FailedSignup({
            message: failure.message ?? SIGNUP_COPY.genericError,
          });
        },
      }),
    );

export class LocalSignup extends Command.Service<LocalSignup>()(
  "Auth/LocalSignup",
  {
    args: {
      name: Schema.String,
      email: Schema.String,
      password: Schema.String,
      invite: Schema.NullOr(Schema.String),
      redirectTo: Schema.Literals(["/setup", "/c"]),
    },
    success: SignupMessage,
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return (args: SignupArgs) => requestLocalSignup(api, args);
    }),
  );
}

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
        disabled: model.submitting,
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
        disabled: model.submitting,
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
        disabled: model.submitting,
        revealed: model.revealed,
        toggleClass: SECRET_TOGGLE,
        onToggle: SignupMessage.ToggledPassword(),
        onInput: (value) => SignupMessage.UpdatedPassword({ value }),
      }),
      model.error === "" ? undefined : formError(h, model.error),
      primarySubmitButton(h, {
        label: SIGNUP_COPY.submit,
        submitting: model.submitting,
      }),
    );

export const SignupPageNoDeps = SignupPageDef.make({
  init: () => ({
    name: "",
    email: "",
    password: "",
    revealed: false,
    error: "",
    submitting: false,
    registrationClosed: false,
  }),

  update: {
    UpdatedName: ($, { value }) => $.evolve({ name: value }),
    UpdatedEmail: ($, { value }) => $.evolve({ email: value }),
    UpdatedPassword: ($, { value }) => $.evolve({ password: value }),
    ToggledPassword: ($) => $.evolve({ revealed: !$.model.revealed }),
    // React's hook checks the password before it reaches the API and sends the
    // trimmed email; the browser's `required` blocks the empty-email case.
    PressedSubmit: ($) =>
      $.model.submitting || $.model.registrationClosed
        ? $.model
        : $.model.password.length < MIN_PASSWORD_LENGTH
          ? $.evolve({ error: PASSWORD_TOO_SHORT })
          : $.model.email.trim() === ""
            ? $.model
            : $.evolve({ submitting: true, error: "" }).run(
                LocalSignup.make({
                  name: $.model.name,
                  email: $.model.email.trim(),
                  password: $.model.password,
                  invite: $.props.invite,
                  redirectTo:
                    $.props.mode === "first_account" ? "/setup" : "/c",
                }),
              ),
    SucceededSignup: ($) => $.model,
    ClosedRegistration: ($) =>
      $.evolve({ submitting: false, registrationClosed: true, error: "" }),
    InvalidInvite: ($) =>
      $.evolve({ submitting: false, error: SIGNUP_COPY.inviteInvalid }),
    FailedSignup: ($, { message }) =>
      $.evolve({ submitting: false, error: message }),
  },

  view: (h, model) => {
    const mode = h.props.mode;
    const showsClosed = mode === "closed" || model.registrationClosed;
    return authShell(h, {
      title: mode === "closed" ? SIGNUP_COPY.closedTitle : SIGNUP_COPY.title,
      subtitle: SUBTITLES[mode],
      timeOfDay: h.props.timeOfDay,
      children: (h) => (showsClosed ? registrationClosed(h) : form(h, model)),
    });
  },
});

export const SignupPage = SignupPageNoDeps.pipe(
  Component.provide([LocalSignup.layer]),
);

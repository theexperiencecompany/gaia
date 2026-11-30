import { Command, Component, Mount, UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Effect, Queue, Schema, Stream } from "effect";
import { Api, type ApiError, type ApiShape } from "../../services/Api";
import {
  FORGOT_BUTTON,
  FORGOT_ROW,
  FORM_STACK,
  LOGIN_COPY,
  MODAL_BACKDROP,
  MODAL_BASE,
  MODAL_BODY,
  MODAL_CLOSE,
  MODAL_HEADER,
  MODAL_WRAPPER,
  RESET_BODY,
  RESET_CODE,
  RESET_CODE_ROW,
  RESET_COPY_BUTTON,
  RESET_FOOTNOTE,
  SECRET_TOGGLE,
  SIGNUP_LINK,
} from "./authContent";
import {
  formError,
  primarySubmitButton,
  secretField,
  textField,
} from "./authFields";
import { authIcon, closeIcon } from "./authIcons";
import { authShell } from "./authShell";
import { loginErrorMessage, SessionResponse } from "./authWire";

/**
 * `/login` in local-auth mode, ported 1:1 from
 * `apps/web/src/features/auth/components/LoginForm.tsx` and the `AuthShell`
 * the route wraps it in. The hosted route paints `RedirectLoader` instead and
 * never mounts this page.
 *
 * The form posts `email` and `password` to `POST /auth/login`, the endpoint
 * behind `authApi.localLogin`, and the API's session cookie lands like it does
 * in React. A 401 paints "Invalid email or password." and anything else paints
 * React's generic copy. Success does a full load of `/c`; React pushes
 * `/redirect` (which can also open the setup wizard for an admin who still owes
 * it) and its `safeReturnUrl` is not threaded through this branch.
 *
 * "Forgot password?" opens the same reset-help modal, with a working close
 * button, backdrop, Escape and clipboard copy. React's focus trap and body
 * scroll lock are not ported; the modal paints in the page instead of a portal,
 * and its copied check stays until the modal closes rather than resetting
 * after two seconds.
 */

export const LoginModel = Schema.Struct({
  email: Schema.String,
  password: Schema.String,
  revealed: Schema.Boolean,
  error: Schema.String,
  submitting: Schema.Boolean,
  resetHelpOpen: Schema.Boolean,
  copied: Schema.Boolean,
});

export type LoginModel = typeof LoginModel.Type;

export const LoginMessage = UiSchema.TaggedEnum({
  UpdatedEmail: { value: Schema.String },
  UpdatedPassword: { value: Schema.String },
  ToggledPassword: {},
  PressedSubmit: {},
  SucceededLogin: {},
  FailedLogin: { message: Schema.String },
  PressedResetHelp: {},
  ClosedResetHelp: {},
  PressedCopyReset: {},
  CopiedReset: {},
  CopyResetFailed: {},
});

type LoginH = H<typeof LoginMessage.Type>;

export interface LoginArgs {
  readonly email: string;
  readonly password: string;
}

/**
 * `authApi.localLogin`'s request and its two outcomes: the session cookie is
 * set by the response, the page navigates to `/c`, and React's 401 copy is the
 * only failure the form names differently from the generic one.
 */
export const requestLocalLogin = (
  api: ApiShape,
  { email, password }: LoginArgs,
) =>
  api
    .request(
      "/auth/login",
      {
        method: "POST",
        body: JSON.stringify({ email, password }),
      },
      SessionResponse,
    )
    .pipe(
      Effect.match({
        onSuccess: () => {
          // The session cookie is set; React's `/redirect` handler ends
          // at `/c` too. A full load drops the signed-out shell.
          if (typeof window !== "undefined") {
            window.location.assign("/c");
          }
          return LoginMessage.SucceededLogin();
        },
        onFailure: (error: ApiError) =>
          LoginMessage.FailedLogin({
            message: loginErrorMessage(error),
          }),
      }),
    );

export class LocalLogin extends Command.Service<LocalLogin>()(
  "Auth/LocalLogin",
  {
    args: { email: Schema.String, password: Schema.String },
    success: LoginMessage,
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return (args: LoginArgs) => requestLocalLogin(api, args);
    }),
  );
}

/**
 * React's `copyText`: the Clipboard API on a secure origin, then the legacy
 * selection copy for a plain-http self-host address, where `navigator.clipboard`
 * does not exist. A refusal leaves the button showing Copy.
 */
const copyResetCommand = async (): Promise<void> => {
  const text = LOGIN_COPY.resetCommand;
  if (typeof navigator !== "undefined" && navigator.clipboard !== undefined) {
    try {
      await navigator.clipboard.writeText(text);
      return;
    } catch {
      // Permission denied: the selection path is still worth a try.
    }
  }

  const selection =
    typeof document === "undefined" ? null : document.getSelection();
  if (selection === null) throw new Error("The browser refused to copy");

  const previousRanges = Array.from({ length: selection.rangeCount }, (_, i) =>
    selection.getRangeAt(i),
  );
  const holder = document.createElement("span");
  holder.textContent = text;
  Object.assign(holder.style, {
    position: "fixed",
    top: "0",
    opacity: "0",
    whiteSpace: "pre",
    userSelect: "text",
  });
  document.body.append(holder);
  const range = document.createRange();
  range.selectNodeContents(holder);
  selection.removeAllRanges();
  selection.addRange(range);
  try {
    if (!document.execCommand("copy")) {
      throw new Error("The browser refused to copy");
    }
  } finally {
    selection.removeAllRanges();
    for (const previous of previousRanges) selection.addRange(previous);
    holder.remove();
  }
};

/** `CopyButton`'s clipboard action; a rejected write leaves the icon alone. */
export class CopyResetCommand extends Command.Service<CopyResetCommand>()(
  "Auth/CopyResetCommand",
  { success: LoginMessage },
) {
  static readonly layer = this.toLayer(() =>
    Effect.tryPromise({
      try: copyResetCommand,
      catch: () => undefined,
    }).pipe(
      Effect.match({
        onSuccess: () => LoginMessage.CopiedReset(),
        onFailure: () => LoginMessage.CopyResetFailed(),
      }),
    ),
  );
}

/** HeroUI Modal's Escape close, the same way the mail reader listens. */
export const WatchResetEscape = Mount.makeStream(
  "Auth/WatchResetEscape",
  {},
  () => {
    if (typeof document === "undefined") return Stream.empty;

    return Stream.callback<boolean>((queue) => {
      const onKeyDown = (event: KeyboardEvent) => {
        if (event.key === "Escape") Queue.offerUnsafe(queue, true);
      };

      return Effect.acquireRelease(
        Effect.sync(() => document.addEventListener("keydown", onKeyDown)),
        () =>
          Effect.sync(() => document.removeEventListener("keydown", onKeyDown)),
      );
    });
  },
);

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

const resetHelp = (h: LoginH, model: LoginModel) =>
  h.div.attr("tabindex", "-1").children(
    h.div
      .attr("aria-hidden", "true")
      .class(MODAL_BACKDROP)
      .on("click", LoginMessage.ClosedResetHelp()),
    h.div
      .attr("data-slot", "wrapper")
      .class(MODAL_WRAPPER)
      .style({ "--visual-viewport-height": "100vh" })
      .children(
        h.section
          .attr("role", "dialog")
          .attr("tabindex", "-1")
          .attr("aria-modal", "true")
          .attr("aria-labelledby", "reset-help-title")
          .attr("aria-describedby", "reset-help-body")
          .attr("data-open", "true")
          .attr("data-dismissable", "true")
          .attr("data-placement", "right")
          .class(MODAL_BASE)
          .onMount(
            WatchResetEscape().pipe(
              Mount.map(() => LoginMessage.ClosedResetHelp()),
            ),
          )
          .children(
            h.button
              .attr("type", "button")
              .attr("aria-label", "Close")
              .attr("data-react-aria-pressable", "true")
              .class(MODAL_CLOSE)
              .on("click", LoginMessage.ClosedResetHelp())
              .children(closeIcon(h)),
            h.header
              .attr("id", "reset-help-title")
              .class(MODAL_HEADER)
              .children(LOGIN_COPY.resetTitle),
            h.div
              .attr("id", "reset-help-body")
              .class(MODAL_BODY)
              .children(
                h.p.class(RESET_BODY).children(LOGIN_COPY.resetBody),
                h.div.class(RESET_CODE_ROW).children(
                  h.pre.class(RESET_CODE).children(LOGIN_COPY.resetCommand),
                  h.button
                    .attr("type", "button")
                    .attr("data-react-aria-pressable", "true")
                    .attr(
                      "aria-label",
                      model.copied ? "Copied" : "Copy to clipboard",
                    )
                    .class(RESET_COPY_BUTTON)
                    .on("click", LoginMessage.PressedCopyReset())
                    .children(
                      authIcon(
                        h,
                        model.copied ? "CheckmarkCircle02" : "Copy01",
                        { size: 24, className: "h-4 w-4" },
                      ),
                    ),
                ),
                h.p.class(RESET_FOOTNOTE).children(LOGIN_COPY.resetFootnote),
              ),
          ),
      ),
  );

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
        disabled: model.submitting,
        onInput: (value) => LoginMessage.UpdatedEmail({ value }),
      }),
      secretField(h, {
        id: "login-password",
        label: LOGIN_COPY.passwordLabel,
        placeholder: "",
        value: model.password,
        autoComplete: "current-password",
        required: true,
        disabled: model.submitting,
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
          .on("click", LoginMessage.PressedResetHelp())
          .children(
            LOGIN_COPY.forgot,
            authIcon(h, "ArrowRight02", {
              size: 14,
              ariaHidden: true,
            }),
          ),
      ),
      model.error === "" ? undefined : formError(h, model.error),
      primarySubmitButton(h, {
        label: LOGIN_COPY.submit,
        submitting: model.submitting,
      }),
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
    submitting: false,
    resetHelpOpen: false,
    copied: false,
  }),

  update: {
    UpdatedEmail: ($, { value }) => $.evolve({ email: value }),
    UpdatedPassword: ($, { value }) => $.evolve({ password: value }),
    ToggledPassword: ($) => $.evolve({ revealed: !$.model.revealed }),
    // React returns early while submitting and on an empty trimmed email or
    // password; the browser's `required` already blocks the empty case there.
    PressedSubmit: ($) =>
      $.model.submitting
        ? $.model
        : $.model.email.trim() === "" || $.model.password === ""
          ? $.model
          : $.evolve({ submitting: true, error: "" }).run(
              LocalLogin.make({
                email: $.model.email.trim(),
                password: $.model.password,
              }),
            ),
    SucceededLogin: ($) => $.model,
    FailedLogin: ($, { message }) =>
      $.evolve({ submitting: false, error: message }),
    PressedResetHelp: ($) => $.evolve({ resetHelpOpen: true }),
    ClosedResetHelp: ($) => $.evolve({ resetHelpOpen: false, copied: false }),
    PressedCopyReset: ($) =>
      $.model.copied ? $.model : $.run(CopyResetCommand.make()),
    CopiedReset: ($) => $.evolve({ copied: true }),
    CopyResetFailed: ($) => $.model,
  },

  view: (h, model) => {
    const shell = authShell(h, {
      title: LOGIN_COPY.title,
      subtitle: LOGIN_COPY.subtitle,
      timeOfDay: h.props.timeOfDay,
      children: (h) => form(h, model),
    });

    return model.resetHelpOpen
      ? h.div.children(shell, resetHelp(h, model))
      : shell;
  },
});

export const LoginPage = LoginPageNoDeps.pipe(
  Component.provide([LocalLogin.layer, CopyResetCommand.layer]),
);

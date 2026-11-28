import { UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";
import {
  AUTH_IMAGES,
  DESKTOP_CARD,
  DESKTOP_COLUMN,
  DESKTOP_COPY,
  DESKTOP_FOOTER,
  DESKTOP_IMAGE,
  DESKTOP_IMAGE_ROW,
  DESKTOP_PAGE,
  DESKTOP_SPINNER_ROW,
  DESKTOP_SUBTITLE,
  DESKTOP_TITLE,
  DESKTOP_TOGGLE_ROW,
  PRIMARY_BUTTON,
  RAISED_DESKTOP_BUTTON,
  RAISED_STYLE,
  SERVER_FORM,
  SERVER_FORM_STACK,
  USE_OWN_SERVER_BUTTON,
} from "./authContent";
import { formError, spinner, textField } from "./authFields";
import { arrowUpRightIcon } from "./authIcons";

/**
 * `/desktop-login`, ported 1:1 from
 * `apps/web/src/app/[locale]/(landing)/desktop-login/desktop-login-client.tsx`
 * and `self-host-server-form.tsx`.
 *
 * What paints here is the settled resting screen: the dock banner, the card,
 * the "Open Login in Browser" action and the "Use my own server" toggle, in
 * either the GAIA Cloud or the self-hosted variant. The React client owns
 * behaviour this preview cannot reach:
 *
 * - the 1s `router.replace("/login")` when the page is not inside Electron,
 * - `openExternal` to the WorkOS desktop URL and the opened/waiting/error
 *   panels that follow it,
 * - the persisted-session probe, `signalReady` and the redirects to `/c` and
 *   `/login`,
 * - `getDesktopSettings().selfHostOrigin`, so the form-with-current-origin
 *   variant is not painted; the toggle's form is the one with no origin,
 *   where `unreachable` is always false,
 * - `connectSelfHostServer` and `switchToGaiaCloud`, so both submits are
 *   painted and disabled only by the browser's `required` rule.
 */

const ServerFormReason = Schema.Literals(["choose", "unreachable"]);

export const DesktopLoginModel = Schema.Struct({
  showServerForm: Schema.Boolean,
  address: Schema.String,
  error: Schema.String,
});

export type DesktopLoginModel = typeof DesktopLoginModel.Type;

export const DesktopLoginMessage = UiSchema.TaggedEnum({
  PressedUseOwnServer: {},
  UpdatedAddress: { value: Schema.String },
  PressedConnect: {},
});

type DesktopH = H<typeof DesktopLoginMessage.Type>;

const DesktopLoginProps = Schema.Struct({
  /** `resolveInstanceAuthMode() === "local"`, resolved by the route. */
  isSelfHosted: Schema.Boolean,
  /** The desktop app's `reason` param, or null for a normal launch. */
  serverFormReason: Schema.NullOr(ServerFormReason),
});

export type DesktopLoginProps = typeof DesktopLoginProps.Type;

const DesktopLoginPageDef = Html.component({
  name: "AuthDesktopLoginPage",
  props: DesktopLoginProps,
  model: DesktopLoginModel,
  message: DesktopLoginMessage,
});

const serverForm = (h: DesktopH, model: DesktopLoginModel) =>
  h.div.class(SERVER_FORM_STACK).children(
    h.form
      .class(SERVER_FORM)
      .on("submit", DesktopLoginMessage.PressedConnect(), {
        preventDefault: true,
      })
      .children(
        textField(h, {
          id: "desktop-server-address",
          label: DESKTOP_COPY.serverAddressLabel,
          placeholder: DESKTOP_COPY.serverAddressPlaceholder,
          description: DESKTOP_COPY.serverAddressDescription,
          value: model.address,
          autoComplete: "url",
          required: true,
          variant: "flat",
          onInput: (value) => DesktopLoginMessage.UpdatedAddress({ value }),
        }),
        model.error === "" ? undefined : formError(h, model.error),
        h.button
          .attr("type", "submit")
          .attr("data-react-aria-pressable", "true")
          .class(PRIMARY_BUTTON)
          .children(DESKTOP_COPY.connect),
      ),
  );

const card = (h: DesktopH, model: DesktopLoginModel, isSelfHosted: boolean) =>
  h.div
    .class(DESKTOP_CARD)
    .children(
      h.div
        .class(DESKTOP_IMAGE_ROW)
        .children(
          h.img
            .attr("src", AUTH_IMAGES.desktopDock)
            .attr("alt", "GAIA")
            .attr("width", "700")
            .attr("height", "100")
            .attr("loading", "eager")
            .attr("fetchpriority", "high")
            .class(DESKTOP_IMAGE),
        ),
      h.h1.class(DESKTOP_TITLE).children(DESKTOP_COPY.heading),
      h.p.class(DESKTOP_SUBTITLE).children(DESKTOP_COPY.subtitle),
      isSelfHosted
        ? h.div.class(DESKTOP_SPINNER_ROW).children(spinner(h))
        : h.button
            .style(RAISED_STYLE)
            .class(RAISED_DESKTOP_BUTTON)
            .children(arrowUpRightIcon(h, "h-5 w-5"), DESKTOP_COPY.openLogin),
      isSelfHosted
        ? undefined
        : h.div
            .class(DESKTOP_TOGGLE_ROW)
            .children(
              model.showServerForm
                ? serverForm(h, model)
                : h.button
                    .attr("type", "button")
                    .attr("data-react-aria-pressable", "true")
                    .class(USE_OWN_SERVER_BUTTON)
                    .on("click", DesktopLoginMessage.PressedUseOwnServer())
                    .children(DESKTOP_COPY.useOwnServer),
            ),
    );

export const DesktopLoginPageNoDeps = DesktopLoginPageDef.make({
  init: ($) => ({
    showServerForm: $.props.serverFormReason !== null,
    address: "",
    error: "",
  }),

  update: {
    PressedUseOwnServer: ($) => $.evolve({ showServerForm: true }),
    UpdatedAddress: ($, { value }) => $.evolve({ address: value }),
    // `connectSelfHostServer` is the Electron bridge; the browser's `required`
    // rule is the only check this preview keeps.
    PressedConnect: ($) => $.model,
  },

  view: (h, model) =>
    h.div
      .class(DESKTOP_PAGE)
      .children(
        h.div
          .class(DESKTOP_COLUMN)
          .children(
            card(h, model, h.props.isSelfHosted),
            h.p.class(DESKTOP_FOOTER).children(DESKTOP_COPY.footer),
          ),
      ),
});

/** No queries or Commands: the desktop bridge is React-only surface. */
export const DesktopLoginPage = DesktopLoginPageNoDeps;

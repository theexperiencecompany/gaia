import { UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import { Schema } from "effect";
import { RAISED_BUTTON, RAISED_STYLE } from "../auth/authContent";
import { authIcon } from "../auth/authIcons";

/**
 * `/connect`, ported 1:1 from `apps/web/src/app/connect/page.tsx`.
 *
 * The page is a plain server-rendered form: the code arrives in the connect
 * cookie, the route passes it here, and the browser POSTs it to the API's
 * `integrations/connect-link` endpoint. Nothing here is a client flow, so the
 * form keeps its real `method`, `action` and hidden code, and only the paint is
 * ported.
 */

const ConnectModel = Schema.Struct({});

export type ConnectModel = typeof ConnectModel.Type;

export const ConnectMessage = UiSchema.TaggedEnum({
  NothingChanged: {},
});

const ConnectProps = Schema.Struct({
  /** `NEXT_PUBLIC_API_BASE_URL`'s connect-link endpoint. */
  action: Schema.String,
  /** The cookie's code, or "" when the link already expired. */
  code: Schema.String,
  /** The expired-link copy, from the route's constants module. */
  invalidLinkMessage: Schema.String,
});

export type ConnectProps = typeof ConnectProps.Type;

const ConnectPageDef = Html.component({
  name: "ConnectPage",
  props: ConnectProps,
  model: ConnectModel,
  message: ConnectMessage,
});

export const ConnectPageNoDeps = ConnectPageDef.make({
  init: () => ({}),

  update: {
    NothingChanged: ($) => $.model,
  },

  view: (h) =>
    h.div
      .class("flex min-h-screen items-center justify-center bg-black p-4")
      .children(
        h.div
          .class("w-full max-w-md rounded-3xl bg-zinc-900 p-8 text-center")
          .children(
            authIcon(h, "Connect", {
              className: "mx-auto mb-5 h-12 w-12 text-primary",
            }),
            h.h1
              .class("mb-2 text-xl font-semibold text-white")
              .children("Connect your integration"),
            h.props.code === ""
              ? h.p
                  .class("text-sm text-zinc-400")
                  .children(h.props.invalidLinkMessage)
              : h.form
                  .attr("method", "post")
                  .attr("action", h.props.action)
                  .children(
                    h.input
                      .attr("type", "hidden")
                      .attr("name", "code")
                      .attr("value", h.props.code),
                    h.p
                      .class("mb-6 text-sm text-zinc-400")
                      .children(
                        "GAIA sent you this link to connect an account. It works once and expires an hour after it was sent.",
                      ),
                    h.button
                      .attr("type", "submit")
                      .style(RAISED_STYLE)
                      .class(RAISED_BUTTON)
                      .children("Continue"),
                  ),
          ),
      ),
});

/** No queries or Commands: the form submits to the API in the browser. */
export const ConnectPage = ConnectPageNoDeps;

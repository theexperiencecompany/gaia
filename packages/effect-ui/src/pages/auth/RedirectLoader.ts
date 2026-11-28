import { UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import { Schema } from "effect";
import {
  AUTH_IMAGES,
  REDIRECT_BACKDROP,
  REDIRECT_COPY,
  REDIRECT_LABEL,
  REDIRECT_PAGE,
  REDIRECT_SPINNER,
} from "./authContent";
import { heroImage } from "./authShell";

/**
 * `apps/web/src/components/shared/RedirectLoader.tsx`, the tree `/login` and
 * `/signup` paint on a hosted instance before sending the visitor to WorkOS.
 *
 * The React component's only job is `router.replace(oauthUrl)` from an effect;
 * this preview paints the settled screen and does not navigate, because the
 * destination is the WorkOS flow this port leaves in React.
 */

const RedirectModel = Schema.Struct({});

export type RedirectModel = typeof RedirectModel.Type;

export const RedirectMessage = UiSchema.TaggedEnum({
  NothingChanged: {},
});

const RedirectProps = Schema.Struct({
  timeOfDay: Schema.Literals(["morning", "day", "evening", "night"]),
});

export type RedirectProps = typeof RedirectProps.Type;

const RedirectPageDef = Html.component({
  name: "AuthRedirectLoader",
  props: RedirectProps,
  model: RedirectModel,
  message: RedirectMessage,
});

export const RedirectLoaderNoDeps = RedirectPageDef.make({
  init: () => ({}),

  update: {
    NothingChanged: ($) => $.model,
  },

  view: (h) =>
    h.div
      .class("h-screen")
      .children(
        h.div
          .class(REDIRECT_PAGE)
          .children(
            h.div
              .class(REDIRECT_BACKDROP)
              .children(heroImage(h, h.props.timeOfDay)),
            h.div
              .class(REDIRECT_SPINNER)
              .children(
                h.img
                  .attr("src", AUTH_IMAGES.logo)
                  .attr("alt", "GAIA")
                  .attr("width", "80")
                  .attr("height", "80")
                  .attr("loading", "eager")
                  .attr("fetchpriority", "high"),
              ),
            h.div.class(REDIRECT_LABEL).children(REDIRECT_COPY.label),
          ),
      ),
});

/** No queries or Commands: the redirect itself is React-only surface. */
export const RedirectLoader = RedirectLoaderNoDeps;

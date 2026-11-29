import { UiSchema, type View } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";
import type { FeatureGlyphPath } from "../marketing/featuresIcons";
import { UTILITY_GLYPHS } from "./utilityIcons";

/**
 * `/auth/link-platform`, ported 1:1 from the page's `client.tsx`, `LinkCard.tsx`
 * and `LinkPlatformStates.tsx`.
 *
 * The two resting trees are the invalid-link card and the connect card; both
 * are pure props. `?platform=` and `?token=` are read by the route, which
 * resolves the bot platform's label and icon and hands them over. The
 * authenticated redirect, the link-token enrichment call, the POST to
 * `/platform-links/{platform}`, its error copy and the confetti stay React:
 * this preview paints the ready card without wiring the button.
 */

// ---------------------------------------------------------------------------
// Props and model
// ---------------------------------------------------------------------------

const LinkPlatformProps = Schema.Struct({
  /** `BOT_PLATFORM_LABELS[platform]`, or null when the platform is unknown. */
  platformName: Schema.NullOr(Schema.String),
  /** `BOT_PLATFORM_ICONS[platform]`, or null when the platform is unknown. */
  iconSrc: Schema.NullOr(Schema.String),
  /** Whether the URL carried a token at all. */
  hasToken: Schema.Boolean,
});

export type LinkPlatformProps = typeof LinkPlatformProps.Type;

const LinkPlatformModel = Schema.Struct({
  linked: Schema.Boolean,
});

export type LinkPlatformModel = typeof LinkPlatformModel.Type;

export const LinkPlatformMessage = UiSchema.TaggedEnum({
  PressedLink: {},
  Linked: {},
  NothingChanged: {},
});

// ---------------------------------------------------------------------------
// Classes
// ---------------------------------------------------------------------------

const CARD_OUTER = "flex h-full items-center justify-center p-4";
const CARD = "w-full max-w-md rounded-3xl bg-zinc-900 p-8 text-center";
const INVALID_COPY = "text-zinc-400";
const INVALID_COMMAND = "font-mono text-zinc-300";

const ICON = "mx-auto mb-5 h-16 w-16";
const TITLE = "mb-2 text-xl font-semibold text-white";
const COPY = "mb-6 text-sm text-zinc-400";

// `RaisedButton` with `color="#00bbff"`, `size="lg"` and
// `className="w-full font-medium"`.
const BUTTON =
  "inline-flex items-center justify-center overflow-hidden dark:bg-zinc-500 dark:text-white whitespace-nowrap text-sm font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 relative bg-primary text-primary-foreground border border-primary/50 shadow-md before:absolute before:inset-0 before:border-t before:border-white/40 before:bg-gradient-to-b before:to-transparent cursor-pointer transition-transform duration-200 active:scale-[0.96] subpixel-antialiased h-11 rounded-lg px-8 before:rounded-lg w-full gap-3 hover:bg-[color:var(--hover-bg)] before:border-[color:var(--border)] before:from-[color:var(--gradient)] hover:opacity-80";
const BUTTON_STYLE = {
  backgroundColor: "#00bbff",
  color: "#000000",
  borderColor: "rgba(0, 187, 255, 0.5)",
  "--hover-bg": "rgba(0, 187, 255, 0.9)",
  "--border": "rgba(255, 255, 255, 0.6)",
  "--gradient": "rgba(255, 255, 255, 0.3)",
  "--shadow-color": "rgba(0, 187, 255, 0.2)",
  boxShadow: "0 4px 5px 0px var(--shadow-color)",
  transition: "all 0.2s ease-in-out",
} as const;

const SUCCESS_ICON_CIRCLE =
  "mx-auto mb-5 flex h-16 w-16 items-center justify-center rounded-full bg-success/15";
const SUCCESS_ICON = "h-9 w-9 text-success";

// ---------------------------------------------------------------------------
// Icons
// ---------------------------------------------------------------------------

const glyph = <M>(h: H<M>, name: string, size: number, className?: string) => {
  const paths: readonly FeatureGlyphPath[] = UTILITY_GLYPHS[name] ?? [];
  const base = h.svg
    .attr("xmlns", "http://www.w3.org/2000/svg")
    .attr("width", String(size))
    .attr("height", String(size))
    .attr("viewBox", "0 0 24 24")
    .attr("fill", "currentColor")
    .attr("stroke", "none")
    .attr("stroke-width", "0")
    .attr("stroke-linecap", "round")
    .attr("stroke-linejoin", "round");
  const svg = className === undefined ? base : base.class(className);

  return svg.children(
    paths.map((path, index) => {
      const element = h.path
        .key(String(index))
        .attr("d", path.d)
        .attr("fill", "currentColor");
      return path.fillRule === undefined
        ? element
        : element.attr("fill-rule", path.fillRule);
    }),
  );
};

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

const LinkCard = <M>(h: H<M>, children: readonly View.Input<M, never>[]) =>
  h.div.class(CARD_OUTER).children(h.div.class(CARD).children(...children));

const InvalidLinkCard = <M>(h: H<M>) =>
  LinkCard(h, [
    h.p
      .class(INVALID_COPY)
      .children(
        "Invalid or expired link. Request a new one from your bot with ",
        h.span.class(INVALID_COMMAND).children("/auth"),
        ".",
      ),
  ]);

const ConnectedCard = <M>(h: H<M>, platformName: string) =>
  LinkCard(h, [
    h.div
      .class(SUCCESS_ICON_CIRCLE)
      .children(glyph(h, "CheckmarkCircle02Icon", 24, SUCCESS_ICON)),
    h.h2.class(TITLE).children("You're connected!"),
    h.p
      .class("text-sm text-zinc-400")
      .children(
        `Your ${platformName} account is linked. Head back to ${platformName} and say hi \u2014 GAIA's ready when you are.`,
      ),
  ]);

const ReadyCard = <M>(
  h: H<M>,
  platformName: string,
  iconSrc: string,
  press: () => M,
) =>
  LinkCard(h, [
    h.img
      .attr("src", iconSrc)
      .attr("alt", `${platformName} icon`)
      .attr("width", "64")
      .attr("height", "64")
      .class(ICON),
    h.h2.class(TITLE).children(`Connect ${platformName} to GAIA`),
    h.p
      .class(COPY)
      .children(
        `Chat with GAIA, your personal AI assistant, right inside ${platformName}. Fully synced with your account.`,
      ),
    h.button
      .attr("type", "button")
      .attr("data-react-aria-pressable", "true")
      .style(BUTTON_STYLE)
      .class(BUTTON)
      .on("click", press())
      .children(
        glyph(h, "Link01Icon", 24, "h-5 w-5"),
        `Connect ${platformName}`,
      ),
  ]);

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const LinkPlatformPageDef = Html.component({
  name: "LinkPlatformPage",
  props: LinkPlatformProps,
  model: LinkPlatformModel,
  message: LinkPlatformMessage,
});

export const LinkPlatformPageNoDeps = LinkPlatformPageDef.make({
  init: () => ({ linked: false }),

  update: {
    PressedLink: ($) => $.model,
    Linked: ($) => $.evolve({ linked: true }),
    NothingChanged: ($) => $.model,
  },

  view: (h, model) => {
    if (
      h.props.platformName === null ||
      h.props.iconSrc === null ||
      !h.props.hasToken
    ) {
      return InvalidLinkCard(h);
    }

    if (model.linked) {
      return ConnectedCard(h, h.props.platformName);
    }

    return ReadyCard(h, h.props.platformName, h.props.iconSrc, () =>
      LinkPlatformMessage.PressedLink(),
    );
  },
});

export const LinkPlatformPage = LinkPlatformPageNoDeps;

import { Component, Query, UiSchema, type View } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Effect, Schema } from "effect";
import { AsyncResult } from "effect/reactivity";
import { Api, ApiError } from "../../services/Api";
import { authIcon } from "../auth/authIcons";
import { type HoloCardData, holoCard } from "./holoCard";

/**
 * `/profile/[id]`, ported 1:1 from
 * `apps/web/src/app/[locale]/(landing)/profile/[id]/page.tsx` and the
 * `HoloCard` it renders.
 *
 * The page asks one question — `GET /user/holo-card/{card_id}` — and paints
 * three trees: HeroUI's skeleton while the read is in flight, "Card not found"
 * once it fails, and the card plus the share button once it lands. `name` and
 * `member_since` are optional in the response and become "" or the same
 * fallbacks the React page applies.
 *
 * The share button is painted, not wired: `copyWithFeedback` and the success
 * toast are React surface here, and its HeroUI tooltip ("Share profile") only
 * paints while open. `document.title` is set by the React page's effect; this
 * port leaves the route's `<title>` to Next.
 */

export const PublicHoloCard = Schema.Struct({
  account_number: Schema.Number,
  house: Schema.optionalKey(Schema.NullOr(Schema.String)),
  member_since: Schema.String,
  name: Schema.optionalKey(Schema.NullOr(Schema.String)),
  overlay_color: Schema.optionalKey(Schema.String),
  overlay_opacity: Schema.optionalKey(Schema.Number),
  personality_phrase: Schema.optionalKey(Schema.NullOr(Schema.String)),
  user_bio: Schema.optionalKey(Schema.NullOr(Schema.String)),
});

export type PublicHoloCard = typeof PublicHoloCard.Type;

/** GET /user/holo-card/{card_id}; the public card, no session required. */
export class GetPublicHoloCard extends Query.Service<GetPublicHoloCard>()(
  "Profile/GetPublicHoloCard",
  {
    args: { cardId: Schema.String },
    success: PublicHoloCard,
    error: ApiError,
    staleTime: "60 seconds",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return (args: { readonly cardId: string }) =>
        api.request(
          `/user/holo-card/${encodeURIComponent(args.cardId)}`,
          { method: "GET" },
          PublicHoloCard,
        );
    }),
  );
}

export const ProfileModel = Schema.Struct({
  flipped: Schema.Boolean,
});

export type ProfileModel = typeof ProfileModel.Type;

export const ProfileMessage = UiSchema.TaggedEnum({
  PressedCard: {},
});

type ProfileH = H<typeof ProfileMessage.Type>;

type ProfileContent = View.Input<typeof ProfileMessage.Type, never>;

const ProfileProps = Schema.Struct({
  cardId: Schema.String,
});

export type ProfileProps = typeof ProfileProps.Type;

const SKELETON =
  "group relative overflow-hidden bg-content3 dark:bg-content2 pointer-events-none before:opacity-100 before:absolute before:inset-0 before:-translate-x-full before:border-t before:border-content4/30 before:bg-gradient-to-r before:from-transparent before:via-content4 dark:before:via-default-700/10 before:to-transparent after:opacity-100 after:absolute after:inset-0 after:-z-10 after:bg-content3 dark:after:bg-content2 data-[loaded=true]:pointer-events-auto data-[loaded=true]:overflow-visible data-[loaded=true]:!bg-transparent data-[loaded=true]:before:opacity-0 data-[loaded=true]:before:-z-10 data-[loaded=true]:before:animate-none data-[loaded=true]:after:opacity-0 before:animate-shimmer transition-background !duration-300 h-[500px] w-[350px] rounded-2xl";
const SKELETON_CONTENT =
  "opacity-0 group-data-[loaded=true]:opacity-100 transition-opacity motion-reduce:transition-none !duration-300";

/** `button({ variant: "flat", size: "sm", isIconOnly: true })`. */
const SHARE_BUTTON =
  "z-0 group relative inline-flex items-center justify-center box-border appearance-none select-none whitespace-nowrap font-normal subpixel-antialiased overflow-hidden tap-highlight-transparent transform-gpu data-[pressed=true]:scale-[0.97] cursor-pointer outline-solid outline-transparent data-[focus-visible=true]:z-10 data-[focus-visible=true]:outline-2 data-[focus-visible=true]:outline-focus data-[focus-visible=true]:outline-offset-2 text-tiny gap-2 rounded-small px-0 !gap-0 transition-transform-colors-opacity motion-reduce:transition-none bg-default/40 text-default-700 min-w-8 w-8 h-8 data-[hover=true]:opacity-hover";

const skeleton = (h: ProfileH) =>
  h.div.class(SKELETON).children(h.div.class(SKELETON_CONTENT));

const cardNotFound = (h: ProfileH) =>
  h.div
    .class("text-center text-zinc-400")
    .children(h.p.children("Card not found"));

/** The display record the React page hands `HoloCard`. */
const displayData = (card: PublicHoloCard): HoloCardData => ({
  house: card.house ?? "",
  name: card.name ?? "",
  personalityPhrase: card.personality_phrase ?? "",
  userBio: card.user_bio ?? "",
  accountNumber: `#${card.account_number}`,
  memberSince: card.member_since,
  overlayColor: card.overlay_color || "rgba(0,0,0,0)",
  overlayOpacity: card.overlay_opacity || 40,
});

/** The page's centered column: the card and the share action, or one notice. */
const centered = (h: ProfileH, content: ProfileContent) =>
  h.div.class("flex flex-col items-center gap-8").children(content);

const loaded = (h: ProfileH, model: ProfileModel, card: PublicHoloCard) =>
  centered(h, [
    holoCard(h, {
      data: displayData(card),
      height: 600,
      width: 400,
      flipped: model.flipped,
      onPress: ProfileMessage.PressedCard(),
    }),
    h.button
      .attr("type", "button")
      .attr("data-react-aria-pressable", "true")
      .class(SHARE_BUTTON)
      .children(authIcon(h, "Share08", { size: 18 })),
  ]);

const title = (card: PublicHoloCard | undefined) =>
  card?.name ? `${card.name} - GAIA Profile` : "GAIA Profile";

/** The route's black page box and its screen-reader-only heading. */
const frame = (h: ProfileH, heading: string, body: ProfileContent) =>
  h.div
    .class("flex min-h-screen flex-col items-center justify-center bg-black")
    .children(h.h1.class("sr-only").children(heading), body);

const ProfilePageDef = Html.component({
  name: "ProfilePage",
  props: ProfileProps,
  model: ProfileModel,
  message: ProfileMessage,
  queries: {
    card: {
      query: GetPublicHoloCard,
      args: ($) => ({ cardId: $.props.cardId }),
    },
  },
});

export const ProfilePageNoDeps = ProfilePageDef.make({
  init: () => ({ flipped: false }),

  update: {
    PressedCard: ($) => $.evolve({ flipped: !$.model.flipped }),
  },

  view: (h, model) =>
    AsyncResult.matchWithError(h.queries.card, {
      onInitial: () => frame(h, title(undefined), centered(h, skeleton(h))),
      onError: () => frame(h, title(undefined), centered(h, cardNotFound(h))),
      onDefect: () => frame(h, title(undefined), centered(h, cardNotFound(h))),
      onSuccess: ({ value }) => frame(h, title(value), loaded(h, model, value)),
    }),
});

export const ProfilePage = ProfilePageNoDeps.pipe(
  Component.provide([GetPublicHoloCard.layer]),
);

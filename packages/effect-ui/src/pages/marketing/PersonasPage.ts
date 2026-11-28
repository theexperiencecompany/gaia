import { UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";
import { iconSvg } from "./hubIcons";

/**
 * `/for`, ported 1:1 from
 * apps/web/src/app/[locale]/(landing)/for/page.tsx.
 *
 * The route keeps the catalogue split the React page performs — the
 * `startup-founders` hero card, the featured roles, then every remaining role —
 * and hands the three lists plus every translated label over as props. The
 * card arrow is `CircleArrowRight02Icon` from the solid-rounded set, inlined
 * path for path; `FinalSection` stays React below the page.
 *
 * `next/link` becomes the `<a href>` it renders.
 */

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

const PersonaCardSchema = Schema.Struct({
  slug: Schema.String,
  role: Schema.String,
  metaDescription: Schema.String,
});

const PersonasPageProps = Schema.Struct({
  heading: Schema.String,
  subtitle: Schema.String,
  labels: Schema.Struct({
    featuredExperiences: Schema.String,
    allRoles: Schema.String,
    seeFullExperience: Schema.String,
    readMore: Schema.String,
  }),
  hero: Schema.optional(Schema.NullOr(PersonaCardSchema)),
  featured: Schema.Array(PersonaCardSchema),
  others: Schema.Array(PersonaCardSchema),
});

export type PersonaCard = typeof PersonaCardSchema.Type;
export type PersonasPageProps = typeof PersonasPageProps.Type;

const PersonasModel = Schema.Struct({});

export type PersonasModel = typeof PersonasModel.Type;

/** The hub has no controls; the branch exists so `update` stays total. */
export const PersonasMessage = UiSchema.TaggedEnum({
  NothingChanged: {},
});

type PersonasH = H<typeof PersonasMessage.Type>;

// ---------------------------------------------------------------------------
// Classes
// ---------------------------------------------------------------------------

const SECTION_LABEL =
  "mb-4 text-[11px] font-semibold uppercase tracking-widest text-zinc-500";

const HERO_CARD =
  "group mb-4 flex flex-col gap-3 rounded-3xl bg-primary/10 p-6 transition-colors hover:bg-primary/15";
const HERO_HEADER = "flex items-center gap-3";
const HERO_ROLE = "text-2xl font-semibold text-primary";
const HERO_COPY = "max-w-2xl text-sm leading-relaxed text-zinc-300";
const HERO_LINK = "flex items-center gap-1.5 text-sm font-medium text-primary";

const FEATURED_CARD =
  "group flex flex-col gap-2 rounded-3xl bg-primary/10 p-5 transition-colors hover:bg-primary/15";
const FEATURED_ROLE = "text-xl font-semibold text-primary transition-colors";
const FEATURED_COPY = "flex-1 text-sm leading-relaxed text-zinc-300";
const FEATURED_LINK =
  "mt-1 flex items-center gap-1.5 text-sm font-medium text-primary";

const OTHER_CARD =
  "group flex flex-col gap-2 rounded-3xl bg-zinc-800 p-5 transition-colors hover:bg-zinc-700/50";
const OTHER_ROLE =
  "text-base font-semibold text-white transition-colors group-hover:text-primary";
const OTHER_COPY = "flex-1 text-sm leading-relaxed text-zinc-400";
const OTHER_LINK =
  "mt-1 flex items-center gap-1 text-xs text-zinc-500 transition-colors group-hover:text-zinc-300";

// ---------------------------------------------------------------------------
// Pieces
// ---------------------------------------------------------------------------

const heroCard = (h: PersonasH, persona: PersonaCard, label: string) =>
  h.a
    .attr("href", `/for/${persona.slug}`)
    .class(HERO_CARD)
    .children(
      h.div
        .class(HERO_HEADER)
        .children(h.h2.class(HERO_ROLE).children(persona.role)),
      h.p.class(HERO_COPY).children(persona.metaDescription),
      h.span
        .class(HERO_LINK)
        .children(
          label,
          iconSvg(h, "CircleArrowRight02Icon", { width: 17, height: 17 }),
        ),
    );

const featuredCard = (h: PersonasH, persona: PersonaCard, label: string) =>
  h.a
    .attr("href", `/for/${persona.slug}`)
    .class(FEATURED_CARD)
    .key(persona.slug)
    .children(
      h.h2.class(FEATURED_ROLE).children(persona.role),
      h.p.class(FEATURED_COPY).children(persona.metaDescription),
      h.span
        .class(FEATURED_LINK)
        .children(
          label,
          iconSvg(h, "CircleArrowRight02Icon", { width: 17, height: 17 }),
        ),
    );

const otherCard = (h: PersonasH, persona: PersonaCard, label: string) =>
  h.a
    .attr("href", `/for/${persona.slug}`)
    .class(OTHER_CARD)
    .key(persona.slug)
    .children(
      h.h2.class(OTHER_ROLE).children(persona.role),
      h.p.class(OTHER_COPY).children(persona.metaDescription),
      h.span
        .class(OTHER_LINK)
        .children(
          label,
          iconSvg(h, "CircleArrowRight02Icon", { width: 14, height: 14 }),
        ),
    );

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const PersonasPageDef = Html.component({
  name: "MarketingPersonasPage",
  props: PersonasPageProps,
  model: PersonasModel,
  message: PersonasMessage,
});

export const PersonasPageNoDeps = PersonasPageDef.make({
  init: () => ({}),

  update: {
    NothingChanged: ($) => $.model,
  },

  view: (h) => {
    const hero = h.props.hero;
    const labels = h.props.labels;

    return h.div
      .class("mx-auto max-w-5xl px-6 pt-36 pb-24")
      .children(
        h.header
          .class("mb-16 text-center")
          .children(
            h.h1
              .class(
                "mb-4 font-serif text-5xl font-normal text-white md:text-6xl",
              )
              .children(h.props.heading),
            h.p
              .class("mx-auto max-w-2xl text-xl text-zinc-400")
              .children(h.props.subtitle),
          ),
        h.section
          .class("mb-16")
          .children(
            h.p.class(SECTION_LABEL).children(labels.featuredExperiences),
            hero ? heroCard(h, hero, labels.seeFullExperience) : null,
            h.div
              .class("grid gap-4 md:grid-cols-2 lg:grid-cols-3")
              .children(
                h.props.featured.map((persona) =>
                  featuredCard(h, persona, labels.seeFullExperience),
                ),
              ),
          ),
        h.props.others.length > 0
          ? h.section.children(
              h.p.class(SECTION_LABEL).children(labels.allRoles),
              h.div
                .class("grid gap-3 sm:grid-cols-2 md:grid-cols-3")
                .children(
                  h.props.others.map((persona) =>
                    otherCard(h, persona, labels.readMore),
                  ),
                ),
            )
          : null,
      );
  },
});

/** Nothing to provide: the page reads its content from props. */
export const PersonasPage = PersonasPageNoDeps;

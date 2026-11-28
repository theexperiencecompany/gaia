import { UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import { Schema } from "effect";
import { ComparisonCardSchema, ComparisonGrid } from "./ComparePage";
import { BreadcrumbSchema, heroBreadcrumbs } from "./heroBreadcrumbs";

/**
 * `/compare/category/[category]`, ported 1:1 from
 * `apps/web/src/app/[locale]/(landing)/compare/category/[category]/page.tsx`
 * through `components/seo/CategoryHubPage.tsx` and
 * `compare/ComparisonCardGrid.tsx`.
 *
 * The route resolves the translated title, subtitle, breadcrumb labels and the
 * `gaia_vs` card titles, then hands them over. The breadcrumb hrefs are the
 * locale-aware paths `PageBreadcrumbs` builds in the browser, computed by the
 * route with the same mapping, so neither branch localizes differently.
 *
 * `next/link` is the `<a href>` it renders and `next/image` the plain `<img>`
 * at the same `src`, `width` and `height`, as on the hub it shares its cards
 * with.
 */

const CompareCategoryProps = Schema.Struct({
  title: Schema.String,
  subtitle: Schema.String,
  breadcrumbs: Schema.Array(BreadcrumbSchema),
  comparisons: Schema.Array(ComparisonCardSchema),
});

export type CompareCategoryProps = typeof CompareCategoryProps.Type;

const CompareCategoryModel = Schema.Struct({});

export type CompareCategoryModel = typeof CompareCategoryModel.Type;

export const CompareCategoryMessage = UiSchema.TaggedEnum({
  NothingChanged: {},
});

const CompareCategoryDef = Html.component({
  name: "MarketingCompareCategoryPage",
  props: CompareCategoryProps,
  model: CompareCategoryModel,
  message: CompareCategoryMessage,
});

export const CompareCategoryPageNoDeps = CompareCategoryDef.make({
  init: () => ({}),

  update: {
    NothingChanged: ($) => $.model,
  },

  view: (h) =>
    h.div
      .class("mx-auto max-w-5xl px-6 pt-36 pb-24")
      .children(
        heroBreadcrumbs(h, h.props.breadcrumbs, "mb-8"),
        h.header
          .class("mb-16")
          .children(
            h.h1
              .class(
                "mb-4 font-serif text-5xl font-normal text-white md:text-6xl",
              )
              .children(h.props.title),
            h.p
              .class("max-w-2xl text-xl text-zinc-400")
              .children(h.props.subtitle),
          ),
        h.h2.class("sr-only").children("Comparisons"),
        ComparisonGrid(h, h.props.comparisons),
      ),
});

/** Nothing to provide: the page reads its content from props. */
export const CompareCategoryPage = CompareCategoryPageNoDeps;

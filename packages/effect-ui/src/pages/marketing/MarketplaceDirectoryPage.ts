import { UiSchema } from "@effect/ui";
import { Html } from "@effect/ui/html";
import { Schema } from "effect";
import {
  DirectorySectionSchema,
  MarketplaceDirectorySection,
} from "./MarketplacePage";

/**
 * `/marketplace/page/[page]`, ported 1:1 from
 * `apps/web/src/app/[locale]/(landing)/marketplace/page/[page]/page.tsx` and
 * `features/integrations/components/MarketplaceDirectory.tsx`.
 *
 * The route slices the same directory pages the React branch renders and hands
 * the current one over, so the two branches link the same A-to-Z entries and
 * mark the same page current. The page body is the directory section
 * `/marketplace` already renders; its own H1 replaces the hub's header copy.
 */

const MarketplaceDirectoryPageProps = Schema.Struct({
  page: Schema.Number,
  totalPages: Schema.Number,
  sections: Schema.Array(DirectorySectionSchema),
});

export type MarketplaceDirectoryPageProps =
  typeof MarketplaceDirectoryPageProps.Type;

const MarketplaceDirectoryPageModel = Schema.Struct({});

export type MarketplaceDirectoryPageModel =
  typeof MarketplaceDirectoryPageModel.Type;

export const MarketplaceDirectoryPageMessage = UiSchema.TaggedEnum({
  NothingChanged: {},
});

const MarketplaceDirectoryPageDef = Html.component({
  name: "MarketingMarketplaceDirectoryPage",
  props: MarketplaceDirectoryPageProps,
  model: MarketplaceDirectoryPageModel,
  message: MarketplaceDirectoryPageMessage,
});

export const MarketplaceDirectoryPageNoDeps = MarketplaceDirectoryPageDef.make({
  init: () => ({}),

  update: {
    NothingChanged: ($) => $.model,
  },

  view: (h) =>
    h.div
      .class("contents")
      .children(
        h.h1
          .class(
            "mb-4 font-serif text-5xl font-normal text-foreground md:text-7xl",
          )
          .children("Integration Marketplace"),
        MarketplaceDirectorySection(
          h,
          { page: h.props.page, sections: h.props.sections },
          h.props.totalPages,
        ),
      ),
});

/** Nothing to provide: the route hands over the page it sliced. */
export const MarketplaceDirectoryPage = MarketplaceDirectoryPageNoDeps;

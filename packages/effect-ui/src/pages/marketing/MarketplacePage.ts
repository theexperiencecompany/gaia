import { Component, Query } from "@effect/ui";
import { Html } from "@effect/ui/html";
import { Effect, Schema } from "effect";
import { AsyncResult } from "effect/reactivity";
import { Api, ApiError } from "../../services/Api";
import {
  ALL_CATEGORIES,
  type CommunityIntegration,
  CommunityListResponse,
  ITEMS_PER_PAGE,
  MarketplaceMessage,
  type MarketplaceModel,
  MarketplaceModel as MarketplaceModelSchema,
  MarketplaceProps as MarketplacePropsSchema,
} from "./marketplace.types";
import { marketplaceDirectory } from "./marketplaceDirectory";
import { filters, header } from "./marketplaceFilters";
import { loadedState, loadingState } from "./marketplaceResults";

export type {
  CommunityIntegration,
  DirectoryPage,
  MarketplaceModel,
  MarketplaceProps,
} from "./marketplace.types";
export {
  DirectorySection as DirectorySectionSchema,
  MARKETPLACE_CATEGORIES,
  MarketplaceMessage,
} from "./marketplace.types";
export { distanceToNow } from "./marketplaceDates";
export { MarketplaceDirectorySection } from "./marketplaceDirectory";

/**
 * `/marketplace`, ported 1:1 from
 * `apps/web/src/app/[locale]/(landing)/marketplace/page.tsx`,
 * `marketplace/client.tsx`, `IntegrationsFilters.tsx`,
 * `PublicIntegrationCard.tsx`, `MarketplaceDirectory.tsx` and
 * `components/seo/HubPageNav.tsx`.
 *
 * The React route renders three static blocks server-side and one client
 * block: the header, the A-to-Z directory and the pagination around it come
 * from `getNativeIntegrations()` + `getAllCommunityIntegrations()`, while the
 * searchable card grid mounts under `<Suspense>` and fetches
 * `GET /api/v1/integrations/community` in the browser. The Effect page takes
 * the server blocks as props and asks the same endpoint through a
 * `Query.Service` when the filters change, so the two branches read one
 * catalogue and one listing endpoint.
 *
 * Classes are the ones `@heroui/theme` resolves for the same props:
 * `chip({ variant, color, size: "lg" })` plus the call site's classes,
 * `select({ variant: "flat", color: "default", size: "md" })` with `w-40`,
 * `input({ variant: "flat", color: "default", size: "md" })` with the call
 * site's width classes, `skeleton({})` and
 * `pagination({ variant: "faded", color: "primary", size: "md" })` with
 * `cursor-pointer!`. The substitutions are the ones HeroUI drives from
 * JavaScript: the sort `Select`'s popover is a native `<select>` laid over the
 * trigger (as on /contact), the data attributes are the exact ones a resting
 * render carries, and the Pagination cursor (an absolutely positioned,
 * `opacity-0` element until a page is pressed) is not rendered.
 *
 * Not ported, all listed in the route report:
 *
 * - Search debounce is `debounce: "300 millis"`, but category, sort and page
 *   presses wait it out too; React only debounces the search field.
 * - Page changes do not smooth-scroll to 400px as React does.
 * - `next/image` is a plain `<img>` at the same `src` and box, so raster logos
 *   lose the optimizer's srcset; `next/link` is the `<a href>` it renders.
 * - `?refresh=true`'s cache bust and the console warnings are React-only.
 * - HeroUI's hover tooltip on the platform byline is hover surface; the
 *   resting byline is what both branches paint.
 * - Relative dates use a vendored copy of date-fns' English
 *   `formatDistanceToNow` (see `distanceToNow` below).
 */

// ---------------------------------------------------------------------------
// Query
// ---------------------------------------------------------------------------

/**
 * `integrationsApi.getCommunityIntegrations`: `GET /integrations/community`
 * with the same `sort`, `category`, `search`, `limit` and `offset`.
 */
export class ListCommunityIntegrations extends Query.Service<ListCommunityIntegrations>()(
  "Marketplace/ListCommunityIntegrations",
  {
    args: {
      sort: Schema.Literals(["popular", "recent", "name"]),
      category: Schema.String,
      search: Schema.String,
      offset: Schema.Number,
    },
    success: CommunityListResponse,
    error: ApiError,
    staleTime: "30 seconds",
  },
) {
  static readonly layer = this.toLayer(
    Effect.gen(function* () {
      const api = yield* Api;
      return ({ sort, category, search, offset }) => {
        const query = new URLSearchParams({
          sort,
          limit: String(ITEMS_PER_PAGE),
          offset: String(offset),
        });
        if (category !== ALL_CATEGORIES) query.set("category", category);
        if (search !== "") query.set("search", search);
        return api.request(
          `/integrations/community?${query.toString()}`,
          { method: "GET" },
          CommunityListResponse,
        );
      };
    }),
  );
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

const MarketplacePageDef = Html.component({
  name: "MarketingMarketplacePage",
  props: MarketplacePropsSchema,
  model: MarketplaceModelSchema,
  message: MarketplaceMessage,
  queries: {
    community: {
      query: ListCommunityIntegrations,
      args: ({ model }) => ({
        sort: model.sort,
        category: model.category,
        search: model.search,
        offset: (model.page - 1) * ITEMS_PER_PAGE,
      }),
      debounce: "300 millis",
    },
  },
});

const EMPTY_PAGE: typeof CommunityListResponse.Type = {
  integrations: [],
  total: 0,
  has_more: false,
};

/** `filteredNativeIntegrations` from marketplace/client.tsx. */
const filterNative = (
  native: readonly CommunityIntegration[],
  model: MarketplaceModel,
): readonly CommunityIntegration[] => {
  const query = model.search.toLowerCase();
  return native.filter((integration) => {
    const matchesCategory =
      model.category === ALL_CATEGORIES ||
      integration.category === model.category;
    const matchesSearch =
      model.search === "" ||
      integration.name.toLowerCase().includes(query) ||
      integration.description.toLowerCase().includes(query);
    return matchesCategory && matchesSearch;
  });
};

export const MarketplacePageNoDeps = MarketplacePageDef.make({
  init: ($) => ({
    search: $.props.initialSearch,
    category: $.props.initialCategory,
    sort: "popular",
    page: 1,
    brokenIcons: [],
  }),

  update: {
    UpdatedSearchQuery: ($, { query }) => $.evolve({ search: query, page: 1 }),
    PressedCategory: ($, { category }) => $.evolve({ category, page: 1 }),
    SelectedSort: ($, { sort }) => $.evolve({ sort, page: 1 }),
    PressedPage: ($, { page }) => $.evolve({ page }),
    FailedIcon: ($, { id }) =>
      $.model.brokenIcons.includes(id)
        ? $.model
        : $.evolve({ brokenIcons: [...$.model.brokenIcons, id] }),
  },

  view: (h, model) => {
    const loaded = AsyncResult.match(h.queries.community, {
      onInitial: () => undefined,
      onFailure: () => EMPTY_PAGE,
      onSuccess: ({ value }) => value,
    });
    const page = loaded ?? EMPTY_PAGE;
    const native = filterNative(h.props.native, model);

    return h.div
      .class("contents")
      .children(
        header(h),
        filters(h, model),
        h.h2.class("sr-only").children("Integrations"),
        loaded === undefined
          ? loadingState(h)
          : loadedState(h, model, native, page.integrations, page.total),
        marketplaceDirectory(h, h.props.directory, h.props.directoryTotalPages),
      );
  },
});

export const MarketplacePage = MarketplacePageNoDeps.pipe(
  Component.provide([ListCommunityIntegrations.layer]),
);

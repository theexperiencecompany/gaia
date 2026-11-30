import {
  type CommunityIntegration,
  ITEMS_PER_PAGE,
  type MarketplaceH,
  type MarketplaceModel,
} from "./marketplace.types";
import { card } from "./marketplaceCards";
import {
  COUNT,
  EMPTY,
  EMPTY_HINT,
  EMPTY_TITLE,
  GRID,
  SKELETON_BASE,
  SKELETON_CONTENT,
} from "./marketplaceClasses";
import { pagination } from "./marketplacePagination";

const skeleton = (h: MarketplaceH, className: string) =>
  h.div
    .class(`${SKELETON_BASE} ${className}`)
    .children(h.div.class(SKELETON_CONTENT).children());

const skeletonCard = (h: MarketplaceH, key: string) =>
  h.div
    .key(key)
    .class(
      "relative flex h-full min-h-fit w-full flex-col gap-3 rounded-3xl bg-zinc-800 p-4 outline-1 outline-zinc-800/70",
    )
    .children(
      h.div
        .class("flex items-start gap-3")
        .children(
          skeleton(h, "h-10 w-10 shrink-0 rounded-xl"),
          h.div
            .class("flex flex-1 flex-col gap-2 min-w-0")
            .children(
              skeleton(h, "h-5 w-3/4 rounded-lg"),
              skeleton(h, "h-3 w-1/3 rounded-lg"),
            ),
        ),
      h.div
        .class("flex flex-col gap-2")
        .children(
          skeleton(h, "h-4 w-full rounded-lg"),
          skeleton(h, "h-4 w-4/5 rounded-lg"),
        ),
      h.div
        .class("mt-auto flex items-center justify-between pt-1")
        .children(
          h.div
            .class("flex items-center gap-2")
            .children(
              skeleton(h, "h-6 w-6 rounded-full"),
              skeleton(h, "h-3 w-20 rounded-lg"),
            ),
          h.div
            .class("flex items-center gap-4")
            .children(
              skeleton(h, "h-3 w-12 rounded-lg"),
              skeleton(h, "h-3 w-16 rounded-lg"),
            ),
        ),
    );

export const loadingState = (h: MarketplaceH) => [
  h.p.key("loading").class(COUNT).children("Loading..."),
  h.div
    .key("skeletons")
    .class(GRID)
    .children(
      Array.from({ length: 6 }, (_, index) =>
        skeletonCard(h, `skeleton-${index}`),
      ),
    ),
];

const emptyState = (h: MarketplaceH) =>
  h.div
    .class(EMPTY)
    .children(
      h.p.class(EMPTY_TITLE).children("No integrations found"),
      h.p.class(EMPTY_HINT).children("Try adjusting your search or filters"),
    );

export const loadedState = (
  h: MarketplaceH,
  model: MarketplaceModel,
  native: readonly CommunityIntegration[],
  integrations: readonly CommunityIntegration[],
  total: number,
) => {
  const displayTotal = native.length + total;
  const totalPages = Math.ceil(total / ITEMS_PER_PAGE);

  return [
    h.p
      .key("count")
      .class(COUNT)
      .children(
        `${displayTotal} integration${displayTotal !== 1 ? "s" : ""} found`,
      ),
    native.length === 0 && integrations.length === 0
      ? emptyState(h)
      : h.div
          .key("results")
          .class("contents")
          .children(
            h.div.class(GRID).children(
              model.page === 1
                ? native.map((item) => card(h, model, item))
                : [],
              integrations.map((item) => card(h, model, item)),
            ),
            totalPages > 1 ? pagination(h, model.page, totalPages) : null,
          ),
  ];
};

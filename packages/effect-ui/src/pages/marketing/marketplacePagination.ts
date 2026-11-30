import { type MarketplaceH, MarketplaceMessage } from "./marketplace.types";
import {
  PAGINATION_ARROW,
  PAGINATION_BASE,
  PAGINATION_CONTAINER,
  PAGINATION_ELLIPSIS,
  PAGINATION_FORWARD,
  PAGINATION_ITEM,
  PAGINATION_WRAPPER,
} from "./marketplaceClasses";
import { ellipsis, forward, paginationChevron } from "./marketplacePageIcons";

// `usePagination` from @heroui/use-pagination with the defaults HeroUI passes.
const PAGINATION_SIBLINGS = 1;
const PAGINATION_BOUNDARIES = 1;
const PAGINATION_DOTS_JUMP = 5;

type PaginationItem = number | "dots" | "prev" | "next";

export const range = (from: number, to: number): number[] =>
  Array.from(
    { length: Math.max(0, to - from + 1) },
    (_, index) => from + index,
  );

const paginationRange = (page: number, total: number): PaginationItem[] => {
  const siblings = PAGINATION_SIBLINGS;
  const boundaries = PAGINATION_BOUNDARIES;
  const totalPageNumbers = siblings * 2 + 3 + boundaries * 2;

  const pages =
    totalPageNumbers >= total
      ? range(1, total)
      : (() => {
          const leftSiblingIndex = Math.max(page - siblings, boundaries);
          const rightSiblingIndex = Math.min(
            page + siblings,
            total - boundaries,
          );
          const shouldShowLeftDots = leftSiblingIndex > boundaries + 2;
          const shouldShowRightDots =
            rightSiblingIndex < total - (boundaries + 1);

          if (!shouldShowLeftDots && shouldShowRightDots) {
            const leftItemCount = siblings * 2 + boundaries + 2;
            return [...range(1, leftItemCount), "dots" as const, total];
          }
          if (shouldShowLeftDots && !shouldShowRightDots) {
            const rightItemCount = boundaries + 1 + 2 * siblings;
            return [
              1,
              "dots" as const,
              ...range(total - rightItemCount, total),
            ];
          }
          return [
            1,
            "dots" as const,
            ...range(leftSiblingIndex, rightSiblingIndex),
            "dots" as const,
            total,
          ];
        })();

  return ["prev", ...pages, "next"];
};

const pageItem = (
  h: MarketplaceH,
  item: PaginationItem,
  index: number,
  page: number,
  total: number,
) => {
  if (item === "prev" || item === "next") {
    const disabled = item === "prev" ? page === 1 : page === total;
    const target = item === "prev" ? page - 1 : page + 1;
    return h.li
      .key(`${item}-${index}`)
      .attr("role", "button")
      .attr("tabindex", disabled ? "-1" : "0")
      .attr(
        "aria-label",
        `${item === "prev" ? "previous" : "next"} page button`,
      )
      .attr("aria-current", "false")
      .attr("aria-disabled", disabled ? "true" : "false")
      .attr("data-disabled", disabled ? "true" : "false")
      .attr("data-active", "false")
      .attr("data-focus", "false")
      .attr("data-hover", "false")
      .attr("data-pressed", "false")
      .attr("data-focus-visible", "false")
      .attr("data-slot", item)
      .class(PAGINATION_ARROW)
      .on("click", () =>
        disabled ? undefined : MarketplaceMessage.PressedPage({ page: target }),
      )
      .children(
        paginationChevron(h, item === "next" ? "rotate-180" : undefined),
      );
  }

  if (item === "dots") {
    const isBefore = index < paginationRange(page, total).indexOf(page);
    const target = isBefore
      ? Math.max(page - PAGINATION_DOTS_JUMP, 1)
      : Math.min(page + PAGINATION_DOTS_JUMP, total);
    return h.li
      .key(`dots-${index}`)
      .attr("role", "button")
      .attr("tabindex", "0")
      .attr("aria-label", "dots element")
      .attr("aria-current", "false")
      .attr("aria-disabled", "false")
      .attr("data-disabled", "false")
      .attr("data-active", "false")
      .attr("data-focus", "false")
      .attr("data-hover", "false")
      .attr("data-pressed", "false")
      .attr("data-focus-visible", "false")
      .attr("data-slot", "item")
      .class(`${PAGINATION_ITEM} group`)
      .on("click", () => MarketplaceMessage.PressedPage({ page: target }))
      .children(
        ellipsis(h, PAGINATION_ELLIPSIS),
        forward(h, PAGINATION_FORWARD, isBefore),
      );
  }

  const active = item === page;
  return h.li
    .key(`page-${item}`)
    .attr("role", "button")
    .attr("tabindex", "0")
    .attr("aria-label", `pagination item ${item}${active ? " active" : ""}`)
    .attr("aria-current", active ? "true" : "false")
    .attr("aria-disabled", "false")
    .attr("data-disabled", "false")
    .attr("data-active", active ? "true" : "false")
    .attr("data-focus", "false")
    .attr("data-hover", "false")
    .attr("data-pressed", "false")
    .attr("data-focus-visible", "false")
    .attr("data-slot", "item")
    .class(PAGINATION_ITEM)
    .on("click", () =>
      active ? undefined : MarketplaceMessage.PressedPage({ page: item }),
    )
    .children(String(item));
};

export const pagination = (h: MarketplaceH, page: number, total: number) =>
  h.div.class(PAGINATION_CONTAINER).children(
    h.nav
      .attr("role", "navigation")
      .attr("aria-label", "pagination navigation")
      .attr("data-slot", "base")
      .attr("data-controls", "true")
      .attr("data-loop", "false")
      .attr("data-dots-jump", String(PAGINATION_DOTS_JUMP))
      .attr("data-total", String(total))
      .attr("data-active-page", String(page))
      .class(PAGINATION_BASE)
      .children(
        h.ul
          .attr("data-slot", "wrapper")
          .class(PAGINATION_WRAPPER)
          .children(
            paginationRange(page, total).map((item, index) =>
              pageItem(h, item, index, page, total),
            ),
          ),
      ),
  );

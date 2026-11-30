import type { H } from "@effect/ui/html/Html";
import type {
  DirectoryPage,
  MarketplaceH,
  MarketplaceProps,
} from "./marketplace.types";
import {
  DIRECTORY,
  DIRECTORY_GRID,
  DIRECTORY_ITEM,
  DIRECTORY_LABEL,
  DIRECTORY_LINK,
  DIRECTORY_LIST,
  DIRECTORY_TITLE,
  HUB_CURRENT,
  HUB_LINK,
  HUB_NAV,
} from "./marketplaceClasses";
import { range } from "./marketplacePagination";

/**
 * `MarketplaceDirectory` and its `HubPagination`, shared with
 * `/marketplace/page/[page]`, which renders the same A-to-Z section under its
 * own H1. The page number is the directory page the route sliced.
 */
export const MarketplaceDirectorySection = <Msg>(
  h: H<Msg>,
  page: DirectoryPage,
  totalPages: number,
) =>
  h.section.class(DIRECTORY).children(
    h.h2.class(DIRECTORY_TITLE).children("All integrations"),
    h.div.class(DIRECTORY_GRID).children(
      page.sections.map((section) =>
        h.div
          .key(section.id)
          .attr("id", section.id)
          .children(
            h.h3.class(DIRECTORY_LABEL).children(section.label),
            h.ul.class(DIRECTORY_LIST).children(
              section.items.map((item) =>
                h.li
                  .key(item.slug)
                  .class(DIRECTORY_ITEM)
                  .children(
                    h.a
                      .attr("href", `/marketplace/${item.slug}`)
                      .class(DIRECTORY_LINK)
                      .children(item.name),
                  ),
              ),
            ),
          ),
      ),
    ),
    totalPages <= 1
      ? null
      : h.nav
          .attr("aria-label", "Integration directory pages")
          .class(HUB_NAV)
          .children(
            range(1, totalPages).map((pageNumber) =>
              pageNumber === page.page
                ? h.span
                    .key(String(pageNumber))
                    .attr("aria-current", "page")
                    .class(HUB_CURRENT)
                    .children(String(pageNumber))
                : h.a
                    .key(String(pageNumber))
                    .attr(
                      "href",
                      pageNumber === 1
                        ? "/marketplace"
                        : `/marketplace/page/${pageNumber}`,
                    )
                    .attr(
                      "aria-label",
                      `Integration directory, page ${pageNumber}`,
                    )
                    .class(HUB_LINK)
                    .children(String(pageNumber)),
            ),
          ),
  );

export const marketplaceDirectory = (
  h: MarketplaceH,
  directory: MarketplaceProps["directory"],
  totalPages: number,
) =>
  directory === null
    ? null
    : MarketplaceDirectorySection(h, directory, totalPages);

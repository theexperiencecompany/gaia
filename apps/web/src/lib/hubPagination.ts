import chunk from "lodash/chunk";

/**
 * Links rendered per hub page. With the navbar, footer, section and page
 * links, a page stays within 100 internal links; each card is also duplicated
 * into the RSC flight payload, so an unbounded list costs roughly twice its
 * markup.
 */
const HUB_PAGE_SIZE = 40;

/** The path segment that holds a hub's later pages: /automate/page/2. */
const PAGE_SEGMENT = "page";

/** Cards in a hub grid's first row at its widest (lg:grid-cols-3), which opens in the first viewport. */
const HUB_FIRST_ROW = 3;

/** Load a hub card's images eagerly in the first row of the page's first section, lazily after. */
export function hubCardLoading(
  section: number,
  card: number,
): "eager" | "lazy" {
  return section === 0 && card < HUB_FIRST_ROW ? "eager" : "lazy";
}

export interface HubSection<T> {
  /** Fragment id the section navigation links to. */
  readonly id: string;
  readonly label: string;
  readonly items: readonly T[];
}

export interface HubPage<T> {
  /** 1-based page number. */
  readonly page: number;
  readonly sections: readonly HubSection<T>[];
}

/** Pack whole sections into pages of at most HUB_PAGE_SIZE items, splitting only a section larger than a page. */
export function paginateSections<T>(
  sections: readonly HubSection<T>[],
): HubPage<T>[] {
  const pages: HubSection<T>[][] = [];
  let current: HubSection<T>[] = [];
  let currentSize = 0;
  for (const section of sections) {
    for (const items of chunk(section.items, HUB_PAGE_SIZE)) {
      if (currentSize + items.length > HUB_PAGE_SIZE) {
        pages.push(current);
        current = [];
        currentSize = 0;
      }
      current.push({ ...section, items });
      currentSize += items.length;
    }
  }
  if (current.length > 0) pages.push(current);
  return pages.map((pageSections, index) => ({
    page: index + 1,
    sections: pageSections,
  }));
}

/** A hub page's path: the hub itself for page 1, /<hub>/page/<n> after it. */
export function hubPagePath(hubPath: string, page: number): string {
  return page === 1 ? hubPath : `${hubPath}/${PAGE_SEGMENT}/${page}`;
}

/** Pages either side of the current one that a page links to, and the stride of the far ones. */
const NEARBY_PAGES = 3;
const PAGE_STRIDE = 10;

/**
 * The page numbers a page links to: all of a short hub's; of a long one the first, the last,
 * every tenth and the nearby ones, so its links stay in budget and any page is a few steps away.
 */
export function linkedHubPages(current: number, total: number): number[] {
  return Array.from({ length: total }, (_, index) => index + 1).filter(
    (page) =>
      total <= 2 * PAGE_STRIDE ||
      page === 1 ||
      page === total ||
      page % PAGE_STRIDE === 0 ||
      Math.abs(page - current) <= NEARBY_PAGES,
  );
}

/** `/automate` for the first page, `/automate/page/2` after it — plain links, no client state. */
export function hubPageHref(pathname: string, page: number): string {
  return page <= 1 ? pathname : `${pathname}/page/${page}`;
}

/** The hub page listing the item at `index` of the hub's full order, so a detail page links back to where it sits. */
export function hubPageOf(index: number): number {
  return Math.floor(index / HUB_PAGE_SIZE) + 1;
}

export function hubPageCount(totalItems: number): number {
  return Math.max(1, Math.ceil(totalItems / HUB_PAGE_SIZE));
}

export function hubPageSlice<T>(items: readonly T[], page: number): T[] {
  return items.slice((page - 1) * HUB_PAGE_SIZE, page * HUB_PAGE_SIZE);
}

/** Static params for /<hub>/page/[page]: every page after the first. */
export function laterHubPageParams<T>(
  pages: readonly HubPage<T>[],
): { page: string }[] {
  return pages
    .filter((page) => page.page > 1)
    .map((page) => ({ page: String(page.page) }));
}

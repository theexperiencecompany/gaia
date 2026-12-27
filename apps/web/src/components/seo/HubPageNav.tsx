import { SiteLink } from "@/components/seo/SiteLink";
import { hubPagePath, linkedHubPages } from "@/lib/hubPagination";

const NAV_ITEM_CLASS =
  "flex h-8 min-w-8 items-center justify-center gap-1.5 rounded-lg px-3 text-sm font-medium transition";

/** Links between a hub's pages: every one of a short hub's, a spread of a long one's. */
export function HubPagination({
  hubPath,
  current,
  total,
  label,
  pageLabel,
}: {
  readonly hubPath: string;
  readonly current: number;
  readonly total: number;
  readonly label: string;
  readonly pageLabel: (page: number) => string;
}) {
  if (total <= 1) return null;
  const pages = linkedHubPages(current, total);
  return (
    <nav aria-label={label} className="mt-4 mb-12 flex flex-wrap gap-2">
      {pages.map((page) =>
        page === current ? (
          <span
            key={page}
            aria-current="page"
            className={`${NAV_ITEM_CLASS} bg-accent-soft text-accent`}
          >
            {page}
          </span>
        ) : (
          <SiteLink
            key={page}
            href={hubPagePath(hubPath, page)}
            aria-label={pageLabel(page)}
            className={`${NAV_ITEM_CLASS} bg-card text-ink-muted hover:bg-tint hover:text-ink-strong`}
          >
            {page}
          </SiteLink>
        ),
      )}
    </nav>
  );
}

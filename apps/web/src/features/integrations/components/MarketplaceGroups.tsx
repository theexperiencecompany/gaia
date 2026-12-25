import Link from "next/link";
import type { MarketplaceGroup } from "@/features/integrations/lib/marketplaceGroups";
import { marketplacePath } from "@/features/integrations/lib/marketplaceSlug";
import { IntegrationIcon } from "./IntegrationIcon";

/** Each kind of work and its apps, one panel to a kind. */
export function MarketplaceGroups({
  groups,
}: {
  readonly groups: readonly MarketplaceGroup[];
}) {
  return (
    <ul className="grid gap-4 md:grid-cols-2">
      {groups.map(({ title, text, apps }) => (
        <li key={title} className="rounded-[2.75rem] bg-panel p-6 sm:p-9">
          <h2 className="text-pretty text-xl leading-snug font-semibold tracking-[-0.015em] text-ink-faint">
            <span className="text-ink-strong">{title}</span> {text}
          </h2>
          <ul className="mt-5 divide-y divide-line">
            {apps.map((app) => (
              <li key={app.integrationId}>
                <Link
                  href={marketplacePath(app.slug)}
                  className="group flex items-center gap-4 py-3.5"
                >
                  <span className="flex size-11 shrink-0 items-center justify-center rounded-app-icon bg-card">
                    <IntegrationIcon
                      integrationId={app.integrationId}
                      iconUrl={app.iconUrl}
                      size={26}
                    />
                  </span>
                  <span className="min-w-0">
                    <span className="block font-medium text-ink-strong transition-colors group-hover:text-accent">
                      {app.name}
                    </span>
                    <span className="line-clamp-1 text-sm text-ink-muted">
                      {app.description}
                    </span>
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        </li>
      ))}
    </ul>
  );
}

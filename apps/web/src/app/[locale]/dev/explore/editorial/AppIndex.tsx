"use client";

import { LinkButton } from "@/components/shared/LinkButton";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import {
  type App,
  isByGaia,
  MARKETPLACE_PATH,
} from "../../marketplace/appModel";
import { MetaChip } from "../../tasks/MetaChip";

/** Every app, A to Z, as small tiles: logo, name, and either its use-case count or who built it. */
export function AppIndex({
  apps,
  caseCount,
  connected,
}: {
  apps: App[];
  caseCount: (id: string) => number;
  connected: (id: string) => boolean;
}) {
  return (
    <ul className="grid grid-cols-2 gap-2 px-2 sm:grid-cols-3 lg:grid-cols-4">
      {apps.map((app) => {
        const count = caseCount(app.integrationId);
        return (
          <li key={app.integrationId}>
            <LinkButton
              href={`${MARKETPLACE_PATH}/${app.slug}`}
              variant="sunken"
              shape="md"
              inset="none"
              className="h-auto w-full min-w-0 text-left"
            >
              <span className="flex w-full min-w-0 items-center gap-3 p-3">
                <IntegrationIcon
                  integrationId={app.integrationId}
                  iconUrl={app.iconUrl}
                  category={app.category}
                  size={24}
                />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm text-zinc-100">
                    {app.name}
                  </span>
                  <span className="block truncate text-xs text-zinc-500">
                    {connected(app.integrationId)
                      ? "Connected"
                      : count > 0
                        ? `${count} ${count === 1 ? "recipe" : "recipes"}`
                        : isByGaia(app)
                          ? "Ask GAIA anything in it"
                          : (app.creator?.name ?? "Community")}
                  </span>
                </span>
                {!isByGaia(app) && <MetaChip>Community</MetaChip>}
              </span>
            </LinkButton>
          </li>
        );
      })}
    </ul>
  );
}

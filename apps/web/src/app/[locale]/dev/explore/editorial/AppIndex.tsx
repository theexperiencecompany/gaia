"use client";

import { LinkButton } from "@/components/shared/LinkButton";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import {
  type App,
  isByGaia,
  MARKETPLACE_PATH,
} from "../../marketplace/appModel";

/** The one line under an app's name: connected, how many recipes use it, or who built it. */
function appLine(app: App, count: number, isConnected: boolean): string {
  if (isConnected) return "Connected";
  if (!isByGaia(app)) return `Community, by ${app.creator?.name ?? "a member"}`;
  if (count > 0) return `${count} ${count === 1 ? "recipe" : "recipes"}`;
  return app.description;
}

/** Apps as soft tiles: logo, name, one line. */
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
    <ul className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-4">
      {apps.map((app) => (
        <li key={app.integrationId}>
          <LinkButton
            href={`${MARKETPLACE_PATH}/${app.slug}`}
            variant="card"
            shape="xl"
            inset="none"
            className="h-auto w-full min-w-0 text-left"
          >
            <span className="flex w-full min-w-0 items-center gap-3 p-4">
              <IntegrationIcon
                integrationId={app.integrationId}
                iconUrl={app.iconUrl}
                category={app.category}
                size={28}
              />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-medium text-zinc-100">
                  {app.name}
                </span>
                <span className="block truncate text-xs text-zinc-500">
                  {appLine(
                    app,
                    caseCount(app.integrationId),
                    connected(app.integrationId),
                  )}
                </span>
              </span>
            </span>
          </LinkButton>
        </li>
      ))}
    </ul>
  );
}

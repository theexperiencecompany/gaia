import { APPS, type App, isByGaia } from "../marketplace/appModel";
import { CONNECTED_APPS } from "./templateModel";

/** user_integrations.status as a person sees it: working, needs signing in again, or added but never finished. */
export type AppStatus = "connected" | "expired" | "pending";

/** One person's side of the catalogue: how each app stands for them, and the apps they built. */
export interface MyApps {
  status: Record<string, AppStatus>;
  built: (Pick<
    App,
    "integrationId" | "slug" | "name" | "description" | "category" | "iconUrl"
  > & {
    isPublic: boolean;
  })[];
}

export const DEMO_MY_APPS: MyApps = {
  status: Object.fromEntries(CONNECTED_APPS.map((id) => [id, "connected"])),
  built: [],
};

export interface AppEntry {
  app: App;
  status?: AppStatus;
  /** Built by this person; private ones exist only for them. */
  isMine: boolean;
  isPrivate: boolean;
}

export function entryFor(app: App, mine: MyApps): AppEntry {
  const built = mine.built.find(
    (own) => own.integrationId === app.integrationId,
  );
  return {
    app,
    status: mine.status[app.integrationId],
    isMine: Boolean(built),
    isPrivate: built ? !built.isPublic : false,
  };
}

/**
 * Every app this person can see, once: the public catalogue plus their own private
 * builds. GAIA's come before the community's; status never reorders the catalogue.
 */
export function catalogueFor(mine: MyApps): AppEntry[] {
  const known = new Set(APPS.map((app) => app.integrationId));
  const entries: AppEntry[] = [
    ...APPS.map((app) => entryFor(app, mine)),
    ...mine.built
      .filter((app) => !known.has(app.integrationId))
      .map(({ isPublic, ...app }) => ({
        app: { ...app, source: "custom" as const },
        status: mine.status[app.integrationId],
        isMine: true,
        isPrivate: !isPublic,
      })),
  ];
  return entries.sort(
    (a, b) => Number(isByGaia(b.app)) - Number(isByGaia(a.app)),
  );
}

/** Apps that need this person first: signed out, then half-added, then working. */
const STATUS_ORDER: AppStatus[] = ["expired", "pending", "connected"];

export function yourApps(entries: AppEntry[]): AppEntry[] {
  return entries
    .filter((entry) => entry.status || entry.isMine)
    .sort(
      (a, b) =>
        STATUS_ORDER.indexOf(a.status ?? "connected") -
        STATUS_ORDER.indexOf(b.status ?? "connected"),
    );
}

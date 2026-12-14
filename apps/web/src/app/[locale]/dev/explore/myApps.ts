import { CONNECTED_APPS } from "./templateModel";

/** user_integrations.status as a person sees it: working, needs signing in again, or added but never finished. */
export type AppStatus = "connected" | "expired" | "pending";

/** One person's side of the catalogue: how each app stands for them, and the apps they built. */
export interface MyApps {
  status: Record<string, AppStatus>;
  built: {
    integrationId: string;
    slug: string;
    name: string;
    description: string;
    category: string;
    iconUrl: string | null;
    isPublic: boolean;
  }[];
}

export const DEMO_MY_APPS: MyApps = {
  status: Object.fromEntries(CONNECTED_APPS.map((id) => [id, "connected"])),
  built: [],
};

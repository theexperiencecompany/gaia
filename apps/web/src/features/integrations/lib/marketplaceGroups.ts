import type { CommunityIntegration } from "@/features/integrations/types";

/** The apps most people come for, by the kind of work they do in them. */
const GROUPS = [
  {
    title: "Mail and meetings.",
    text: "Replies drafted, clashes moved.",
    ids: ["gmail", "googlecalendar", "googlemeet", "zoom"],
  },
  {
    title: "Files and notes.",
    text: "Found, written and filled in.",
    ids: ["googledrive", "googledocs", "googlesheets", "notion"],
  },
  {
    title: "Projects.",
    text: "Tickets filed and chased.",
    ids: ["linear", "asana", "trello", "clickup"],
  },
  {
    title: "Teams.",
    text: "It reads the thread so you don't.",
    ids: ["slack", "microsoft_teams", "hubspot", "airtable"],
  },
  {
    title: "To-dos and places.",
    text: "Nothing left in your head.",
    ids: ["googletasks", "todoist", "google_maps", "github"],
  },
  {
    title: "Social.",
    text: "Posted and answered.",
    ids: ["twitter", "linkedin", "instagram", "reddit"],
  },
] as const;

export interface MarketplaceGroup {
  readonly title: string;
  readonly text: string;
  readonly apps: readonly CommunityIntegration[];
}

/** The groups with the apps this marketplace really has; a group with none is left out. */
export function marketplaceGroups(
  integrations: readonly CommunityIntegration[],
): MarketplaceGroup[] {
  const byId = new Map(integrations.map((app) => [app.integrationId, app]));
  return GROUPS.map(({ title, text, ids }) => ({
    title,
    text,
    apps: ids.flatMap((id) => byId.get(id) ?? []),
  })).filter(({ apps }) => apps.length > 0);
}

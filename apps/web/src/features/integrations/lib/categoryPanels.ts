import type {
  IntegrationCategory,
  MyIntegrationItem,
} from "@shared/api/generated";

/** Apps a panel shows before "Show all". */
const APPS_PER_PANEL = 4;

interface PanelCopy {
  readonly title: string;
  readonly text: string;
  /** The apps most people come for, shown first; one may belong to another category. */
  readonly ids?: readonly string[];
}

/** What each category's panel says, in the order the panels are shown. */
const PANELS: Record<IntegrationCategory, PanelCopy> = {
  "email-calendar": {
    title: "Mail and meetings.",
    text: "Replies drafted, clashes moved.",
    ids: ["gmail", "googlecalendar", "googlemeet", "zoom"],
  },
  "files-notes": {
    title: "Files and notes.",
    text: "Found, written and filled in.",
    ids: ["googledrive", "googledocs", "googlesheets", "notion"],
  },
  tasks: {
    title: "Projects.",
    text: "Tickets filed and chased.",
    ids: ["linear", "asana", "trello", "clickup"],
  },
  communication: {
    title: "Teams.",
    text: "It reads the thread so you don't.",
    ids: ["slack", "microsoft_teams"],
  },
  social: {
    title: "Social.",
    text: "Posted and answered.",
    ids: ["twitter", "linkedin", "instagram", "reddit"],
  },
  places: {
    title: "Places and shopping.",
    text: "Found, compared and mapped.",
    ids: ["google_maps", "yelp"],
  },
  sales: {
    title: "Sales.",
    text: "Leads found, deals kept warm.",
    ids: ["hubspot"],
  },
  marketing: { title: "Marketing.", text: "Campaigns sent and measured." },
  support: { title: "Customer support.", text: "Tickets read and answered." },
  finance: {
    title: "Finance.",
    text: "Invoices sent, spending watched.",
    ids: ["stripe-mcp", "paypal-mcp"],
  },
  design: { title: "Design.", text: "Made, resized and found again." },
  developer: {
    title: "Developer.",
    text: "Builds watched, bugs traced.",
    ids: ["github"],
  },
  analytics: {
    title: "Analytics.",
    text: "Numbers pulled, changes explained.",
    ids: ["posthog"],
  },
  "ai-ml": { title: "AI.", text: "Other models, put to work." },
  productivity: { title: "Productivity.", text: "The work in between." },
  education: { title: "Education.", text: "Papers found, lessons planned." },
  news: { title: "News.", text: "Only what you'd want to know." },
  travel: { title: "Travel.", text: "Trips compared and planned." },
  health: { title: "Health.", text: "Workouts, records and research." },
  hr: {
    title: "Hiring and HR.",
    text: "Candidates found, people looked after.",
  },
  legal: { title: "Legal.", text: "Cases found, contracts checked." },
  personal: { title: "Personal.", text: "Games, music and home." },
  capabilities: { title: "GAIA's abilities.", text: "Built in, always on." },
  other: { title: "Everything else.", text: "It fits nowhere, and works." },
};

const isPanelCategory = (category: string): category is IntegrationCategory =>
  Object.hasOwn(PANELS, category);

export type PanelApp = Pick<MyIntegrationItem, "id" | "category">;

export interface CategoryPanel<App extends PanelApp> {
  readonly category: IntegrationCategory;
  readonly title: string;
  readonly text: string;
  readonly apps: readonly App[];
  /** Every app of the category, shown or not. */
  readonly total: number;
}

/**
 * One panel per category that has an app: its best-known apps first, then the others as listed.
 * Totals count the apps of a category the list itself does not hold.
 */
export function categoryPanels<App extends PanelApp>(
  apps: readonly App[],
  totals?: ReadonlyMap<string, number>,
): CategoryPanel<App>[] {
  const byId = new Map(apps.map((app) => [app.id, app]));
  const featured = new Set(Object.values(PANELS).flatMap((p) => p.ids ?? []));
  return Object.entries(PANELS).flatMap(([category, { title, text, ids }]) => {
    if (!isPanelCategory(category)) return [];
    const own = apps.filter((app) => app.category === category);
    const total = totals?.get(category) ?? own.length;
    if (total === 0) return [];
    const shown = [
      ...(ids ?? []).flatMap((id) => byId.get(id) ?? []),
      ...own.filter((app) => !featured.has(app.id)),
    ].slice(0, APPS_PER_PANEL);
    return shown.length > 0
      ? [{ category, title, text, apps: shown, total }]
      : [];
  });
}

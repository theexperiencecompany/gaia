/** How the marketplace and the integrations page name and order the server's categories. */
import type { IntegrationCategory } from "../api/generated";
import { toTitleCase } from "../utils/formatters";

export interface CategoryOption {
  key: string;
  label: string;
}

/** Category key meaning "no category filter" — the default selection. */
export const ALL_CATEGORIES = "all";

/** The integrations the user made themselves, offered beside the server's categories. */
export const CREATED_BY_YOU = "created_by_you";

/**
 * Category the backend stamps on device-hosted MCP server integrations
 * (mirrors DEVICE_CATEGORY in apps/api/app/constants/device_bridge.py). Kept
 * off the browse taxonomy above — device servers are user-specific, not
 * marketplace entries — but used to pick their fallback icon.
 */
export const DEVICE_INTEGRATION_CATEGORY = "device";

/** Every category the server files an app under, in the order they are shown. */
const CATEGORY_LABELS: Record<IntegrationCategory, string> = {
  "email-calendar": "Email & calendar",
  communication: "Chat & meetings",
  tasks: "To-dos & projects",
  "files-notes": "Files & notes",
  productivity: "Productivity",
  social: "Social media",
  sales: "Sales",
  marketing: "Marketing",
  support: "Customer support",
  finance: "Finance",
  design: "Design",
  developer: "Developer",
  analytics: "Analytics",
  "ai-ml": "AI & ML",
  education: "Education",
  news: "News",
  places: "Places & shopping",
  travel: "Travel",
  health: "Health & fitness",
  hr: "Hiring & HR",
  legal: "Legal",
  personal: "Personal",
  capabilities: "GAIA's abilities",
  other: "Other",
};
const CATEGORY_ORDER = [CREATED_BY_YOU, ...Object.keys(CATEGORY_LABELS)];

/** A category's name; one the list does not hold (a device's, a custom one) is its own key in words. */
export function getCategoryLabel(category: string): string {
  const labels: Partial<Record<string, string>> = CATEGORY_LABELS;
  return labels[category] ?? toTitleCase(category.replaceAll("_", " "));
}

/** Whether the server files apps under this one; "all" and "created_by_you" are only filters. */
export function isIntegrationCategory(
  category: string,
): category is IntegrationCategory {
  return Object.hasOwn(CATEGORY_LABELS, category);
}

/** Every category there is, for a list the server pages and so cannot be counted here. */
export const EVERY_CATEGORY_OPTION: CategoryOption[] = [
  { key: ALL_CATEGORIES, label: "All" },
  ...Object.entries(CATEGORY_LABELS).map(([key, label]) => ({ key, label })),
];

/** The filter's choices: everything, then each category that has an app in it. */
export function categoryOptions(
  integrations: readonly { category: string }[],
): CategoryOption[] {
  return [
    { key: ALL_CATEGORIES, label: "All" },
    ...sortCategories(getUniqueCategories(integrations)).map((key) => ({
      key,
      label: getCategoryLabel(key),
    })),
  ];
}

/**
 * Extract unique categories from integrations data
 */
export function getUniqueCategories(
  integrations: readonly { category: string }[],
): string[] {
  const categories = new Set(integrations.map((i) => i.category));
  return Array.from(categories);
}

/** Known categories in their order, then any other. */
export function sortCategories(categories: string[]): string[] {
  const rank = (category: string) => {
    const index = CATEGORY_ORDER.indexOf(category);
    return index === -1 ? CATEGORY_ORDER.length : index;
  };
  return [...categories].sort((a, b) => rank(a) - rank(b));
}

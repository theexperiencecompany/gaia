import { useDeferredValue, useMemo, useState } from "react";
import { appName } from "../marketplace/appModel";
import { type Template, type TemplateData, toTemplate } from "./templateModel";

export const ALL = "all";

export interface Shelf {
  id: string;
  title: string;
  description?: string;
  /** The category "Show all" narrows to; the community shelf has none and opens in place. */
  category?: string;
  templates: Template[];
}

export interface ExploreFilters {
  query: string;
  category: string;
  app: string;
}

function byFeaturedFirst(a: Template, b: Template): number {
  return Number(b.data.featured) - Number(a.data.featured);
}

function haystack(template: Template): string {
  const { title, summary, body, categories, integration_ids } = template.data;
  return [title, summary, body, ...categories, ...integration_ids.map(appName)]
    .join(" ")
    .toLowerCase();
}

/** The words of a query worth matching: "plan my week" looks for plan and week. */
function queryWords(query: string): string[] {
  return query.split(/\s+/).filter((word) => word.length >= 3);
}

/** How many of the query's words a template mentions; any one is enough to show it. */
function hits(template: Template, words: string[]): number {
  const text = haystack(template);
  return words.filter((word) => text.includes(word)).length;
}

/** Categories by how many templates they hold, so the busiest come first. */
function categoriesOf(templates: Template[]): string[] {
  const counts = new Map<string, number>();
  for (const template of templates) {
    for (const category of template.data.categories) {
      counts.set(category, (counts.get(category) ?? 0) + 1);
    }
  }
  return [...counts.entries()]
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .map(([category]) => category);
}

/** Every app any template needs, most-used first. */
function appsOf(templates: Template[]): string[] {
  const counts = new Map<string, number>();
  for (const template of templates) {
    for (const app of template.data.integration_ids) {
      counts.set(app, (counts.get(app) ?? 0) + 1);
    }
  }
  return [...counts.entries()].sort((a, b) => b[1] - a[1]).map(([app]) => app);
}

/** The Explore list's filters and what they leave, shelved by category when nothing narrows it. */
export function useExplore(
  data: TemplateData[],
  initial: Partial<ExploreFilters> = {},
) {
  const templates = useMemo(
    () => data.map(toTemplate).sort(byFeaturedFirst),
    [data],
  );
  const categories = useMemo(() => categoriesOf(templates), [templates]);
  const apps = useMemo(() => appsOf(templates), [templates]);
  const [filters, setFilters] = useState<ExploreFilters>({
    query: "",
    category: ALL,
    app: ALL,
    ...initial,
  });
  const query = useDeferredValue(filters.query.trim().toLowerCase());

  const words = useMemo(() => queryWords(query), [query]);
  const results = useMemo(
    () =>
      templates
        .filter(
          (template) =>
            (filters.category === ALL ||
              template.data.categories.includes(filters.category)) &&
            (filters.app === ALL ||
              template.data.integration_ids.includes(filters.app)) &&
            (!query || hits(template, words) > 0),
        )
        .sort((a, b) => hits(b, words) - hits(a, words)),
    [templates, filters.category, filters.app, query, words],
  );

  const isNarrowed =
    filters.category !== ALL || filters.app !== ALL || query !== "";

  const shelves = useMemo<Shelf[]>(() => {
    if (isNarrowed) return [];
    const byGaia = results.filter((template) => template.isByGaia);
    const shelved = categories
      .map((category) => ({
        id: category,
        title: category,
        category,
        templates: byGaia.filter((template) =>
          template.data.categories.includes(category),
        ),
      }))
      .filter((shelf) => shelf.templates.length > 0);
    // Everything people published sits after GAIA's categories, whatever it was filed under.
    const community = results.filter((template) => !template.isByGaia);
    if (community.length === 0) return shelved;
    return [
      ...shelved,
      {
        id: "community",
        title: "From the community",
        description: "Made and shared by people who use GAIA.",
        templates: community,
      },
    ];
  }, [isNarrowed, categories, results]);

  return {
    filters,
    setFilters: (patch: Partial<ExploreFilters>) =>
      setFilters((current) => ({ ...current, ...patch })),
    reset: () => setFilters({ query: "", category: ALL, app: ALL }),
    categories,
    apps,
    results,
    shelves,
    isNarrowed,
  };
}

export type ExploreState = ReturnType<typeof useExplore>;

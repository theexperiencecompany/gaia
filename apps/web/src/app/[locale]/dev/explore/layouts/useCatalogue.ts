import { useMemo } from "react";

import { categoryLabel } from "../../marketplace/appModel";
import { type AppEntry, catalogueFor, type MyApps, yourApps } from "../myApps";
import { TEMPLATES, type Template } from "../templateModel";
import { useExplore } from "../useExplore";

function appMatches({ app }: AppEntry, needle: string): boolean {
  return `${app.name} ${app.description} ${categoryLabel(app.category)} ${app.creator?.name ?? ""}`
    .toLowerCase()
    .includes(needle);
}

/** How many templates use each app, so an app can say what it unlocks. */
const TEMPLATE_COUNT = TEMPLATES.reduce<Record<string, number>>(
  (counts, template) => {
    for (const id of template.integration_ids)
      counts[id] = (counts[id] ?? 0) + 1;
    return counts;
  },
  {},
);

/**
 * One person's Explore: templates and apps under one search. "Ready" templates need
 * only apps they already have connected, so they work the moment they're added.
 */
export function useCatalogue(mine: MyApps) {
  const explore = useExplore(TEMPLATES);
  const entries = useMemo(() => catalogueFor(mine), [mine]);
  const yours = useMemo(() => yourApps(entries), [entries]);
  const needle = explore.filters.query.trim().toLowerCase();
  const apps = needle
    ? entries.filter((entry) => appMatches(entry, needle))
    : entries;
  const missingFor = (template: Template) =>
    template.data.integration_ids.filter(
      (id) => mine.status[id] !== "connected",
    );
  // A template that needs no app is ready for everyone.
  const ready = explore.results.filter(
    (template) => missingFor(template).length === 0,
  );
  return {
    explore,
    entries,
    apps,
    yours,
    ready,
    missingFor,
    templateCount: (id: string) => TEMPLATE_COUNT[id] ?? 0,
  };
}

export type Catalogue = ReturnType<typeof useCatalogue>;

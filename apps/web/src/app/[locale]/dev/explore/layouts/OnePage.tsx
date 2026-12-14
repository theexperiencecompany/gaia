"use client";

import { AppShelf } from "../../marketplace/AppShelf";
import TaskSection from "../../tasks/TaskSection";
import { AppLens } from "../AppLens";
import { CatalogLayout } from "../CatalogLayout";
import { CategoryBar } from "../CategoryBar";
import { ExploreShelves } from "../ExploreShelves";
import { SearchField } from "../FilterFields";
import { TemplateRow } from "../TemplateRow";
import { ALL } from "../useExplore";
import type { Catalogue } from "./useCatalogue";
import { YourApps } from "./YourApps";

/** Ready templates shown before the category shelves. */
const READY_ROWS = 5;

/**
 * Layout A, one page: one search over templates and apps, your apps as a line of
 * buttons, templates you can use right now, the category shelves, then every app.
 */
export function OnePage({ catalogue }: { catalogue: Catalogue }) {
  const { explore, apps, yours, ready, entries } = catalogue;
  const { filters, setFilters } = explore;
  const lens = entries.find((entry) => entry.app.integrationId === filters.app);

  return (
    <CatalogLayout
      title="Explore"
      description="Things GAIA can do for you, and the apps it does them in."
      filters={
        <>
          <SearchField
            value={filters.query}
            onChange={(query) => setFilters({ query })}
            placeholder="Search templates and apps"
            className="w-full"
          />
          <YourApps yours={yours} onPick={(app) => setFilters({ app })} />
          <CategoryBar
            categories={explore.categories}
            value={filters.category}
            onChange={(category) => setFilters({ category })}
          />
        </>
      }
    >
      {lens && (
        <AppLens entry={lens} onClear={() => setFilters({ app: ALL })} />
      )}
      <div className="space-y-11">
        {!explore.isNarrowed && ready.length > 0 && (
          <TaskSection
            id="ready"
            title="Ready to use"
            count={ready.length}
            description="Everything these need is already connected."
          >
            <ul>
              {ready.slice(0, READY_ROWS).map((template) => (
                <TemplateRow key={template.data.id} template={template} />
              ))}
            </ul>
          </TaskSection>
        )}
        <ExploreShelves explore={explore} />
        {!lens && apps.length > 0 && (
          <AppShelf
            id="all-apps"
            title="Apps"
            description="GAIA's own first, then ones people in the community built."
            entries={apps}
          />
        )}
      </div>
    </CatalogLayout>
  );
}

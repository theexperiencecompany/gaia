"use client";

import { Search01Icon, SparklesIcon } from "@icons";
import { useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { AppShelf } from "../marketplace/AppShelf";
import { APPS } from "../marketplace/appModel";
import { useMarketplace } from "../marketplace/useMarketplace";
import { AppLens } from "./AppLens";
import { AppStrip } from "./AppStrip";
import { CatalogLayout } from "./CatalogLayout";
import { CategoryBar } from "./CategoryBar";
import { ExploreShelves } from "./ExploreShelves";
import { EmptyState, LoadingRows } from "./ExploreStates";
import { SearchField } from "./FilterFields";
import { DEMO_MY_APPS, entryFor } from "./myApps";
import { atScale, TEMPLATES } from "./templateModel";
import { ALL, type ExploreState, useExplore } from "./useExplore";

function ExploreBody({
  explore,
  isLoading,
  isEmpty,
}: {
  explore: ExploreState;
  isLoading: boolean;
  isEmpty: boolean;
}) {
  if (isLoading) return <LoadingRows />;
  if (isEmpty) {
    return (
      <EmptyState
        Icon={SparklesIcon}
        title="Nothing here yet"
        detail="Templates appear here once GAIA or someone in the community publishes one."
      />
    );
  }
  if (explore.results.length === 0) {
    return (
      <EmptyState
        Icon={Search01Icon}
        title="No templates match"
        detail="Try another word, or look in every category."
        action={
          <GaiaButton
            size="sm"
            variant="default-soft"
            onPress={explore.reset}
            className="h-9"
          >
            Clear filters
          </GaiaButton>
        }
      />
    );
  }
  return <ExploreShelves explore={explore} />;
}

/** ?n=200 shows the page at catalogue scale; ?state=loading|empty shows those states. */
function Explore() {
  const params = useSearchParams();
  const state = params.get("state");
  const data =
    state === "empty"
      ? []
      : atScale(Number(params.get("n") ?? TEMPLATES.length));
  const explore = useExplore(data, {
    category: params.get("category") ?? ALL,
    app: params.get("app") ?? ALL,
  });
  const { filters, setFilters } = explore;
  const market = useMarketplace(APPS);
  const lensApp =
    filters.app === ALL
      ? undefined
      : APPS.find((app) => app.integrationId === filters.app);
  const search = (
    <SearchField
      value={filters.query}
      onChange={(query) => {
        setFilters({ query });
        market.setQuery(query);
      }}
      placeholder="Search templates and apps"
      className="w-full"
    />
  );

  return (
    <CatalogLayout
      title="Explore"
      description="Things GAIA can do for you, and the apps it does them in."
      filters={
        <>
          {search}
          <AppStrip
            apps={explore.apps}
            value={filters.app}
            onChange={(app) => setFilters({ app })}
            allAppsHref="#apps"
          />
          <CategoryBar
            categories={state === "loading" ? [] : explore.categories}
            value={filters.category}
            onChange={(category) => setFilters({ category })}
          />
        </>
      }
    >
      {lensApp && (
        <AppLens
          entry={entryFor(lensApp, DEMO_MY_APPS)}
          onClear={() => setFilters({ app: ALL })}
        />
      )}
      <ExploreBody
        explore={explore}
        isLoading={state === "loading"}
        isEmpty={data.length === 0}
      />
      {!lensApp && state !== "loading" && !market.isEmpty && (
        <div id="apps" className="mt-16 scroll-mt-8 space-y-12">
          <AppShelf
            id="apps-gaia"
            title="Apps"
            description="Connect one and GAIA can read, write and act there."
            entries={market.gaia.map((app) => entryFor(app, DEMO_MY_APPS))}
          />
          <AppShelf
            id="apps-community"
            title="From the community"
            description="Apps other people added to GAIA. Some ask for an access key from the app."
            entries={market.community.map((app) => entryFor(app, DEMO_MY_APPS))}
          />
        </div>
      )}
    </CatalogLayout>
  );
}

export default function ExplorePage() {
  return (
    <Suspense>
      <Explore />
    </Suspense>
  );
}

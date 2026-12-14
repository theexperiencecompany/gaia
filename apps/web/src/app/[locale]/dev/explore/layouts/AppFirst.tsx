"use client";

import { useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import { AppStatusLabel } from "../../marketplace/AppRow";
import { isByGaia } from "../../marketplace/appModel";
import { MetaChip } from "../../tasks/MetaChip";
import TaskSection from "../../tasks/TaskSection";
import { AppLens } from "../AppLens";
import { SearchField } from "../FilterFields";
import type { AppEntry } from "../myApps";
import { TemplateRow } from "../TemplateRow";
import { ALL } from "../useExplore";
import type { Catalogue } from "./useCatalogue";

/** Tiles before "Show all": one screen of yours, three rows of the rest. */
const YOUR_TILES = 9;
const MORE_TILES = 18;
const POPULAR_ROWS = 6;

/** An app as a tile: logo, name, and what it means for you (its status, or what it unlocks). */
export function AppTile({
  entry,
  templates,
  onPick,
}: {
  entry: AppEntry;
  templates: number;
  onPick: () => void;
}) {
  const { app } = entry;
  return (
    <GaiaButton
      variant="sunken"
      shape="md"
      inset="none"
      onPress={onPick}
      className="h-auto min-w-0 text-left"
    >
      <span className="flex w-full min-w-0 flex-col items-start gap-2 p-3">
        <span className="flex w-full items-center gap-2.5">
          <IntegrationIcon
            integrationId={app.integrationId}
            iconUrl={app.iconUrl}
            category={app.category}
            size={22}
          />
          <span className="truncate text-sm text-zinc-100">{app.name}</span>
        </span>
        <span className="flex h-6 items-center gap-2 text-[13px] text-zinc-500">
          {entry.status ? (
            <AppStatusLabel entry={entry} />
          ) : !isByGaia(app) ? (
            <MetaChip>{entry.isMine ? "Built by you" : "Community"}</MetaChip>
          ) : templates > 0 ? (
            `${templates} templates`
          ) : (
            "Ask GAIA anything"
          )}
        </span>
      </span>
    </GaiaButton>
  );
}

export function TileGrid({ children }: { children: React.ReactNode }) {
  return (
    <div className="grid grid-cols-2 gap-2 px-2 sm:grid-cols-3">{children}</div>
  );
}

/**
 * Layout C, app-first: Explore starts from the apps you have and could add, as tiles.
 * Picking one shows what GAIA can do with it; templates come second.
 */
export function AppFirst({ catalogue }: { catalogue: Catalogue }) {
  const { explore, apps, yours, templateCount, entries } = catalogue;
  const { filters, setFilters } = explore;
  const [isOpen, setIsOpen] = useState(false);
  const [isAllYours, setIsAllYours] = useState(false);
  const picked = entries.find(
    (entry) => entry.app.integrationId === filters.app,
  );
  const yourIds = new Set(yours.map((entry) => entry.app.integrationId));
  const more = apps.filter((entry) => !yourIds.has(entry.app.integrationId));
  const shownMore = isOpen ? more : more.slice(0, MORE_TILES);
  const tile = (entry: AppEntry) => (
    <AppTile
      key={entry.app.integrationId}
      entry={entry}
      templates={templateCount(entry.app.integrationId)}
      onPick={() => {
        setFilters({ app: entry.app.integrationId });
        window.scrollTo({ top: 0 });
      }}
    />
  );

  return (
    <div className="dark min-h-dvh w-full bg-primary-bg text-zinc-100">
      <main className="mx-auto w-full max-w-[52rem] px-5 pt-16 pb-32">
        <header className="px-2">
          <h1 className="text-[28px] font-semibold leading-tight tracking-[-0.02em] text-white">
            Explore
          </h1>
          <p className="mt-1.5 text-[15px] leading-6 text-zinc-400">
            Pick an app to see what GAIA can do with it.
          </p>
        </header>
        <SearchField
          value={filters.query}
          onChange={(query) => setFilters({ query })}
          placeholder="Search apps and templates"
          className="mt-8 w-full"
        />
        <div className="mt-10 space-y-11">
          {picked ? (
            <>
              <AppLens
                entry={picked}
                onClear={() => setFilters({ app: ALL })}
              />
              <TaskSection
                id="picked"
                title={`With ${picked.app.name}`}
                count={explore.results.length}
              >
                <ul>
                  {explore.results.map((template) => (
                    <TemplateRow key={template.data.id} template={template} />
                  ))}
                </ul>
              </TaskSection>
            </>
          ) : (
            <>
              {yours.length > 0 && (
                <TaskSection
                  id="yours"
                  title="Your apps"
                  count={yours.length}
                  action={
                    yours.length > YOUR_TILES && (
                      <GaiaButton
                        size="sm"
                        variant="quiet"
                        tone="faint"
                        hoverTone="bright"
                        inset="tight"
                        aria-expanded={isAllYours}
                        onPress={() => setIsAllYours((open) => !open)}
                        className="h-7 min-w-0 text-[13px]"
                      >
                        {isAllYours ? "Show fewer" : "Show all"}
                      </GaiaButton>
                    )
                  }
                >
                  <TileGrid>
                    {(isAllYours ? yours : yours.slice(0, YOUR_TILES)).map(
                      tile,
                    )}
                  </TileGrid>
                </TaskSection>
              )}
              <TaskSection
                id="popular"
                title={filters.query ? "Templates" : "Popular templates"}
                count={filters.query ? explore.results.length : undefined}
              >
                <ul>
                  {explore.results.slice(0, POPULAR_ROWS).map((template) => (
                    <TemplateRow key={template.data.id} template={template} />
                  ))}
                </ul>
              </TaskSection>
              <TaskSection
                id="more"
                title="Add more apps"
                count={more.length}
                description="GAIA's own first, then ones people in the community built."
                action={
                  more.length > MORE_TILES && (
                    <GaiaButton
                      size="sm"
                      variant="quiet"
                      tone="faint"
                      hoverTone="bright"
                      inset="tight"
                      aria-expanded={isOpen}
                      onPress={() => setIsOpen((open) => !open)}
                      className="h-7 min-w-0 text-[13px]"
                    >
                      {isOpen ? "Show fewer" : "Show all"}
                    </GaiaButton>
                  )
                }
              >
                <TileGrid>{shownMore.map(tile)}</TileGrid>
              </TaskSection>
            </>
          )}
        </div>
      </main>
    </div>
  );
}

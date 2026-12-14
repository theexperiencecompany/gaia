"use client";

import { PlusSignIcon } from "@icons";
import { useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { AppRow } from "../../marketplace/AppRow";
import { appName } from "../../marketplace/appModel";
import NewTaskModal from "../../tasks/NewTaskModal";
import TaskSection from "../../tasks/TaskSection";
import { AppLens } from "../AppLens";
import { CatalogLayout } from "../CatalogLayout";
import { CategoryBar } from "../CategoryBar";
import { SearchField } from "../FilterFields";
import type { AppEntry } from "../myApps";
import { TemplateRow } from "../TemplateRow";
import type { Template } from "../templateModel";
import { ALL } from "../useExplore";
import { AppTile, TileGrid } from "./AppFirst";
import { PickCard } from "./PickCard";
import type { Catalogue } from "./useCatalogue";

/** Few enough to choose between at a glance. */
const PICKS = 4;
const APP_TILES = 9;
const SEARCH_APPS = 5;
const LIST_ROWS = 8;

/** Apps that stop a running task until you act; named once, at the top, never repeated below. */
function NeedsYou({
  entries,
  onPick,
}: {
  entries: AppEntry[];
  onPick: (id: string) => void;
}) {
  if (entries.length === 0) return null;
  return (
    <div className="flex flex-wrap items-center gap-1.5 rounded-xl bg-amber-400/[0.06] px-3 py-2">
      <span className="mr-1 text-[13px] text-amber-300">
        {entries.length === 1
          ? "1 app needs you"
          : `${entries.length} apps need you`}
      </span>
      {entries.map((entry) => (
        <GaiaButton
          key={entry.app.integrationId}
          size="sm"
          variant="warning-soft"
          inset="tight"
          onPress={() => onPick(entry.app.integrationId)}
          className="h-7 min-w-0 text-[13px]"
        >
          {entry.status === "expired" ? "Sign in to" : "Finish"}{" "}
          {entry.app.name}
        </GaiaButton>
      ))}
    </div>
  );
}

/**
 * Layout D: one place that starts from what you get. A few picks that work today,
 * then everything by job, then the apps that would unlock more. Search covers both
 * and never dead-ends: what it can't find, it offers to make.
 */
export function Refined({ catalogue }: { catalogue: Catalogue }) {
  const { explore, entries, apps, yours, ready, missingFor, templateCount } =
    catalogue;
  const { filters, setFilters } = explore;
  const [composing, setComposing] = useState<string | null>(null);
  const [isAllApps, setIsAllApps] = useState(false);
  const [isAllTemplates, setIsAllTemplates] = useState(false);
  const query = filters.query.trim();
  const lens = entries.find((entry) => entry.app.integrationId === filters.app);
  const needsYou = yours.filter(
    (entry) => entry.status === "expired" || entry.status === "pending",
  );
  const connected = yours.filter((entry) => entry.status === "connected");
  const picks = ready
    .filter(({ data }) => data.featured)
    .concat(ready.filter(({ data }) => !data.featured))
    .slice(0, PICKS);
  const picked = new Set(picks.map(({ data }) => data.id));
  const pick = (id: string) => {
    setFilters({ app: id, query: "" });
    window.scrollTo({ top: 0 });
  };
  // What's left to add, by how much it would unlock for you.
  const toAdd = apps
    .filter((entry) => entry.status !== "connected")
    .sort(
      (a, b) =>
        templateCount(b.app.integrationId) - templateCount(a.app.integrationId),
    );
  const row = (template: Template) => {
    const missing = missingFor(template);
    return (
      <TemplateRow
        key={template.data.id}
        template={template}
        needs={missing.length > 0 ? missing.map(appName).join(", ") : undefined}
      />
    );
  };
  const tile = (entry: AppEntry) => (
    <AppTile
      key={entry.app.integrationId}
      entry={entry}
      templates={templateCount(entry.app.integrationId)}
      onPick={() => pick(entry.app.integrationId)}
    />
  );
  const isBrowsing = !query && !lens;
  const list = isBrowsing
    ? explore.results.filter(
        ({ data }) => !picked.has(data.id) || filters.category !== ALL,
      )
    : explore.results;

  return (
    <CatalogLayout
      title="Explore"
      description="Hand GAIA something that runs on its own. Pick one, or describe your own."
      filters={
        <>
          <SearchField
            value={filters.query}
            onChange={(next) => setFilters({ query: next })}
            placeholder="What do you want GAIA to take care of?"
            className="w-full"
          />
          {isBrowsing && <NeedsYou entries={needsYou} onPick={pick} />}
        </>
      }
    >
      {lens && (
        <AppLens entry={lens} onClear={() => setFilters({ app: ALL })} />
      )}
      <div className="space-y-11">
        {isBrowsing && filters.category === ALL && picks.length > 0 && (
          <TaskSection
            id="picks"
            title="Ready for you"
            description="These work with what you've already connected."
          >
            <div className="grid gap-2 px-2 sm:grid-cols-2">
              {picks.map((template) => (
                <PickCard key={template.data.id} template={template} />
              ))}
            </div>
          </TaskSection>
        )}

        <TaskSection
          id="templates"
          title={
            query
              ? "Templates"
              : lens
                ? `With ${lens.app.name}`
                : "Everything GAIA can run"
          }
          count={list.length}
        >
          {isBrowsing && (
            <div className="-mt-1 mb-2">
              <CategoryBar
                categories={explore.categories}
                value={filters.category}
                onChange={(category) => setFilters({ category })}
              />
            </div>
          )}
          {query && (
            <GaiaButton
              variant="row"
              shape="md"
              tone="muted"
              hoverTone="bright"
              onPress={() => setComposing(query)}
              className="mb-1 h-11 w-full min-w-0 justify-start gap-3 px-2 text-[15px]"
            >
              <span className="flex size-7 items-center justify-center rounded-lg bg-white/[0.06]">
                <PlusSignIcon className="size-4" />
              </span>
              <span className="truncate">{`Make it a task: "${query}"`}</span>
            </GaiaButton>
          )}
          <ul>
            {(isAllTemplates || !isBrowsing
              ? list
              : list.slice(0, LIST_ROWS)
            ).map(row)}
          </ul>
          {isBrowsing && list.length > LIST_ROWS && (
            <GaiaButton
              size="sm"
              variant="quiet"
              tone="faint"
              hoverTone="bright"
              inset="tight"
              aria-expanded={isAllTemplates}
              onPress={() => setIsAllTemplates((open) => !open)}
              className="mt-1 h-9 min-w-0 text-[13px]"
            >
              {isAllTemplates ? "Show fewer" : `Show all ${list.length}`}
            </GaiaButton>
          )}
        </TaskSection>

        {query && apps.length > 0 && (
          <TaskSection id="search-apps" title="Apps" count={apps.length}>
            <ul>
              {apps.slice(0, SEARCH_APPS).map((entry) => (
                <AppRow key={entry.app.integrationId} entry={entry} />
              ))}
            </ul>
          </TaskSection>
        )}

        {isBrowsing && (
          <TaskSection
            id="apps"
            title="Connect more, do more"
            description={`${connected.length} connected. Each app below shows what it would open up; community apps are marked.`}
            action={
              toAdd.length > APP_TILES && (
                <GaiaButton
                  size="sm"
                  variant="quiet"
                  tone="faint"
                  hoverTone="bright"
                  inset="tight"
                  aria-expanded={isAllApps}
                  onPress={() => setIsAllApps((open) => !open)}
                  className="h-7 min-w-0 text-[13px]"
                >
                  {isAllApps ? "Show fewer" : `All ${toAdd.length}`}
                </GaiaButton>
              )
            }
          >
            <TileGrid>
              {(isAllApps ? toAdd : toAdd.slice(0, APP_TILES)).map(tile)}
            </TileGrid>
          </TaskSection>
        )}
      </div>
      {composing !== null && (
        <NewTaskModal
          initialAssignee="gaia"
          initialSentence={composing}
          onClose={() => setComposing(null)}
          onCreate={() => setComposing(null)}
        />
      )}
    </CatalogLayout>
  );
}

"use client";

import { PlusSignIcon } from "@icons";
import { useMemo, useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import {
  APPS,
  appName,
  isByGaia,
  MARKETPLACE_PATH,
} from "../../marketplace/appModel";
import NewTaskModal from "../../tasks/NewTaskModal";
import { GaiaMark } from "../../tasks/TaskIconTile";
import TaskSection from "../../tasks/TaskSection";
import { CategoryBar } from "../CategoryBar";
import { SearchField } from "../FilterFields";
import type { MyApps } from "../myApps";
import { TemplateRow } from "../TemplateRow";
import { TEMPLATES, type Template } from "../templateModel";
import { useExplore } from "../useExplore";
import { AppIndex } from "./AppIndex";
import { AppSpotlight } from "./AppSpotlight";
import { FeaturedCard } from "./FeaturedCard";

/** Apps given their own row: the ones GAIA does the most in. */
const SPOTLIGHTS = 4;
const MIN_SPOTLIGHT = 2;
const JOB_ROWS = 8;
const INDEX_TILES = 16;

function ShowAll({
  isOpen,
  count,
  onToggle,
}: {
  isOpen: boolean;
  count: number;
  onToggle: () => void;
}) {
  return (
    <GaiaButton
      size="sm"
      variant="quiet"
      tone="faint"
      hoverTone="bright"
      inset="tight"
      aria-expanded={isOpen}
      onPress={onToggle}
      className="mt-1 h-9 min-w-0 text-[13px]"
    >
      {isOpen ? "Show fewer" : `Show all ${count}`}
    </GaiaButton>
  );
}

/**
 * Explore as one catalogue of what GAIA can do and where: a featured use-case, the
 * apps GAIA does most in with their use-cases beside them, everything by job, then
 * every app. Search covers both and, when nothing fits, offers to make it a task.
 */
export function Editorial({ mine }: { mine: MyApps }) {
  const explore = useExplore(TEMPLATES);
  const { filters, setFilters } = explore;
  const query = filters.query.trim();
  const [composing, setComposing] = useState<string | null>(null);
  const [allJobs, setAllJobs] = useState(false);
  const [allApps, setAllApps] = useState(false);

  const byApp = useMemo(() => {
    const groups = new Map<string, Template[]>();
    for (const template of explore.results) {
      for (const id of template.data.integration_ids)
        groups.set(id, [...(groups.get(id) ?? []), template]);
    }
    return groups;
  }, [explore.results]);
  const caseCount = (id: string) => byApp.get(id)?.length ?? 0;
  const isConnected = (id: string) => mine.status[id] === "connected";

  const featured =
    explore.results.find(({ data }) => data.featured) ?? explore.results[0];
  const spotlights = [...byApp.entries()]
    .filter(([, templates]) => templates.length >= MIN_SPOTLIGHT)
    .sort((a, b) => b[1].length - a[1].length)
    .slice(0, SPOTLIGHTS);
  const appFree = explore.results.filter(
    ({ data }) => data.integration_ids.length === 0,
  );
  const needle = query.toLowerCase();
  const apps = APPS.filter(
    (app) =>
      !needle ||
      `${app.name} ${app.description}`.toLowerCase().includes(needle),
  ).sort(
    (a, b) =>
      Number(isByGaia(b)) - Number(isByGaia(a)) ||
      caseCount(b.integrationId) - caseCount(a.integrationId) ||
      a.name.localeCompare(b.name),
  );
  const jobs = allJobs ? explore.results : explore.results.slice(0, JOB_ROWS);
  const tiles = allApps || query ? apps : apps.slice(0, INDEX_TILES);

  return (
    <div className="dark min-h-dvh w-full bg-primary-bg text-zinc-100 selection:bg-[#00364b] selection:text-accent">
      <main className="mx-auto w-full max-w-[60rem] px-5 pt-16 pb-32">
        <header className="px-2">
          <h1 className="text-[28px] leading-tight font-semibold tracking-[-0.02em] text-white">
            Explore
          </h1>
          <p className="mt-1.5 text-[15px] leading-6 text-zinc-400">
            Everything GAIA can do for you, and the apps it does it in.
          </p>
        </header>
        <SearchField
          value={filters.query}
          onChange={(next) => setFilters({ query: next })}
          placeholder="Search use-cases and apps"
          className="mt-8 w-full"
        />

        {query ? (
          <div className="mt-10 space-y-11">
            <TaskSection
              id="found-use-cases"
              title="Use-cases"
              count={explore.results.length}
            >
              <GaiaButton
                variant="row"
                shape="md"
                tone="muted"
                hoverTone="bright"
                inset="tight"
                onPress={() => setComposing(query)}
                className="mb-1 h-11 w-full min-w-0 justify-start gap-3 text-[15px]"
              >
                <span className="flex size-7 items-center justify-center rounded-lg bg-white/[0.06]">
                  <PlusSignIcon className="size-4" />
                </span>
                <span className="truncate">{`Make it a task: "${query}"`}</span>
              </GaiaButton>
              <ul>
                {explore.results.map((template) => (
                  <TemplateRow key={template.data.id} template={template} />
                ))}
              </ul>
            </TaskSection>
            {apps.length > 0 && (
              <TaskSection id="found-apps" title="Apps" count={apps.length}>
                <AppIndex
                  apps={tiles}
                  caseCount={caseCount}
                  connected={isConnected}
                />
              </TaskSection>
            )}
          </div>
        ) : (
          <div className="mt-10 space-y-14">
            {featured && <FeaturedCard template={featured} />}

            <div className="space-y-10">
              {spotlights.map(([id, templates]) => {
                const app = APPS.find((item) => item.integrationId === id);
                return (
                  <AppSpotlight
                    key={id}
                    name={appName(id)}
                    href={app ? `${MARKETPLACE_PATH}/${app.slug}` : undefined}
                    icon={
                      <IntegrationIcon
                        integrationId={id}
                        iconUrl={app?.iconUrl}
                        category={app?.category}
                        size={24}
                      />
                    }
                    templates={templates}
                  />
                );
              })}
              {appFree.length > 0 && (
                <AppSpotlight
                  name="No apps needed"
                  icon={<GaiaMark size={22} />}
                  templates={appFree}
                />
              )}
            </div>

            <TaskSection
              id="jobs"
              title="By job"
              count={explore.results.length}
            >
              <div className="mb-2">
                <CategoryBar
                  categories={explore.categories}
                  value={filters.category}
                  onChange={(category) => setFilters({ category })}
                />
              </div>
              <ul>
                {jobs.map((template) => (
                  <TemplateRow key={template.data.id} template={template} />
                ))}
              </ul>
              {explore.results.length > JOB_ROWS && (
                <ShowAll
                  isOpen={allJobs}
                  count={explore.results.length}
                  onToggle={() => setAllJobs((open) => !open)}
                />
              )}
            </TaskSection>

            <TaskSection
              id="apps"
              title="All apps"
              count={apps.length}
              description="GAIA's own first, then ones people in the community built."
            >
              <AppIndex
                apps={tiles}
                caseCount={caseCount}
                connected={isConnected}
              />
              {apps.length > INDEX_TILES && (
                <ShowAll
                  isOpen={allApps}
                  count={apps.length}
                  onToggle={() => setAllApps((open) => !open)}
                />
              )}
            </TaskSection>
          </div>
        )}
      </main>
      {composing !== null && (
        <NewTaskModal
          initialAssignee="gaia"
          initialSentence={composing}
          onClose={() => setComposing(null)}
          onCreate={() => setComposing(null)}
        />
      )}
    </div>
  );
}

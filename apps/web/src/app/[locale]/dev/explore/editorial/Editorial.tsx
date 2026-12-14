"use client";

import { PlusSignIcon } from "@icons";
import { useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { APPS, isByGaia } from "../../marketplace/appModel";
import NewTaskModal from "../../tasks/NewTaskModal";
import TaskSection from "../../tasks/TaskSection";
import { SearchField } from "../FilterFields";
import type { MyApps } from "../myApps";
import { TemplateRow } from "../TemplateRow";
import { TEMPLATES, type Template } from "../templateModel";
import { useExplore } from "../useExplore";
import { AppIndex } from "./AppIndex";
import { AREAS, areaOf } from "./areas";
import { UseCaseCard } from "./UseCaseCard";

const AREA_CARDS = 6;
const INDEX_TILES = 12;

/** Ways of saying it that show the box takes a sentence, not just a search term. */
const EXAMPLES = [
  "Every morning, plan my day",
  "Tell me when a PR needs my review",
  "Remind me about rent each month",
];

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
      className="mt-2 h-9 min-w-0 text-[13px]"
    >
      {isOpen ? "Show fewer" : `Show all ${count}`}
    </GaiaButton>
  );
}

/** One part of life, as cards: a few to start, the rest a click away. */
function AreaShelf({
  id,
  title,
  description,
  templates,
}: {
  id: string;
  title: string;
  description: string;
  templates: Template[];
}) {
  const [isOpen, setIsOpen] = useState(false);
  if (templates.length === 0) return null;
  const shown = isOpen ? templates : templates.slice(0, AREA_CARDS);
  return (
    <TaskSection
      id={id}
      title={title}
      count={templates.length}
      description={description}
    >
      <ul className="grid gap-2 px-2 sm:grid-cols-2 lg:grid-cols-3">
        {shown.map((template) => (
          <li key={template.data.id} className="flex">
            <UseCaseCard template={template} />
          </li>
        ))}
      </ul>
      {templates.length > AREA_CARDS && (
        <ShowAll
          isOpen={isOpen}
          count={templates.length}
          onToggle={() => setIsOpen((open) => !open)}
        />
      )}
    </TaskSection>
  );
}

/**
 * Explore laid out the way a life is: work, personal, school. It opens on one box
 * that takes a sentence, so finding something and making your own are the same
 * motion. Apps sit at the bottom, as what all of it works with.
 */
export function Editorial({ mine }: { mine: MyApps }) {
  const explore = useExplore(TEMPLATES);
  const { filters, setFilters } = explore;
  const query = filters.query.trim();
  const [composing, setComposing] = useState<string | null>(null);
  const [allApps, setAllApps] = useState(false);

  const caseCount = (id: string) =>
    TEMPLATES.filter((template) => template.integration_ids.includes(id))
      .length;
  const isConnected = (id: string) => mine.status[id] === "connected";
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
  const tiles = allApps || query ? apps : apps.slice(0, INDEX_TILES);
  const unfiled = explore.results.filter((template) => !areaOf(template));

  return (
    <div className="dark min-h-dvh w-full bg-primary-bg text-zinc-100 selection:bg-[#00364b] selection:text-accent">
      <main className="mx-auto w-full max-w-[60rem] px-5 pt-20 pb-32">
        <header className="mx-auto max-w-2xl px-2 text-center">
          <h1 className="text-[32px] leading-tight font-semibold tracking-[-0.02em] text-white">
            What should GAIA take care of?
          </h1>
          <p className="mt-2 text-[15px] leading-6 text-zinc-400">
            Pick something below, or say it in your own words.
          </p>
          <SearchField
            value={filters.query}
            onChange={(next) => setFilters({ query: next })}
            placeholder="Every Friday, send me a summary of my week"
            className="mt-8 w-full"
          />
          {!query && (
            <div className="mt-3 flex flex-wrap justify-center gap-1.5">
              {EXAMPLES.map((example) => (
                <GaiaButton
                  key={example}
                  size="sm"
                  variant="default-soft"
                  tone="muted"
                  hoverTone="bright"
                  inset="tight"
                  onPress={() => setComposing(example)}
                  className="h-8 min-w-0 text-[13px]"
                >
                  {example}
                </GaiaButton>
              ))}
            </div>
          )}
        </header>

        {query ? (
          <div className="mt-12 space-y-11">
            <TaskSection
              id="found"
              title="Matches"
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
          <div className="mt-16 space-y-14">
            {AREAS.map((area) => (
              <AreaShelf
                key={area.id}
                id={area.id}
                title={area.title}
                description={area.description}
                templates={explore.results.filter(
                  (template) => areaOf(template) === area,
                )}
              />
            ))}
            <AreaShelf
              id="community"
              title="From the community"
              description="Made and shared by people who use GAIA."
              templates={unfiled}
            />
            <TaskSection
              id="apps"
              title="Works with"
              count={apps.length}
              description="Open an app to see everything GAIA can do in it. Community apps are marked."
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

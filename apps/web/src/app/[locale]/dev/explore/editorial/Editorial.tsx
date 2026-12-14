"use client";

import { PlusSignIcon } from "@icons";
import { useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import { PublicIntegrationCard } from "@/features/integrations/components/PublicIntegrationCard";
import type { CommunityIntegration } from "@/features/integrations/types";
import {
  APPS,
  type App,
  categoryLabel,
  isByGaia,
} from "../../marketplace/appModel";
import NewTaskModal from "../../tasks/NewTaskModal";
import Segmented from "../../tasks/Segmented";
import { SearchField } from "../FilterFields";
import { TEMPLATES } from "../templateModel";
import { ALL, useExplore } from "../useExplore";
import { AREAS, areaOf } from "./areas";
import { ChipBar } from "./ChipBar";
import { CollectionTile } from "./CollectionTile";
import { Shelf } from "./Shelf";
import { UseCaseCard } from "./UseCaseCard";

/** Where a signed-out visitor goes to start; the automation they picked comes with them. */
const SIGNUP_PATH = "/signup";

type Kind = "all" | "automations" | "apps";

const KINDS: { key: Kind; label: string }[] = [
  { key: "all", label: "All" },
  { key: "automations", label: "Automations" },
  { key: "apps", label: "Integrations" },
];

const GRID_CARDS = 9;
const APP_TILES = 12;

/** An app as the marketplace's own card takes it; the page it opens is the real one. */
function asCard(app: App): CommunityIntegration {
  return {
    integrationId: app.integrationId,
    name: app.name,
    description: app.description,
    category: app.category,
    iconUrl: app.iconUrl ?? null,
    slug: app.slug,
    creator: app.creator ?? null,
    cloneCount: app.cloneCount ?? 0,
    toolCount: app.toolCount ?? 0,
    tools: app.tools ?? [],
    publishedAt: app.publishedAt ?? null,
    source: app.source ?? undefined,
  };
}

/** The apps a set of automations works in, most used first. */
function appsIn(ids: string[][]): string[] {
  const counts = new Map<string, number>();
  for (const list of ids)
    for (const id of list) counts.set(id, (counts.get(id) ?? 0) + 1);
  return [...counts.entries()].sort((a, b) => b[1] - a[1]).map(([id]) => id);
}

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
      shape="pill"
      aria-expanded={isOpen}
      onPress={onToggle}
      className="h-9 min-w-0 text-[13px]"
    >
      {isOpen ? "Show fewer" : `Show all ${count}`}
    </GaiaButton>
  );
}

/**
 * Explore as one public catalogue of automations: things GAIA does on its own, and the
 * apps it works in, side by side. It reads the same signed in or out; only the
 * actions change, from "Use it" to "Get started", which carries the automation along.
 */
export function Editorial({ isSignedIn }: { isSignedIn: boolean }) {
  const explore = useExplore(TEMPLATES);
  const { filters, setFilters } = explore;
  const query = filters.query.trim();
  const [kind, setKind] = useState<Kind>("all");
  const [area, setArea] = useState<string | null>(null);
  const [allCards, setAllCards] = useState(false);
  const [allApps, setAllApps] = useState(false);
  const [composing, setComposing] = useState<string | null>(null);

  const caseCount = (id: string) =>
    TEMPLATES.filter((template) => template.integration_ids.includes(id))
      .length;
  const needle = query.toLowerCase();
  const apps = APPS.filter(
    (app) =>
      !needle ||
      `${app.name} ${app.description} ${categoryLabel(app.category)}`
        .toLowerCase()
        .includes(needle),
  ).sort(
    (a, b) =>
      Number(isByGaia(b)) - Number(isByGaia(a)) ||
      caseCount(b.integrationId) - caseCount(a.integrationId) ||
      a.name.localeCompare(b.name),
  );
  const openArea = AREAS.find((item) => item.id === area);
  const recipes = explore.results.filter(
    (template) => !openArea || areaOf(template.data.categories) === openArea,
  );
  const cards = allCards || query ? recipes : recipes.slice(0, GRID_CARDS);
  const tiles = allApps || query ? apps : apps.slice(0, APP_TILES);
  const showRecipes = kind !== "apps";
  const showApps = kind !== "automations";
  const isHome =
    kind === "all" && !query && !openArea && filters.category === ALL;
  // Your own automation: written in New task when signed in, after sign-up when not.
  const makeOwn = (sentence: string) =>
    isSignedIn
      ? setComposing(sentence)
      : window.location.assign(
          `${SIGNUP_PATH}?task=${encodeURIComponent(sentence)}`,
        );

  return (
    <div className="dark min-h-dvh w-full bg-primary-bg text-zinc-100 selection:bg-[#00364b] selection:text-accent">
      <main className="mx-auto w-full max-w-[66rem] px-6 pt-24 pb-32">
        <header className="flex flex-col gap-8 sm:flex-row sm:items-end sm:justify-between">
          <div className="space-y-2">
            <h1 className="text-[40px] leading-none font-semibold tracking-[-0.03em] text-white">
              Explore
            </h1>
            <p className="text-[17px] text-zinc-400">
              Set it up once. GAIA keeps doing it.
            </p>
          </div>
          <div className="flex shrink-0 gap-2">
            <GaiaButton
              variant="default-soft"
              shape="pill"
              onPress={() => makeOwn(query)}
              className="h-10"
            >
              Create your own
            </GaiaButton>
            {!isSignedIn && (
              <LinkButton
                href={SIGNUP_PATH}
                variant="primary"
                shape="pill"
                className="h-10 font-medium"
              >
                Get started free
              </LinkButton>
            )}
          </div>
        </header>

        <div className="mt-12 flex flex-col gap-3 sm:flex-row sm:items-center">
          <div className="w-80 shrink-0">
            <Segmented
              label="Kind"
              value={kind}
              options={KINDS}
              onChange={(next) => {
                setKind(next);
                setArea(null);
              }}
            />
          </div>
          <SearchField
            value={filters.query}
            onChange={(next) => setFilters({ query: next })}
            placeholder="Search"
            className="w-full sm:ml-auto sm:max-w-xs"
          />
        </div>

        <div className="mt-14 space-y-20">
          {isHome && (
            <Shelf id="collections" title="Collections">
              <div className="grid gap-3 sm:grid-cols-3">
                {AREAS.map((item) => {
                  const inArea = TEMPLATES.filter(
                    (data) => areaOf(data.categories) === item,
                  );
                  return (
                    <CollectionTile
                      key={item.id}
                      title={item.title}
                      apps={appsIn(inArea.map((data) => data.integration_ids))}
                      count={inArea.length}
                      onOpen={() => {
                        setKind("automations");
                        setArea(item.id);
                      }}
                    />
                  );
                })}
              </div>
            </Shelf>
          )}

          {showRecipes && (
            <Shelf
              id="recipes"
              title={openArea ? openArea.title : "Automations"}
              count={recipes.length}
              action={
                openArea && (
                  <GaiaButton
                    size="sm"
                    variant="quiet"
                    shape="pill"
                    tone="faint"
                    hoverTone="bright"
                    onPress={() => setArea(null)}
                    className="h-8 min-w-0 text-[13px]"
                  >
                    All collections
                  </GaiaButton>
                )
              }
            >
              {!query && (
                <ChipBar
                  categories={explore.categories.filter(
                    (category) =>
                      !openArea || openArea.categories.includes(category),
                  )}
                  value={filters.category}
                  onChange={(category) => setFilters({ category })}
                />
              )}
              <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {cards.map((template) => (
                  <li key={template.data.id} className="flex">
                    <UseCaseCard template={template} />
                  </li>
                ))}
              </ul>
              {!query && recipes.length > GRID_CARDS && (
                <ShowAll
                  isOpen={allCards}
                  count={recipes.length}
                  onToggle={() => setAllCards((open) => !open)}
                />
              )}
            </Shelf>
          )}

          {showApps && tiles.length > 0 && (
            <Shelf id="apps" title="Integrations" count={apps.length}>
              <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {tiles.map((app) => (
                  <li key={app.integrationId} className="flex">
                    <PublicIntegrationCard integration={asCard(app)} />
                  </li>
                ))}
              </ul>
              {!query && apps.length > APP_TILES && (
                <ShowAll
                  isOpen={allApps}
                  count={apps.length}
                  onToggle={() => setAllApps((open) => !open)}
                />
              )}
            </Shelf>
          )}

          <section className="flex flex-col items-center gap-5 rounded-3xl bg-zinc-900 px-6 py-14 text-center">
            <h2 className="text-[22px] font-semibold tracking-[-0.02em] text-zinc-50">
              Don't see it? Say it in a sentence.
            </h2>
            <GaiaButton
              variant="primary"
              shape="pill"
              onPress={() => makeOwn(query)}
              className="h-10 gap-2 font-medium"
            >
              <PlusSignIcon className="size-4" />
              Create your own
            </GaiaButton>
          </section>
        </div>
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

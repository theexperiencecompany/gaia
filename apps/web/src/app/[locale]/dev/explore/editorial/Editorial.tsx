"use client";

import { PlusSignIcon } from "@icons";
import { useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import { APPS, categoryLabel, isByGaia } from "../../marketplace/appModel";
import NewTaskModal from "../../tasks/NewTaskModal";
import Segmented from "../../tasks/Segmented";
import TaskSection from "../../tasks/TaskSection";
import { CategoryBar } from "../CategoryBar";
import { SearchField } from "../FilterFields";
import type { MyApps } from "../myApps";
import { TEMPLATES } from "../templateModel";
import { ALL, useExplore } from "../useExplore";
import { AppIndex } from "./AppIndex";
import { AREAS, areaOf } from "./areas";
import { CollectionTile } from "./CollectionTile";
import { UseCaseCard } from "./UseCaseCard";

/** Where a signed-out visitor goes to start; the recipe they picked comes with them. */
const SIGNUP_PATH = "/signup";

type Kind = "all" | "automations" | "apps";

const KINDS: { key: Kind; label: string }[] = [
  { key: "all", label: "All" },
  { key: "automations", label: "Automations" },
  { key: "apps", label: "Apps" },
];

const GRID_CARDS = 9;
const APP_TILES = 12;

/** The apps a set of recipes works in, most used first. */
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
      inset="tight"
      aria-expanded={isOpen}
      onPress={onToggle}
      className="mt-2 h-9 min-w-0 text-[13px]"
    >
      {isOpen ? "Show fewer" : `Show all ${count}`}
    </GaiaButton>
  );
}

/**
 * Explore as one public catalogue of recipes: things GAIA does on its own, and the
 * apps it works in, side by side. It reads the same signed in or out; only the
 * actions change, from "Use it" to "Get started", which carries the recipe along.
 */
export function Editorial({
  mine,
  isSignedIn,
}: {
  mine: MyApps;
  isSignedIn: boolean;
}) {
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
  const isConnected = (id: string) =>
    isSignedIn && mine.status[id] === "connected";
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
  // Your own recipe: written in New task when signed in, after sign-up when not.
  const makeOwn = (sentence: string) =>
    isSignedIn
      ? setComposing(sentence)
      : window.location.assign(
          `${SIGNUP_PATH}?task=${encodeURIComponent(sentence)}`,
        );

  return (
    <div className="dark min-h-dvh w-full bg-primary-bg text-zinc-100 selection:bg-[#00364b] selection:text-accent">
      <main className="mx-auto w-full max-w-[64rem] px-5 pt-20 pb-32">
        <header className="flex flex-col gap-6 px-2 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <p className="text-[15px] text-zinc-500">GAIA Recipes</p>
            <h1 className="mt-1 max-w-xl text-[32px] leading-tight font-semibold tracking-[-0.02em] text-white">
              Set it up once. GAIA keeps doing it.
            </h1>
          </div>
          <div className="flex shrink-0 gap-2">
            {!isSignedIn && (
              <LinkButton
                href={SIGNUP_PATH}
                variant="primary"
                className="h-10 font-medium"
              >
                Get started free
              </LinkButton>
            )}
            <GaiaButton
              variant="default-soft"
              onPress={() => makeOwn(query)}
              className="h-10"
            >
              Create your own
            </GaiaButton>
          </div>
        </header>

        <div className="mt-10 flex flex-col gap-3 px-2 sm:flex-row sm:items-center">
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
            placeholder="Search recipes and apps"
            className="w-full sm:ml-auto sm:max-w-sm"
          />
        </div>

        <div className="mt-10 space-y-14">
          {isHome && (
            <section aria-label="Collections" className="space-y-3">
              <h2 className="px-2 text-[17px] font-semibold text-zinc-50">
                Collections
              </h2>
              <div className="grid gap-2 px-2 sm:grid-cols-3">
                {AREAS.map((item) => {
                  const inArea = TEMPLATES.filter(
                    (data) => areaOf(data.categories) === item,
                  );
                  return (
                    <CollectionTile
                      key={item.id}
                      title={item.title}
                      description={item.description}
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
            </section>
          )}

          {showRecipes && (
            <TaskSection
              id="recipes"
              title={
                openArea ? openArea.title : query ? "Recipes" : "Automations"
              }
              count={recipes.length}
              description={openArea?.description}
              action={
                openArea && (
                  <GaiaButton
                    size="sm"
                    variant="quiet"
                    tone="faint"
                    hoverTone="bright"
                    inset="tight"
                    onPress={() => setArea(null)}
                    className="h-7 min-w-0 text-[13px]"
                  >
                    All collections
                  </GaiaButton>
                )
              }
            >
              {!query && (
                <div className="mb-3">
                  <CategoryBar
                    categories={explore.categories.filter(
                      (category) =>
                        !openArea || openArea.categories.includes(category),
                    )}
                    value={filters.category}
                    onChange={(category) => setFilters({ category })}
                  />
                </div>
              )}
              <ul className="grid gap-2 px-2 sm:grid-cols-2 lg:grid-cols-3">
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
            </TaskSection>
          )}

          {showApps && tiles.length > 0 && (
            <TaskSection
              id="apps"
              title="Apps"
              count={apps.length}
              description="Connect one and ask GAIA anything in it. Community apps are marked."
            >
              <AppIndex
                apps={tiles}
                caseCount={caseCount}
                connected={isConnected}
              />
              {!query && apps.length > APP_TILES && (
                <ShowAll
                  isOpen={allApps}
                  count={apps.length}
                  onToggle={() => setAllApps((open) => !open)}
                />
              )}
            </TaskSection>
          )}

          <section className="flex flex-col items-start gap-3 rounded-3xl bg-zinc-900 p-6 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <h2 className="text-[17px] font-semibold text-zinc-50">
                Looking for something else?
              </h2>
              <p className="text-sm text-zinc-400">
                Say it in a sentence and GAIA sets it up.
              </p>
            </div>
            <GaiaButton
              variant="primary"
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

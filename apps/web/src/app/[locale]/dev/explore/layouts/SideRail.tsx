"use client";

import { useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { cn } from "@/lib/utils";
import { AppRow } from "../../marketplace/AppRow";
import { isByGaia } from "../../marketplace/appModel";
import TaskSection from "../../tasks/TaskSection";
import { SearchField } from "../FilterFields";
import type { AppEntry } from "../myApps";
import { TemplateRow } from "../TemplateRow";
import type { Template } from "../templateModel";
import type { Catalogue } from "./useCatalogue";

type View =
  | {
      kind: "templates";
      id: string;
      title: string;
      description?: string;
      templates: Template[];
    }
  | {
      kind: "apps";
      id: string;
      title: string;
      description?: string;
      apps: AppEntry[];
    };

function RailItem({
  label,
  count,
  isSelected,
  onPress,
}: {
  label: string;
  count: number;
  isSelected: boolean;
  onPress: () => void;
}) {
  return (
    <GaiaButton
      variant="row"
      shape="md"
      aria-pressed={isSelected}
      onPress={onPress}
      className={cn(
        "h-8 w-full min-w-0 justify-between px-2 text-[13px]",
        isSelected ? "bg-white/[0.06] text-zinc-100" : "text-zinc-400",
      )}
    >
      <span className="truncate">{label}</span>
      <span className="text-xs tabular-nums text-zinc-500">{count}</span>
    </GaiaButton>
  );
}

function RailGroup({
  title,
  children,
}: {
  title: string;
  children: React.ReactNode;
}) {
  return (
    <div>
      <p className="px-2 pb-1 text-xs font-medium text-zinc-500">{title}</p>
      <div className="space-y-px">{children}</div>
    </div>
  );
}

/**
 * Layout B, a side rail like Notion's or Linear's settings: every place in Explore is
 * one line on the left with its count, and the right shows one list at a time.
 */
export function SideRail({ catalogue }: { catalogue: Catalogue }) {
  const { explore, apps, yours, ready } = catalogue;
  const searching = explore.filters.query.trim() !== "";
  const byCategory = (category: string) =>
    explore.results.filter((template) =>
      template.data.categories.includes(category),
    );

  const views: View[] = [
    {
      kind: "templates",
      id: "ready",
      title: "Ready to use",
      description: "Everything these need is already connected.",
      templates: ready,
    },
    ...explore.categories.map((category) => ({
      kind: "templates" as const,
      id: category,
      title: category,
      templates: byCategory(category),
    })),
    {
      kind: "apps",
      id: "yours",
      title: "Your apps",
      description: "Connected, needing you, or built by you.",
      apps: yours,
    },
    {
      kind: "apps",
      id: "gaia",
      title: "By GAIA",
      apps: apps.filter((entry) => isByGaia(entry.app)),
    },
    {
      kind: "apps",
      id: "community",
      title: "Community",
      description:
        "Apps people added to GAIA. Some ask for an access key from the app.",
      apps: apps.filter((entry) => !isByGaia(entry.app)),
    },
  ];
  const [selected, setSelected] = useState(
    ready.length > 0 ? "ready" : views[1].id,
  );
  const view = views.find((item) => item.id === selected) ?? views[0];
  const countOf = (item: View) =>
    item.kind === "apps" ? item.apps.length : item.templates.length;
  const item = (entry: View) => (
    <RailItem
      key={entry.id}
      label={entry.title}
      count={countOf(entry)}
      isSelected={!searching && entry.id === view.id}
      onPress={() => {
        explore.setFilters({ query: "" });
        setSelected(entry.id);
      }}
    />
  );

  return (
    <div className="dark min-h-dvh w-full bg-primary-bg text-zinc-100">
      <div className="mx-auto grid w-full max-w-[64rem] grid-cols-[14rem_1fr] gap-10 px-5 pt-16 pb-32">
        <aside className="sticky top-16 space-y-5 self-start">
          <h1 className="px-2 text-[22px] font-semibold tracking-[-0.02em] text-white">
            Explore
          </h1>
          <SearchField
            value={explore.filters.query}
            onChange={(query) => explore.setFilters({ query })}
            placeholder="Search"
            className="w-full"
          />
          <RailGroup title="Templates">
            {views.filter((entry) => entry.kind === "templates").map(item)}
          </RailGroup>
          <RailGroup title="Apps">
            {views.filter((entry) => entry.kind === "apps").map(item)}
          </RailGroup>
        </aside>
        <main className="min-w-0">
          {searching ? (
            <div className="space-y-11">
              <TaskSection
                id="search-templates"
                title="Templates"
                count={explore.results.length}
              >
                <ul>
                  {explore.results.map((template) => (
                    <TemplateRow key={template.data.id} template={template} />
                  ))}
                </ul>
              </TaskSection>
              <TaskSection id="search-apps" title="Apps" count={apps.length}>
                <ul>
                  {apps.map((entry) => (
                    <AppRow key={entry.app.integrationId} entry={entry} />
                  ))}
                </ul>
              </TaskSection>
            </div>
          ) : (
            <TaskSection
              id={view.id}
              title={view.title}
              count={countOf(view)}
              description={view.description}
            >
              <ul>
                {view.kind === "apps"
                  ? view.apps.map((entry) => (
                      <AppRow key={entry.app.integrationId} entry={entry} />
                    ))
                  : view.templates.map((template) => (
                      <TemplateRow key={template.data.id} template={template} />
                    ))}
              </ul>
            </TaskSection>
          )}
        </main>
      </div>
    </div>
  );
}

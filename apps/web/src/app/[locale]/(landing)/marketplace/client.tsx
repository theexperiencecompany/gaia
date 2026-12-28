"use client";

import { InputGroup, TextField } from "@heroui/react";
import { SearchIcon } from "@icons";
import {
  ALL_CATEGORIES,
  categoryOptions,
  getCategoryLabel,
} from "@shared/integrations";
import { useEffect, useMemo, useRef, useState } from "react";
import { EmptyState } from "@/components/shared/EmptyState";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { shapeVariants } from "@/components/shared/shape";
import { CategoryPanels } from "@/features/integrations/components/CategoryPanels";
import { CategoryRow } from "@/features/integrations/components/CategoryRow";
import { PublicIntegrationCard } from "@/features/integrations/components/PublicIntegrationCard";
import { useAddableApps } from "@/features/integrations/hooks/useAddableApps";
import { useCategoryParam } from "@/features/integrations/hooks/useCategoryParam";
import { categoryPanels } from "@/features/integrations/lib/categoryPanels";
import { asMarketplaceCard } from "@/features/integrations/lib/marketplaceCard";
import { marketplacePath } from "@/features/integrations/lib/marketplaceSlug";
import type { CommunityIntegration } from "@/features/integrations/types";

function matches(app: CommunityIntegration, category: string, words: string) {
  if (category !== ALL_CATEGORIES && app.category !== category) return false;
  return `${app.name} ${app.description}`.toLowerCase().includes(words);
}

/** Search and categories over the whole marketplace; a panel for every category until one is used. */
export function MarketplaceBrowser({
  integrations,
}: Readonly<{ integrations: readonly CommunityIntegration[] }>) {
  const [search, setSearch] = useState("");
  const [category, setCategory] = useCategoryParam();
  const filterRef = useRef<HTMLDivElement>(null);

  // Links to /marketplace?search=…: read here, so the page itself stays prerendered.
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    setSearch(params.get("search") ?? "");
  }, []);

  const words = search.trim().toLowerCase();
  const isBrowsing = words !== "" || category !== ALL_CATEGORIES;
  const more = useAddableApps({
    enabled: true,
    everything: true,
    searchQuery: search,
    selectedCategory: category,
  });
  const found = [
    ...integrations.filter((app) => matches(app, category, words)),
    ...more.apps.map(asMarketplaceCard),
  ];
  const categories = useMemo(
    () => categoryOptions([...integrations, ...more.categories]),
    [integrations, more.categories],
  );
  const total = more.categories.reduce(
    (sum, summary) => sum + summary.total,
    integrations.length,
  );

  const panels = useMemo(() => {
    const listed = integrations.map((app) => ({
      ...app,
      id: app.integrationId,
    }));
    const totals = new Map<string, number>();
    for (const { category: key } of listed)
      totals.set(key, (totals.get(key) ?? 0) + 1);
    for (const { category: key, total: count } of more.categories)
      totals.set(key, (totals.get(key) ?? 0) + count);
    const first = more.categories.flatMap((summary) =>
      summary.first.map((app) => ({ ...asMarketplaceCard(app), id: app.id })),
    );
    return categoryPanels([...listed, ...first], totals);
  }, [integrations, more.categories]);
  // A category is opened from far down the page: its list starts at the top.
  const showCategory = (next: string) => {
    setCategory(next);
    filterRef.current?.scrollIntoView({ block: "start" });
  };

  return (
    <>
      <TextField
        className="mx-auto w-full max-w-lg"
        aria-label="Search integrations"
        value={search}
        onChange={setSearch}
      >
        <InputGroup
          className={shapeVariants({ shape: "pill", className: "h-12" })}
        >
          <InputGroup.Prefix>
            <SearchIcon className="text-ink-muted" />
          </InputGroup.Prefix>
          <InputGroup.Input
            type="search"
            placeholder={`Search ${total} integrations`}
          />
        </InputGroup>
      </TextField>

      <div
        ref={filterRef}
        className="mt-10 mb-6 flex scroll-mt-24 justify-center"
      >
        <CategoryRow
          categories={categories.map(({ key }) => key)}
          selected={category}
        >
          {(key) => (
            <GaiaButton
              size="sm"
              variant={category === key ? "default-soft" : "ghost"}
              aria-pressed={category === key}
              onPress={() => setCategory(key)}
            >
              {getCategoryLabel(key)}
            </GaiaButton>
          )}
        </CategoryRow>
      </div>

      {isBrowsing ? (
        <>
          {found.length === 0 && !more.isSearching && (
            <EmptyState
              title="No app like that yet"
              description="Try fewer words, or another category."
            />
          )}
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {found.map((app) => (
              <PublicIntegrationCard
                key={app.integrationId}
                integration={app}
              />
            ))}
          </div>
          {more.hasNextPage && (
            <div className="mt-8 flex justify-center">
              <GaiaButton
                variant="default-soft"
                isPending={more.isFetchingNextPage}
                onPress={() => void more.fetchNextPage()}
              >
                Show more ({more.total - more.apps.length} left)
              </GaiaButton>
            </div>
          )}
        </>
      ) : (
        <CategoryPanels
          panels={panels}
          onShowAll={showCategory}
          hrefOf={(app) => marketplacePath(app.slug)}
        />
      )}
    </>
  );
}

"use client";

import { InputGroup, TextField } from "@heroui/react";
import { SearchIcon } from "@icons";
import { useEffect, useState } from "react";
import { EmptyState } from "@/components/shared/EmptyState";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { shapeVariants } from "@/components/shared/shape";
import { MarketplaceGroups } from "@/features/integrations/components/MarketplaceGroups";
import { PublicIntegrationCard } from "@/features/integrations/components/PublicIntegrationCard";
import {
  ALL_CATEGORIES,
  INTEGRATION_CATEGORIES,
} from "@/features/integrations/constants/categories";
import { marketplaceGroups } from "@/features/integrations/lib/marketplaceGroups";
import type { CommunityIntegration } from "@/features/integrations/types";

function matches(app: CommunityIntegration, category: string, words: string) {
  if (category !== ALL_CATEGORIES && app.category !== category) return false;
  return `${app.name} ${app.description}`.toLowerCase().includes(words);
}

/** Search and categories over the whole marketplace; the popular apps, grouped by work, until one is used. */
export function MarketplaceBrowser({
  integrations,
}: Readonly<{ integrations: readonly CommunityIntegration[] }>) {
  const [search, setSearch] = useState("");
  const [category, setCategory] = useState(ALL_CATEGORIES);
  const [isShowingAll, setIsShowingAll] = useState(false);

  // Links to /marketplace?search=…&category=…: read here, so the page itself stays prerendered.
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    setSearch(params.get("search") ?? "");
    setCategory(params.get("category") ?? ALL_CATEGORIES);
  }, []);

  const words = search.trim().toLowerCase();
  const isBrowsing =
    isShowingAll || words !== "" || category !== ALL_CATEGORIES;
  const found = integrations.filter((app) => matches(app, category, words));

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
            placeholder={`Search ${integrations.length} integrations`}
          />
        </InputGroup>
      </TextField>

      <div className="mt-10 mb-6 flex flex-wrap justify-center gap-1">
        {INTEGRATION_CATEGORIES.map(({ key, label }) => (
          <GaiaButton
            key={key}
            size="sm"
            variant={category === key ? "default-soft" : "ghost"}
            aria-pressed={category === key}
            onPress={() => setCategory(key)}
          >
            {label}
          </GaiaButton>
        ))}
      </div>

      {isBrowsing ? (
        <>
          <p className="mb-5 text-center text-sm text-ink-muted">
            {found.length} integration{found.length === 1 ? "" : "s"} found
          </p>
          {found.length === 0 && (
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
        </>
      ) : (
        <>
          <MarketplaceGroups groups={marketplaceGroups(integrations)} />
          <div className="mt-8 flex justify-center">
            <GaiaButton
              size="lg"
              variant="default-soft"
              onPress={() => setIsShowingAll(true)}
            >
              Show all {integrations.length}
            </GaiaButton>
          </div>
        </>
      )}
    </>
  );
}

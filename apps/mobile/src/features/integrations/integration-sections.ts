import type { MyIntegrationItem } from "@gaia/shared/api/generated";
import {
  byConnectionStateThenName,
  CREATED_BY_YOU,
  getCategoryLabel,
  type useIntegrationCatalog,
} from "@gaia/shared/integrations";
import { integrationConnectionState } from "@gaia/shared/utils";

export interface IntegrationSectionData {
  id: string;
  title?: string;
  integrations: MyIntegrationItem[];
}

const isStarted = ({ status }: MyIntegrationItem) =>
  integrationConnectionState(status) !== "disconnected";

/** The page top to bottom, each integration once: the ones in use, then what is left to connect. */
export function integrationSections(
  catalog: ReturnType<typeof useIntegrationCatalog>,
  isSearching: boolean,
): IntegrationSectionData[] {
  // A search keeps its own order, best match first.
  if (isSearching)
    return [
      {
        id: "found",
        integrations: catalog.isAllCategories
          ? catalog.filteredIntegrations
          : catalog.integrationsInSelectedCategory,
      },
    ];
  if (!catalog.isAllCategories)
    return [
      {
        id: "category",
        integrations: [...catalog.integrationsInSelectedCategory].sort(
          byConnectionStateThenName,
        ),
      },
    ];
  const shown = new Set<string>();
  const section = (
    id: string,
    title: string,
    integrations: MyIntegrationItem[],
  ): IntegrationSectionData => {
    const left = integrations.filter((item) => !shown.has(item.id));
    for (const item of left) shown.add(item.id);
    return { id, title, integrations: left };
  };
  return [
    section(
      "connected",
      "Connected",
      catalog.filteredIntegrations
        .filter(isStarted)
        .sort(byConnectionStateThenName),
    ),
    section("featured", "Featured", catalog.featuredIntegrations),
    section(CREATED_BY_YOU, "Created by you", catalog.createdByYouIntegrations),
    ...catalog.searchOrderedCategories.map((category) =>
      section(
        category,
        getCategoryLabel(category),
        catalog.integrationsByCategory[category] ?? [],
      ),
    ),
    // Added from the community, and not theirs.
    section("custom", "Community", catalog.filteredIntegrations),
  ].filter(({ integrations }) => integrations.length > 0);
}

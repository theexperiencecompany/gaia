import {
  ALL_CATEGORIES,
  getUniqueCategories,
  sortCategories,
} from "@shared/integrations";
import { useMemo } from "react";
import { isInMarketplace } from "../lib/inMarketplace";
import { useAddableApps } from "./useAddableApps";
import { useIntegrations } from "./useIntegrations";

/** Every category the marketplace inside the app has something in, in the order they are shown. */
export function useMarketplaceCategories({ enabled }: { enabled: boolean }) {
  const { integrations } = useIntegrations();
  const { categories } = useAddableApps({
    enabled,
    searchQuery: "",
    selectedCategory: ALL_CATEGORIES,
  });
  return useMemo(
    () =>
      sortCategories(
        getUniqueCategories([
          ...integrations.filter(isInMarketplace),
          ...categories,
        ]),
      ),
    [integrations, categories],
  );
}

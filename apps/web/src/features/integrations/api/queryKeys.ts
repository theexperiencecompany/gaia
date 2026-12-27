import type { QueryClient } from "@tanstack/react-query";

/**
 * Canonical React Query keys for integrations and tools.
 *
 * Use these instead of inline string-array keys so invalidation/refetch targets
 * stay consistent across hooks, pages, and components. Values match the keys
 * used elsewhere in the app (incl. mobile), so cache identity is preserved.
 *
 * The catalog (GET /integrations/me) carries each integration's one status;
 * per-integration tools are fetched on demand at GET /integrations/{id}/tools.
 */
export const integrationKeys = {
  /** Prefix — invalidating this busts the catalog and per-integration tools. */
  all: ["integrations"] as const,
  /** The personalized catalog, each integration with its status. */
  me: ["integrations", "me"] as const,
  /** Prefix of the apps still to add: outside `all`, as only adding or removing one changes them. */
  addable: ["addable-apps"] as const,
  /** Each category's apps still to add (GET /integrations/apps/categories). */
  addableAppCategories: (everything: boolean) =>
    ["addable-apps", "categories", everything] as const,
  /** The apps still to add, one search of them (GET /integrations/apps). */
  addableApps: (query: string, category: string | null, everything: boolean) =>
    ["addable-apps", "list", query, category, everything] as const,
  /** One integration's tools (GET /integrations/{id}/tools). */
  tools: (integrationId: string) =>
    ["integrations", integrationId, "tools"] as const,
  /** The accounts connected to one integration (GET /integrations/{id}/accounts). */
  accounts: (integrationId: string) =>
    ["integrations", integrationId, "accounts"] as const,
  /** The user's CLI sign-in for one connector (GET /integrations/{id}/cli-login). */
  cliLogin: (integrationId: string) =>
    ["integrations", integrationId, "cli-login"] as const,
};

export const toolKeys = {
  /** Prefix — invalidating this busts the unified workspace tools list. */
  all: ["tools"] as const,
  /** The unified workspace tools list (GET /tools). */
  available: ["tools", "available"] as const,
};

/**
 * Refetch everything an integration change can move: the catalog, per-integration
 * tools and the workspace tool list (the composer's '/' menu). Called on every
 * user mutation's success and by the status listener; both stay.
 */
export function invalidateIntegrationCaches(queryClient: QueryClient): void {
  void queryClient.invalidateQueries({ queryKey: integrationKeys.all });
  void queryClient.invalidateQueries({ queryKey: toolKeys.all });
}

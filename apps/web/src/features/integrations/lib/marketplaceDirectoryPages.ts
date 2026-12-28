import type { WrittenPage } from "@shared/api/generated";
import type { CommunityIntegration } from "@/features/integrations/types";
import {
  type HubPage,
  hubPagePath,
  paginateSections,
} from "@/lib/hubPagination";

export const MARKETPLACE_PATH = "/marketplace";

/** What the directory shows of an integration: a link to its page, and for agents what it does. */
export type DirectoryEntry = Pick<
  CommunityIntegration,
  "slug" | "name" | "description"
>;

function byName(integrations: readonly DirectoryEntry[]): DirectoryEntry[] {
  return [...integrations].sort((a, b) => a.name.localeCompare(b.name));
}

/** Community entries named like a native integration read "<Name> MCP", so no two directory links share text but not a destination. */
function distinctFromNative(
  community: readonly CommunityIntegration[],
  native: readonly CommunityIntegration[],
): CommunityIntegration[] {
  const nativeNames = new Set(native.map((integration) => integration.name));
  return community.map((integration) =>
    nativeNames.has(integration.name)
      ? { ...integration, name: `${integration.name} MCP` }
      : integration,
  );
}

/** The written pages that are not already listed as a built-in integration's. */
function beyondNative(
  written: readonly WrittenPage[],
  native: readonly CommunityIntegration[],
): DirectoryEntry[] {
  const nativeIds = new Set(native.map((app) => app.integrationId));
  return written.flatMap(({ integrationId, name, description }) =>
    nativeIds.has(integrationId)
      ? []
      : [{ slug: integrationId, name, description }],
  );
}

/** The marketplace directory's pages: GAIA's own integrations, every other app with a page, then the community's, each A to Z. */
export function marketplaceDirectoryPages(
  native: readonly CommunityIntegration[],
  community: readonly CommunityIntegration[],
  written: readonly WrittenPage[],
): HubPage<DirectoryEntry>[] {
  return paginateSections(
    [
      { id: "directory-native", label: "Built by GAIA", items: byName(native) },
      {
        id: "directory-apps",
        label: "More apps",
        items: byName(beyondNative(written, native)),
      },
      {
        id: "directory-community",
        label: "Community",
        items: byName(distinctFromNative(community, native)),
      },
    ].filter((section) => section.items.length > 0),
  );
}

/** The directory page and column listing an integration; the hub itself for one the directory has not picked up yet. */
export function marketplaceDirectoryHref(
  pages: readonly HubPage<DirectoryEntry>[],
  slug: string,
): string {
  for (const hubPage of pages) {
    const section = hubPage.sections.find((candidate) =>
      candidate.items.some((integration) => integration.slug === slug),
    );
    if (section) {
      return `${hubPagePath(MARKETPLACE_PATH, hubPage.page)}#${section.id}`;
    }
  }
  return MARKETPLACE_PATH;
}

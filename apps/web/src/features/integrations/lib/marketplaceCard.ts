import type { MyIntegrationItem } from "@shared/api/generated";
import type { CommunityIntegration } from "@/features/integrations/types";

/** An app beyond the built-in ones, as the public marketplace lists every integration. */
export function asMarketplaceCard(
  app: Pick<
    MyIntegrationItem,
    | "id"
    | "slug"
    | "name"
    | "description"
    | "category"
    | "iconUrl"
    | "toolCount"
    | "source"
    | "creator"
    | "cloneCount"
    | "publishedAt"
  >,
): CommunityIntegration {
  return {
    integrationId: app.id,
    slug: app.slug ?? app.id,
    name: app.name,
    description: app.description,
    category: app.category,
    iconUrl: app.iconUrl ?? null,
    cloneCount: app.cloneCount ?? 0,
    toolCount: app.toolCount ?? 0,
    tools: [],
    publishedAt: app.publishedAt ?? null,
    creator: app.creator ?? null,
    source: app.source,
  };
}

import type { MyIntegrationItem } from "@shared/api/generated";
import type { CommunityIntegration } from "@/features/integrations/types";

/** An app beyond the built-in ones, as the public marketplace lists every integration. */
export function asMarketplaceCard(
  app: Pick<
    MyIntegrationItem,
    "id" | "name" | "description" | "category" | "iconUrl" | "toolCount"
  >,
): CommunityIntegration {
  return {
    integrationId: app.id,
    slug: app.id,
    name: app.name,
    description: app.description,
    category: app.category,
    iconUrl: app.iconUrl ?? null,
    cloneCount: 0,
    toolCount: app.toolCount ?? 0,
    tools: [],
    publishedAt: null,
    creator: null,
    source: "platform",
  };
}

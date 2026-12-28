import type { SimilarApp } from "@shared/api/generated";
import type {
  CommunityIntegration,
  PublicIntegrationResponse,
} from "@/features/integrations/types";
import { itemsAfter } from "@/lib/circularNeighbours";

/** How many related integrations a marketplace page links. */
export const RELATED_INTEGRATIONS_LIMIT = 6;

type Placed = Pick<CommunityIntegration, "slug" | "category">;

function categoryFirst<T extends Placed>(
  items: readonly T[],
  category: string,
): T[] {
  return [
    ...items.filter((item) => item.category === category),
    ...items.filter((item) => item.category !== category),
  ];
}

/**
 * The integrations a marketplace page links as related, each list starting after
 * the current one so pages link their neighbours. A native page links natives,
 * its category first. A community page links the next community page, then its
 * category's community siblings, then natives, so a lone category is still linked.
 */
export function relatedIntegrations<T extends Placed>(
  current: Placed,
  native: readonly T[],
  community: readonly T[],
  limit: number = RELATED_INTEGRATIONS_LIMIT,
): T[] {
  const nativeIndex = native.findIndex((item) => item.slug === current.slug);
  if (nativeIndex >= 0) {
    return categoryFirst(itemsAfter(native, nativeIndex), current.category)
      .filter((item) => item.slug !== current.slug)
      .slice(0, limit);
  }
  const following = itemsAfter(
    community,
    community.findIndex((item) => item.slug === current.slug),
  );
  const pool = [
    ...following.slice(0, 1),
    ...following.filter((item) => item.category === current.category),
    ...categoryFirst(native, current.category),
  ];
  return [...new Map(pool.map((item) => [item.slug, item])).values()]
    .filter((item) => item.slug !== current.slug)
    .slice(0, limit);
}

/** The apps a marketplace page links as similar: the API's matches by what the apps do, else its neighbours. */
export function similarApps(
  current: PublicIntegrationResponse,
  native: readonly CommunityIntegration[],
  community: readonly CommunityIntegration[],
): readonly SimilarApp[] {
  return current.similar?.length
    ? current.similar
    : relatedIntegrations(current, native, community);
}

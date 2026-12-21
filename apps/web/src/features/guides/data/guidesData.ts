/**
 * Guide pages data — the top-level `/{slug}` assistant guides.
 *
 * Per-slug entries live in `apps/web/public/data/guides/{slug}.json`; `_slugs.json`
 * is the live set, which the `[guide]` route, the sitemap, the feed and llms.txt all read.
 */

import { getFeatureEntry, getFeatureSlugs } from "@/lib/feature-data";
import type { GuideData } from "./guidesData.types";

const FEATURE = "guides";

/** Load a guide; a listed slug whose data file is missing is a build error, not a 404. */
export async function getGuide(slug: string): Promise<GuideData> {
  const guide = await getFeatureEntry<GuideData>(FEATURE, slug);
  if (!guide) {
    throw new Error(`Missing guide data: public/data/${FEATURE}/${slug}.json`);
  }
  return guide;
}

/** Slugs of the live guide pages. */
export async function getAllGuideSlugs(): Promise<string[]> {
  return getFeatureSlugs(FEATURE);
}

/** Every live guide, in `_slugs.json` order. */
export async function getAllGuides(): Promise<GuideData[]> {
  return Promise.all((await getAllGuideSlugs()).map(getGuide));
}

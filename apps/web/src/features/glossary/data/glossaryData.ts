/**
 * Glossary terms — `/learn/[slug]`
 *
 * Per-slug entries live in `apps/web/public/data/glossary/{slug}.json`,
 * which is the source. At Cloudflare runtime they are fetched via the ASSETS binding instead of being bundled
 * into handler.mjs.
 */

import {
  getAllFeatureEntries,
  getFeatureEntry,
  getFeatureSlugs,
} from "@/lib/feature-data";

export interface GlossaryTerm {
  slug: string;
  term: string;
  metaTitle: string;
  metaDescription: string;
  definition: string;
  extendedDescription: string;
  keywords: string[];
  category: string;
  howGaiaUsesIt: string;
  relatedTerms: string[];
  faqs: Array<{ question: string; answer: string }>;
  /** Slugs of comparison pages that are genuinely related to this term (e.g. tools that implement the concept). */
  relatedComparisons?: string[];
  /** Slugs of /automate combos that demonstrate the term (only on terms about connecting or automating tools). */
  relatedAutomations?: string[];
  /** Slug of the root guide that targets the same query with product intent; linked so the two pages do not compete. */
  relatedGuide?: string;
}

const FEATURE = "glossary";

export async function getGlossaryTerm(
  slug: string,
): Promise<GlossaryTerm | undefined> {
  return getFeatureEntry<GlossaryTerm>(FEATURE, slug);
}

export async function getAllGlossaryTermSlugs(): Promise<string[]> {
  return getFeatureSlugs(FEATURE);
}

export async function getAllGlossaryTerms(): Promise<GlossaryTerm[]> {
  return getAllFeatureEntries<GlossaryTerm>(FEATURE);
}

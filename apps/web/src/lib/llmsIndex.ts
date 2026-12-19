/** The public page index behind /llms.txt and /llms-full.txt, built from the same data getters as the sitemap. */

import { getAllAlternatives } from "@/features/alternatives/data/alternativesData";
import { getAllComparisons } from "@/features/comparisons/data/comparisonsData";
import { getAllGlossaryTerms } from "@/features/glossary/data/glossaryData";
import { getAllGuides } from "@/features/guides/data/guidesData";
import { getAllCombos } from "@/features/integrations/data/combosData";
import { FEATURES } from "@/features/landing/data/featuresData";
import { getAllPersonas } from "@/features/personas/data/personasData";
import { MARKETING_PAGES } from "@/lib/marketingPages";
import { siteConfig } from "@/lib/seo";

const BASE_URL = siteConfig.url;

/** One public page in the llms.txt index. */
export interface LlmsEntry {
  name: string;
  url: string;
  notes?: string;
}

const STATIC_PAGES: LlmsEntry[] = MARKETING_PAGES.map((page) => ({
  name: page.title,
  url: `${BASE_URL}${page.path}`,
  notes: page.description,
}));

/** A titled group of pages, sorted by name. */
export interface LlmsSection {
  readonly heading: string;
  readonly entries: readonly LlmsEntry[];
}

function section(heading: string, entries: LlmsEntry[]): LlmsSection {
  return {
    heading,
    entries: [...entries].sort((a, b) => a.name.localeCompare(b.name)),
  };
}

/** Every public page with a markdown variant, grouped as llms.txt and llms-full.txt list them. */
export async function getLlmsSections(): Promise<LlmsSection[]> {
  const [guides, terms, comparisons, alternatives, combos, personas] =
    await Promise.all([
      getAllGuides(),
      getAllGlossaryTerms(),
      getAllComparisons(),
      getAllAlternatives(),
      getAllCombos(),
      getAllPersonas(),
    ]);

  // _slugs.json is the live page set: consolidated victims are excluded
  // there (they 308 via canonical-redirects.mjs), so no marker filtering here.
  const learn = terms.map(
    (term): LlmsEntry => ({
      name: term.metaTitle,
      url: `${BASE_URL}/learn/${term.slug}`,
      notes: term.metaDescription,
    }),
  );

  const compare = comparisons.map(
    (comparison): LlmsEntry => ({
      name: comparison.metaTitle,
      url: `${BASE_URL}/compare/${comparison.slug}`,
      notes: comparison.metaDescription,
    }),
  );

  const alternativeTo = alternatives.map(
    (alternative): LlmsEntry => ({
      name: alternative.metaTitle,
      url: `${BASE_URL}/alternative-to/${alternative.slug}`,
      notes: alternative.metaDescription,
    }),
  );

  const automate = combos.map(
    (combo): LlmsEntry => ({
      name: combo.metaTitle,
      url: `${BASE_URL}/automate/${combo.slug}`,
      notes: combo.metaDescription,
    }),
  );

  const whoUses = personas.map(
    (persona): LlmsEntry => ({
      name: persona.metaTitle,
      url: `${BASE_URL}/for/${persona.slug}`,
      notes: persona.metaDescription,
    }),
  );

  const features = FEATURES.map(
    (feature): LlmsEntry => ({
      name: feature.metaTitle,
      url: `${BASE_URL}/features/${feature.slug}`,
      notes: feature.tagline,
    }),
  );

  const guidePages = guides.map(
    (guide): LlmsEntry => ({
      name: guide.metaTitle,
      url: `${BASE_URL}/${guide.slug}`,
      notes: guide.metaDescription,
    }),
  );

  return [
    section("Main pages", STATIC_PAGES),
    section("Guides", guidePages),
    section("Features", features),
    section("Learn: AI glossary", learn),
    section("Compare: GAIA vs alternatives", compare),
    section("Switch to GAIA", alternativeTo),
    section("Automate: connect your tools", automate),
    section("Who GAIA helps", whoUses),
  ];
}

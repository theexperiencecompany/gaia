import { getLocale } from "next-intl/server";
import { cache } from "react";
import { loadFeatureTranslations } from "@/i18n/loadFeatureTranslations";
import type { SponsoredPlacementData } from "@/types/features/sponsoredTypes";
import {
  type AlternativeData,
  getAllAlternatives,
  getAlternative,
} from "./alternativesData";

type TranslationOverrides = Partial<
  Pick<
    AlternativeData,
    | "name"
    | "tagline"
    | "metaTitle"
    | "metaDescription"
    | "keywords"
    | "painPoints"
    | "whyPeopleLook"
    | "gaiaReplaces"
    | "gaiaAdvantages"
    | "migrationSteps"
    | "faqs"
    | "comparisonRows"
  >
> & {
  /** Only the words change per locale; the sponsor, its link and logo come from the base entry. */
  readonly sponsoredPlacement?: Pick<
    SponsoredPlacementData,
    "label" | "tagline" | "paragraphs" | "links"
  >;
};

function translated(
  base: AlternativeData,
  overrides: TranslationOverrides | undefined,
): AlternativeData {
  if (!overrides) return base;
  const { sponsoredPlacement, ...rest } = overrides;
  return {
    ...base,
    ...rest,
    ...(base.sponsoredPlacement &&
      sponsoredPlacement && {
        sponsoredPlacement: {
          ...base.sponsoredPlacement,
          ...sponsoredPlacement,
        },
      }),
  };
}

async function loadAlternativeTranslations(
  localeOverride?: string,
): Promise<Record<string, TranslationOverrides>> {
  const locale = localeOverride ?? (await getLocale());
  return loadFeatureTranslations<Record<string, TranslationOverrides>>(
    locale,
    "alternatives",
  );
}

/** Wrapped with React.cache() for per-request deduplication between generateMetadata and page component */
export const getTranslatedAlternative = cache(
  async (
    slug: string,
    locale?: string,
  ): Promise<AlternativeData | undefined> => {
    const [base, translations] = await Promise.all([
      getAlternative(slug),
      loadAlternativeTranslations(locale),
    ]);
    if (!base) return undefined;
    return translated(base, translations[slug]);
  },
);

export async function getTranslatedAlternatives(
  locale?: string,
): Promise<AlternativeData[]> {
  const [all, translations] = await Promise.all([
    getAllAlternatives(),
    loadAlternativeTranslations(locale),
  ]);
  return all.map((alt) => translated(alt, translations[alt.slug]));
}

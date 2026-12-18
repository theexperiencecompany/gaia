import type { getTranslations } from "next-intl/server";
import { BrandIcon } from "@/components/seo/BrandIcon";
import { LinkCard } from "@/components/seo/LinkCard";
import { SiteLink } from "@/components/seo/SiteLink";
import {
  type ComparisonCategoryGroup,
  comparisonCategoryPath,
} from "@/features/comparisons/data/comparisonCategories";
import type { ComparisonData } from "@/features/comparisons/data/comparisonsData";
import type { PersonaData } from "@/features/personas/data/personasData";

type Translator = Awaited<ReturnType<typeof getTranslations>>;

interface CompareLinkSectionsProps {
  readonly name: string;
  readonly alternativeHref: string | null;
  readonly category: ComparisonCategoryGroup<ComparisonData>;
  /** The comparisons hub page that lists this comparison. */
  readonly hubHref: string;
  readonly relatedComparisons: readonly ComparisonData[];
  readonly relatedPersonas: readonly PersonaData[];
  readonly t: Translator;
}

export function CompareRelatedSections({
  name,
  alternativeHref,
  category,
  relatedComparisons,
  relatedPersonas,
  t,
}: CompareLinkSectionsProps) {
  return (
    <>
      {alternativeHref && (
        <section className="mb-16 border-t border-zinc-800 pt-8">
          <p className="text-sm text-zinc-500">
            {t("comparisons.looking_for_alternative", { name })}{" "}
            <SiteLink
              href={alternativeHref}
              className="text-zinc-400 underline underline-offset-2 hover:text-zinc-200"
            >
              {t("comparisons.see_complete_guide")} &rarr;{" "}
              {t("comparisons.best_alternative_year", { name })}
            </SiteLink>
          </p>
        </section>
      )}

      {relatedComparisons.length > 0 && (
        <section className="mb-16">
          <h2 className="mb-6 text-3xl font-semibold text-white">
            {t("comparisons.compare_more_tools", { category: category.label })}
          </h2>
          <div className="grid gap-4 sm:grid-cols-3">
            {relatedComparisons.map((comp) => (
              <SiteLink
                key={comp.slug}
                href={`/compare/${comp.slug}`}
                className="group rounded-2xl bg-zinc-800 p-5 transition-colors hover:bg-zinc-700/50"
              >
                <h3 className="mb-1 flex items-center gap-2 text-base font-medium text-white group-hover:text-accent">
                  <BrandIcon
                    name={comp.name}
                    domain={comp.domain}
                    slug={comp.slug}
                    size={18}
                    decorative
                  />
                  <span>{t("comparisons.gaia_vs", { name: comp.name })}</span>
                </h3>
                <p className="text-xs text-zinc-400">{comp.tagline}</p>
              </SiteLink>
            ))}
          </div>
          <SiteLink
            href={comparisonCategoryPath(category.slug)}
            className="mt-4 inline-block text-sm text-zinc-400 underline underline-offset-2 hover:text-zinc-200"
          >
            {t("comparisons.all_category_comparisons", {
              count: category.items.length,
              category: category.label,
            })}
          </SiteLink>
        </section>
      )}

      {relatedPersonas.length > 0 && (
        <section className="mb-16">
          <h2 className="mb-6 text-3xl font-semibold text-white">
            {t("comparisons.gaia_for_role")}
          </h2>
          <div className="grid gap-4 sm:grid-cols-3">
            {relatedPersonas.map((persona) => (
              <SiteLink
                key={persona.slug}
                href={`/for/${persona.slug}`}
                className="group rounded-2xl bg-zinc-800 p-5 transition-colors hover:bg-zinc-700/50"
              >
                <h3 className="mb-2 text-base font-medium text-white group-hover:text-accent">
                  {t("comparisons.gaia_for_persona", { role: persona.role })}
                </h3>
                <p className="line-clamp-2 text-xs leading-relaxed text-zinc-400">
                  {persona.metaDescription}
                </p>
              </SiteLink>
            ))}
          </div>
        </section>
      )}
    </>
  );
}

export function CompareExploreMore({
  name,
  hubHref,
  t,
}: Pick<CompareLinkSectionsProps, "name" | "hubHref" | "t">) {
  return (
    <section className="mb-16">
      <h2 className="mb-6 text-3xl font-semibold text-white">
        {t("common.explore_more")}
      </h2>
      <div className="grid gap-4 sm:grid-cols-3">
        <LinkCard
          href={hubHref}
          title={t("comparisons.hub_title")}
          description={t("comparisons.hub_subtitle")}
          clamp
        />
        <LinkCard
          href="/learn"
          title={t("comparisons.ai_glossary")}
          description={t("comparisons.ai_glossary_desc", { name })}
        />
        <LinkCard
          href="/for"
          title={t("comparisons.gaia_for_role")}
          description={t("comparisons.gaia_for_role_desc")}
        />
      </div>
    </section>
  );
}

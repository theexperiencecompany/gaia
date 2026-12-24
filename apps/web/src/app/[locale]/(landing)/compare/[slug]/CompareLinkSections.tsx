import { surfaceVariants } from "@shared/cards/surface";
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
        <section className="mb-16 border-t border-line pt-8">
          <p className="text-sm text-ink-faint">
            {t("comparisons.looking_for_alternative", { name })}{" "}
            <SiteLink
              href={alternativeHref}
              className="text-ink-muted underline underline-offset-2 hover:text-ink"
            >
              {t("comparisons.see_complete_guide")} &rarr;{" "}
              {t("comparisons.best_alternative_year", { name })}
            </SiteLink>
          </p>
        </section>
      )}

      {relatedComparisons.length > 0 && (
        <section className="mb-16">
          <h2 className="mb-6 text-3xl font-semibold text-ink-strong">
            {t("comparisons.compare_more_tools", { category: category.label })}
          </h2>
          <div className="grid gap-4 sm:grid-cols-3">
            {relatedComparisons.map((comp) => (
              <SiteLink
                key={comp.slug}
                href={`/compare/${comp.slug}`}
                className={surfaceVariants({
                  className: "group transition-colors hover:bg-card-hover",
                })}
              >
                <h3 className="mb-1 flex items-center gap-2 text-base font-semibold text-ink-strong group-hover:text-accent">
                  <BrandIcon
                    name={comp.name}
                    slug={comp.slug}
                    size={18}
                    decorative
                  />
                  <span>{t("comparisons.gaia_vs", { name: comp.name })}</span>
                </h3>
                <p className="text-xs text-ink-muted">{comp.tagline}</p>
              </SiteLink>
            ))}
          </div>
          <SiteLink
            href={comparisonCategoryPath(category.slug)}
            className="mt-4 inline-block text-sm text-ink-muted underline underline-offset-2 hover:text-ink"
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
          <h2 className="mb-6 text-3xl font-semibold text-ink-strong">
            {t("comparisons.gaia_for_role")}
          </h2>
          <div className="grid gap-4 sm:grid-cols-3">
            {relatedPersonas.map((persona) => (
              <SiteLink
                key={persona.slug}
                href={`/for/${persona.slug}`}
                className={surfaceVariants({
                  className: "group transition-colors hover:bg-card-hover",
                })}
              >
                <h3 className="mb-2 text-base font-semibold text-ink-strong group-hover:text-accent">
                  {t("comparisons.gaia_for_persona", { role: persona.role })}
                </h3>
                <p className="line-clamp-2 text-xs leading-relaxed text-ink-muted">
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
      <h2 className="mb-6 text-3xl font-semibold text-ink-strong">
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

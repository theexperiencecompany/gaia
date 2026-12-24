import { surfaceVariants } from "@shared/cards/surface";
import type { getTranslations } from "next-intl/server";
import { SiteLink } from "@/components/seo/SiteLink";
import { VersusLogos } from "@/components/seo/VersusLogos";
import type { AlternativeData } from "@/features/alternatives/data/alternativesData";
import type { ComparisonData } from "@/features/comparisons/data/comparisonsData";

type Translator = Awaited<ReturnType<typeof getTranslations>>;

interface AlternativeRelatedLinksProps {
  readonly t: Translator;
  readonly relatedAlternatives: readonly AlternativeData[];
  readonly relatedComparisons: readonly ComparisonData[];
}

/** Related alternative and comparison cards at the end of an alternative article. */
export function AlternativeRelatedLinks({
  t,
  relatedAlternatives,
  relatedComparisons,
}: AlternativeRelatedLinksProps) {
  return (
    <>
      {relatedAlternatives.length > 0 && (
        <section className="mb-16">
          <h2 className="mb-6 text-3xl font-semibold text-ink-strong">
            {t("alternatives.more_alternatives")}
          </h2>
          <div className="grid gap-4 sm:grid-cols-3">
            {relatedAlternatives.map((alt) => (
              <SiteLink
                key={alt.slug}
                href={`/alternative-to/${alt.slug}`}
                className={surfaceVariants({
                  className:
                    "group flex flex-col gap-3 transition-colors hover:bg-card-hover",
                })}
              >
                <VersusLogos name={alt.name} slug={alt.slug} loading="lazy" />
                <h3 className="text-base font-semibold text-ink-strong group-hover:text-accent">
                  {t("alternatives.best_alternative", { name: alt.name })}
                </h3>
                <p className="text-xs text-ink-muted">{alt.tagline}</p>
              </SiteLink>
            ))}
          </div>
        </section>
      )}

      {relatedComparisons.length >= 1 && (
        <section className="mb-16">
          <h2 className="mb-6 text-3xl font-semibold text-ink-strong">
            {t("alternatives.people_also_consider")}
          </h2>
          <div className="grid gap-4 sm:grid-cols-3">
            {relatedComparisons.map((comp) => (
              <SiteLink
                key={comp.slug}
                href={`/compare/${comp.slug}`}
                className={surfaceVariants({
                  className:
                    "group flex flex-col gap-3 transition-colors hover:bg-card-hover",
                })}
              >
                <VersusLogos name={comp.name} slug={comp.slug} loading="lazy" />
                <h3 className="text-base font-semibold text-ink-strong group-hover:text-accent">
                  {t("alternatives.gaia_vs_name", { name: comp.name })}
                </h3>
                <p className="text-xs text-ink-muted">{comp.tagline}</p>
              </SiteLink>
            ))}
          </div>
        </section>
      )}
    </>
  );
}

import { surfaceVariants } from "@shared/cards/surface";
import { getTranslations } from "next-intl/server";

import { BrandIcon } from "@/components/seo/BrandIcon";
import { SiteLink } from "@/components/seo/SiteLink";
import { getTranslatedComparison } from "@/features/comparisons/data/getTranslatedComparison";
import { canonicalHref } from "@/lib/canonicalLinks";

interface RelatedComparisonsGridProps {
  readonly heading: string;
  readonly slugs: readonly string[];
}

/** Cards linking the comparisons a page relates to, each at its live URL and deduplicated after consolidation. */
export async function RelatedComparisonsGrid({
  heading,
  slugs,
}: RelatedComparisonsGridProps) {
  const [t, comparisons] = await Promise.all([
    getTranslations("comparisons"),
    Promise.all(slugs.map((slug) => getTranslatedComparison(slug))),
  ]);
  const cards = new Map<
    string,
    { name: string; tagline: string; domain: string; slug: string }
  >();
  for (const comparison of comparisons) {
    if (comparison === undefined) continue;
    const href = canonicalHref(`/compare/${comparison.slug}`);
    if (!cards.has(href)) {
      cards.set(href, {
        name: comparison.name,
        tagline: comparison.tagline,
        domain: comparison.domain,
        slug: comparison.slug,
      });
    }
  }
  if (cards.size === 0) return null;

  return (
    <section className="mb-16">
      <h2 className="title-section mb-6">{heading}</h2>
      <div className="grid gap-4 sm:grid-cols-3">
        {[...cards].map(([href, comparison]) => (
          <SiteLink
            key={href}
            href={href}
            className={surfaceVariants({
              className:
                "rounded-[2rem] group transition-colors hover:bg-card-hover",
            })}
          >
            <h3 className="mb-1 flex items-center gap-2 text-base font-medium text-ink-strong group-hover:text-accent">
              <BrandIcon
                name={comparison.name}
                slug={comparison.slug}
                size={18}
                decorative
              />
              <span>{t("gaia_vs", { name: comparison.name })}</span>
            </h3>
            <p className="text-xs text-ink-muted">{comparison.tagline}</p>
          </SiteLink>
        ))}
      </div>
    </section>
  );
}

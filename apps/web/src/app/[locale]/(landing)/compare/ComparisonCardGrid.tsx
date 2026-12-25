import { surfaceVariants } from "@shared/cards/surface";
import { BrandIcon } from "@/components/seo/BrandIcon";
import { SiteLink } from "@/components/seo/SiteLink";
import type { ComparisonData } from "@/features/comparisons/data/comparisonsData";
import { hubCardLoading } from "@/lib/hubPagination";

type ComparisonCardData = Pick<
  ComparisonData,
  "slug" | "name" | "domain" | "tagline" | "description"
>;

/** Cards linking /compare pages, each led by the tool's own logo. */
export function ComparisonCardGrid({
  comparisons,
  vsLabel,
  headingLevel,
  section,
}: {
  readonly comparisons: readonly ComparisonCardData[];
  readonly vsLabel: (name: string) => string;
  /** h2 where the cards sit directly under the page h1, h3 under a section heading. */
  readonly headingLevel: "h2" | "h3";
  /** The grid's place among the page's sections: the first one's first row opens in view. */
  readonly section: number;
}) {
  const Heading = headingLevel;
  return (
    <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
      {comparisons.map((comparison, index) => (
        <SiteLink
          key={comparison.slug}
          href={`/compare/${comparison.slug}`}
          className={surfaceVariants({
            size: "lg",
            className:
              "group flex flex-col gap-3 rounded-[2rem] p-6 transition-colors hover:bg-card-hover",
          })}
        >
          <BrandIcon
            name={comparison.name}
            slug={comparison.slug}
            size={48}
            decorative
            loading={hubCardLoading(section, index)}
          />
          <Heading className="text-lg font-medium text-ink-strong transition-colors group-hover:text-accent">
            {vsLabel(comparison.name)}
          </Heading>
          <p className="text-sm text-ink-faint">{comparison.tagline}</p>
          <p className="line-clamp-2 text-sm leading-relaxed text-ink-muted">
            {comparison.description}
          </p>
        </SiteLink>
      ))}
    </div>
  );
}

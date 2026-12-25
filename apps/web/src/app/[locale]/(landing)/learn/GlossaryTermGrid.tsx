import { surfaceVariants } from "@shared/cards/surface";
import { SiteLink } from "@/components/seo/SiteLink";
import type { GlossaryTerm } from "@/features/glossary/data/glossaryData";

/** Cards linking /learn term pages: the term over its definition, one level under the heading above the grid. */
export function GlossaryTermGrid({
  terms,
  headingLevel,
}: {
  readonly terms: readonly Pick<GlossaryTerm, "slug" | "term" | "definition">[];
  readonly headingLevel: "h2" | "h3";
}) {
  const Heading = headingLevel;
  return (
    <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
      {terms.map((term) => (
        <SiteLink
          key={term.slug}
          href={`/learn/${term.slug}`}
          className={surfaceVariants({
            size: "lg",
            className:
              "rounded-[2rem] group flex flex-col gap-2 transition-colors hover:bg-card-hover",
          })}
        >
          <Heading className="mb-2 text-lg font-semibold text-ink-strong transition-colors group-hover:text-accent">
            {term.term}
          </Heading>
          <p className="line-clamp-3 text-sm leading-relaxed text-ink-muted">
            {term.definition}
          </p>
        </SiteLink>
      ))}
    </div>
  );
}

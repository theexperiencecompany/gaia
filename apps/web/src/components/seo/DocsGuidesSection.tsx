import { surfaceVariants } from "@shared/cards/surface";
import type { DocsGuideLink } from "@/lib/docs-links";

interface DocsGuidesSectionProps {
  readonly heading: string;
  readonly guides: readonly DocsGuideLink[];
  readonly headingClassName?: string;
}

/**
 * "Guides in the Docs" related-links section shared by the programmatic
 * marketing templates. Renders nothing when the slug has no mapped guides.
 */
export default function DocsGuidesSection({
  heading,
  guides,
  headingClassName = "mb-6 text-3xl font-semibold text-ink-strong",
}: DocsGuidesSectionProps) {
  if (guides.length === 0) {
    return null;
  }
  return (
    <section className="mb-16">
      <h2 className={headingClassName}>{heading}</h2>
      <div className="grid gap-4 sm:grid-cols-2">
        {guides.map((guide) => (
          <a
            key={guide.url}
            href={guide.url}
            className={surfaceVariants({
              className:
                "rounded-[2rem] group transition-colors hover:bg-card-hover",
            })}
          >
            <h3 className="mb-2 text-lg font-medium text-ink-strong transition-colors group-hover:text-accent">
              {guide.title}
            </h3>
            <p className="text-sm leading-relaxed text-ink-muted">
              docs.heygaia.io
            </p>
          </a>
        ))}
      </div>
    </section>
  );
}

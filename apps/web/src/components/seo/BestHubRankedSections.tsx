import { BrandIcon } from "./BrandIcon";
import type { HubEntry } from "./bestAssistantHubData";
import { PickCard, SponsoredTag } from "./PickCard";

export function BestHubRunnersUp({
  entries,
}: {
  readonly entries: readonly HubEntry[];
}) {
  const totalCount = entries.length + 1;

  return (
    <section className="mb-16">
      <h2 className="mb-6 text-3xl font-semibold text-ink-strong">
        The {entries.length} runners-up, in order
      </h2>
      <ol className="mb-10 space-y-2 text-ink-muted">
        {entries.map((entry, index) => (
          <li
            key={entry.slug}
            className="flex flex-wrap items-baseline gap-x-2"
          >
            <span className="text-ink-faint">{index + 2}.</span>
            <span className="inline-flex items-center gap-2">
              <BrandIcon
                name={entry.name}
                slug={entry.slug}
                size={16}
                decorative
              />
              <a
                href={`#pick-${entry.slug}`}
                className="underline underline-offset-2 hover:text-ink"
              >
                {entry.name}
              </a>
            </span>
            {entry.sponsoredLabel && (
              <SponsoredTag label={entry.sponsoredLabel} />
            )}
          </li>
        ))}
      </ol>

      <div className="space-y-10">
        {entries.map((entry, index) => (
          <PickCard
            key={entry.slug}
            id={`pick-${entry.slug}`}
            name={entry.name}
            slug={entry.slug}
            tagline={entry.tagline}
            paragraphs={entry.paragraphs}
            links={entry.links}
            rankLabel={`#${index + 2} of ${totalCount}`}
            sponsoredLabel={entry.sponsoredLabel}
            headingLevel="h3"
          />
        ))}
      </div>
    </section>
  );
}

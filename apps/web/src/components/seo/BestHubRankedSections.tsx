import { SparklesIcon } from "@icons";
import Link from "next/link";
import { BrandIcon } from "./BrandIcon";
import type { HubEntry } from "./bestAssistantHubData";

const LINK_CLASS =
  "text-zinc-300 underline underline-offset-2 hover:text-white";

/** The disclosure next to a paid entry's name, wherever the entry appears. */
export function SponsoredTag({ label }: { readonly label: string }) {
  return (
    <span className="inline-flex items-center gap-1 text-xs font-medium text-zinc-500">
      <SparklesIcon aria-hidden className="size-3.5" />
      {label}
    </span>
  );
}

interface EntryCardProps {
  readonly entry: HubEntry;
  readonly rank: number;
  readonly totalCount: number;
}

function EntryCard({ entry, rank, totalCount }: EntryCardProps) {
  return (
    <section
      id={`pick-${entry.slug}`}
      className="scroll-mt-32 rounded-3xl bg-zinc-800 p-8"
    >
      <p className="mb-1 flex items-center gap-3 text-sm text-zinc-500">
        <span>
          #{rank} of {totalCount}
        </span>
        {entry.sponsoredLabel && <SponsoredTag label={entry.sponsoredLabel} />}
      </p>
      <h3 className="mb-1 flex items-center gap-2.5 text-2xl font-semibold text-white">
        <BrandIcon name={entry.name} slug={entry.slug} size={24} decorative />
        <span>{entry.name}</span>
      </h3>
      <p className="mb-4 text-sm text-zinc-500">{entry.tagline}</p>
      <div className="mb-6 space-y-4 leading-relaxed text-zinc-300">
        {entry.paragraphs.map((paragraph) => (
          <p key={paragraph}>{paragraph}</p>
        ))}
      </div>
      <div className="flex flex-wrap gap-x-6 gap-y-2 text-sm">
        {entry.links.map((link) =>
          link.sponsored ? (
            <a
              key={link.href}
              href={link.href}
              target="_blank"
              rel="sponsored noopener noreferrer"
              className={LINK_CLASS}
            >
              {link.label}
            </a>
          ) : (
            <Link key={link.href} href={link.href} className={LINK_CLASS}>
              {link.label}
            </Link>
          ),
        )}
      </div>
    </section>
  );
}

export function BestHubRunnersUp({
  entries,
}: {
  readonly entries: readonly HubEntry[];
}) {
  const totalCount = entries.length + 1;

  return (
    <section className="mb-16">
      <h2 className="mb-6 text-3xl font-semibold text-white">
        The {entries.length} runners-up, in order
      </h2>
      <ol className="mb-10 space-y-2 text-zinc-400">
        {entries.map((entry, index) => (
          <li
            key={entry.slug}
            className="flex flex-wrap items-baseline gap-x-2"
          >
            <span className="text-zinc-500">{index + 2}.</span>
            <span className="inline-flex items-center gap-2">
              <BrandIcon
                name={entry.name}
                slug={entry.slug}
                size={16}
                decorative
              />
              <a
                href={`#pick-${entry.slug}`}
                className="underline underline-offset-2 hover:text-zinc-200"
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
          <EntryCard
            key={entry.slug}
            entry={entry}
            rank={index + 2}
            totalCount={totalCount}
          />
        ))}
      </div>
    </section>
  );
}

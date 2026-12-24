import { BrandIcon } from "@/components/seo/BrandIcon";
import ComparisonTable from "@/components/seo/ComparisonTable";
import type { BestHubConfigProps } from "./BestHubSections";
import type { HubEntry } from "./bestAssistantHubData";
import { SponsoredTag } from "./PickCard";

export function BestHubIntro({ config }: BestHubConfigProps) {
  return (
    <section className="mb-16 space-y-5 text-lg leading-relaxed text-ink-body">
      {config.intro}
    </section>
  );
}

export function BestHubTable({
  config,
  entries,
}: BestHubConfigProps & { readonly entries: readonly HubEntry[] }) {
  return (
    <section className="mb-16">
      <h2 className="mb-6 text-3xl font-semibold text-ink-strong">
        {config.tableTitle}
      </h2>
      <ComparisonTable
        ariaLabel={config.tableAriaLabel}
        columns={[
          {
            key: "rank",
            label: "#",
            headerClassName: "text-ink-faint",
            cellClassName: "font-medium text-ink-body",
          },
          {
            key: "assistant",
            label: "Assistant",
            headerClassName: "text-accent",
            cellClassName: "font-medium text-ink-strong",
          },
          {
            key: "bestFor",
            label: "Best for",
            headerClassName: "text-ink-faint",
            cellClassName: "text-ink-body",
          },
          {
            key: "take",
            label: "The short version",
            headerClassName: "text-ink-faint",
            cellClassName: "text-ink-muted",
          },
        ]}
        rows={[
          {
            rank: "1",
            assistant: (
              <span className="flex items-center gap-2">
                <BrandIcon
                  name="GAIA"
                  slug="gaia"
                  size={20}
                  loading="eager"
                  decorative
                />
                <span>GAIA (our pick)</span>
              </span>
            ),
            bestFor: config.gaiaBestFor,
            take: config.gaiaTake,
          },
          ...entries.map((entry, index) => ({
            rank: String(index + 2),
            assistant: (
              <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
                <BrandIcon
                  name={entry.name}
                  slug={entry.slug}
                  size={20}
                  loading={index === 0 ? "eager" : "lazy"}
                  decorative
                />
                <span>{entry.name}</span>
                {entry.sponsoredLabel && (
                  <SponsoredTag label={entry.sponsoredLabel} />
                )}
              </span>
            ),
            bestFor: entry.bestFor,
            take: entry.take,
          })),
        ]}
      />
    </section>
  );
}

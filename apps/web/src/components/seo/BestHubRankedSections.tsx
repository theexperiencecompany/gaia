import Link from "next/link";
import { BrandIcon } from "./BrandIcon";
import type { RankedPick } from "./bestAssistantHubData";
import type { SponsoredPlacementData } from "./SponsoredPlacement";
import { SponsoredPlacement } from "./SponsoredPlacement";

interface RankedPickCardProps {
  readonly pick: RankedPick;
  readonly rank: number;
  readonly totalCount: number;
}

function RankedPickCard({ pick, rank, totalCount }: RankedPickCardProps) {
  return (
    <section
      id={`pick-${pick.data.slug}`}
      className="scroll-mt-32 rounded-3xl bg-zinc-800 p-8"
    >
      <p className="mb-1 text-sm text-zinc-500">
        #{rank} of {totalCount}
      </p>
      <h3 className="mb-1 flex items-center gap-2.5 text-2xl font-semibold text-white">
        <BrandIcon
          name={pick.data.name}
          domain={pick.data.domain}
          slug={pick.data.slug}
          size={24}
          decorative
        />
        <span>{pick.data.name}</span>
      </h3>
      <p className="mb-4 text-sm text-zinc-500">{pick.data.tagline}</p>
      <p className="mb-4 leading-relaxed text-zinc-300">
        {pick.data.description}
      </p>
      <p className="mb-6 leading-relaxed text-zinc-400">{pick.data.verdict}</p>
      <div className="flex flex-wrap gap-x-6 gap-y-2 text-sm">
        <Link
          href={pick.compareHref}
          className="text-zinc-300 underline underline-offset-2 hover:text-white"
        >
          GAIA vs {pick.data.name}: full comparison
        </Link>
        {pick.alternativeHref && (
          <Link
            href={pick.alternativeHref}
            className="text-zinc-300 underline underline-offset-2 hover:text-white"
          >
            Best {pick.data.name} alternative guide
          </Link>
        )}
      </div>
    </section>
  );
}

export function BestHubRunnersUp({
  ranked,
  sponsoredPlacement,
}: {
  readonly ranked: readonly RankedPick[];
  readonly sponsoredPlacement?: SponsoredPlacementData;
}) {
  const totalCount = ranked.length + 1;

  return (
    <section className="mb-16">
      <h2 className="mb-6 text-3xl font-semibold text-white">
        The {ranked.length} runners-up, in order
      </h2>
      <ol className="mb-10 space-y-2 text-zinc-400">
        {ranked.map((pick, index) => (
          <li key={pick.data.slug}>
            <span className="mr-2 text-zinc-500">{index + 2}.</span>
            <span className="inline-flex items-center gap-2">
              <BrandIcon
                name={pick.data.name}
                domain={pick.data.domain}
                slug={pick.data.slug}
                size={16}
                decorative
              />
              <a
                href={`#pick-${pick.data.slug}`}
                className="underline underline-offset-2 hover:text-zinc-200"
              >
                {pick.data.name}
              </a>
            </span>
          </li>
        ))}
        {sponsoredPlacement && (
          <li>
            <SponsoredPlacement
              placement={sponsoredPlacement}
              rank={ranked.length + 2}
              variant="list"
            />
          </li>
        )}
      </ol>

      <div className="space-y-10">
        {ranked.map((pick, index) => (
          <RankedPickCard
            key={pick.data.slug}
            pick={pick}
            rank={index + 2}
            totalCount={totalCount}
          />
        ))}
      </div>
    </section>
  );
}

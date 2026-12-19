import {
  getAllAlternatives,
  getAlternative,
} from "@/features/alternatives/data/alternativesData";
import {
  type ComparisonData,
  getAllComparisons,
  getComparison,
} from "@/features/comparisons/data/comparisonsData";
import { canonicalHref, isRedirectedPath } from "@/lib/canonicalLinks";
import type { BestHubConfig, SponsoredPick } from "./bestAssistantHubConfig";

interface HubEntryLink {
  readonly href: string;
  readonly label: string;
  readonly sponsored: boolean;
}

/** One row of the ranking after GAIA, as the table, the runners-up list, the cards and the markdown render it. */
export interface HubEntry {
  readonly slug: string;
  readonly name: string;
  readonly tagline: string;
  readonly paragraphs: readonly string[];
  readonly bestFor: string;
  readonly take: string;
  readonly links: readonly HubEntryLink[];
  /** Set only on a paid entry: the disclosure shown next to its name. */
  readonly sponsoredLabel?: string;
}

export interface RankedPick {
  readonly data: ComparisonData;
  readonly compareHref: string;
  readonly alternativeHref: string | undefined;
}

async function loadRankedPick(slug: string): Promise<RankedPick | undefined> {
  const data = await getComparison(slug);
  if (!data) return undefined;
  const alternative = await getAlternative(slug);
  const compareHref = canonicalHref(`/compare/${slug}`);
  const alternativePath = `/alternative-to/${slug}`;
  return {
    data,
    compareHref,
    alternativeHref:
      alternative !== undefined &&
      !isRedirectedPath(alternativePath) &&
      alternativePath !== compareHref
        ? alternativePath
        : undefined,
  };
}

function rankedEntry(pick: RankedPick, config: BestHubConfig): HubEntry {
  const { data } = pick;
  return {
    slug: data.slug,
    name: data.name,
    tagline: data.tagline,
    paragraphs: [data.description, data.verdict],
    bestFor: config.bestFor[data.slug] ?? data.tagline,
    take: config.shortVersion[data.slug] ?? data.tagline,
    links: [
      {
        href: pick.compareHref,
        label: `GAIA vs ${data.name}: full comparison`,
        sponsored: false,
      },
      ...(pick.alternativeHref
        ? [
            {
              href: pick.alternativeHref,
              label: `Best ${data.name} alternative guide`,
              sponsored: false,
            },
          ]
        : []),
    ],
  };
}

function sponsoredEntry(pick: SponsoredPick): HubEntry {
  return {
    slug: pick.slug,
    name: pick.name,
    tagline: pick.tagline,
    paragraphs: pick.paragraphs,
    bestFor: pick.bestFor,
    take: pick.take,
    links: pick.links.map((link) => ({ ...link, sponsored: true })),
    sponsoredLabel: pick.label,
  };
}

/** The ranking after GAIA, with a sponsored pick placed at its rank. */
function hubEntries(
  ranked: readonly RankedPick[],
  config: BestHubConfig,
): HubEntry[] {
  const entries = ranked.map((pick) => rankedEntry(pick, config));
  const sponsored = config.sponsoredPick;
  if (sponsored) {
    if (sponsored.rank < 2 || sponsored.rank > entries.length + 2) {
      throw new Error(
        `${config.pagePath}: sponsored rank ${sponsored.rank} is outside 2-${entries.length + 2}`,
      );
    }
    entries.splice(sponsored.rank - 2, 0, sponsoredEntry(sponsored));
  }
  return entries;
}

function byName<T extends { readonly name: string }>(items: readonly T[]): T[] {
  return [...items].sort((a, b) => a.name.localeCompare(b.name));
}

export async function loadBestHubData(config: BestHubConfig) {
  const [picks, allComparisons, allAlternatives] = await Promise.all([
    Promise.all(config.rankedSlugs.map(loadRankedPick)),
    getAllComparisons(),
    getAllAlternatives(),
  ]);

  const ranked: RankedPick[] = [];
  const missingSlugs: string[] = [];
  picks.forEach((pick, index) => {
    const slug = config.rankedSlugs[index];
    if (pick === undefined) {
      missingSlugs.push(slug);
    } else {
      ranked.push(pick);
    }
  });
  if (missingSlugs.length > 0) {
    throw new Error(
      `${config.pagePath}: missing comparison data for slugs: ${missingSlugs.join(", ")}`,
    );
  }

  const poolSlugs = new Set(config.rankedSlugs);
  const inPool = <T extends { readonly slug: string }>(item: T) =>
    poolSlugs.has(item.slug);

  return {
    ranked,
    entries: hubEntries(ranked, config),
    listedComparisons: byName(allComparisons.filter(inPool)),
    listedAlternatives: byName(allAlternatives.filter(inPool)),
  };
}

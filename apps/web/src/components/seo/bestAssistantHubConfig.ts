import type { ReactNode } from "react";
import type { SponsoredPlacementData } from "@/components/seo/SponsoredPlacement";
import { fillCurrentYear } from "@/lib/feature-data";
import { generatePageMetadata } from "@/lib/seo";

export interface BestHubUseCase {
  readonly heading: string;
  readonly body: ReactNode;
}

export interface BestHubConfig {
  readonly pagePath: string;
  readonly pageTitle: string;
  readonly pageDescription: string;
  readonly keywords: string[];
  readonly breadcrumbName: string;
  readonly heading: string;
  readonly subheading: string;
  readonly intro: ReactNode;
  readonly tableAriaLabel: string;
  readonly tableTitle: string;
  readonly gaiaBestFor: string;
  readonly gaiaTake: string;
  readonly pickBody: string;
  /** Where to read more about GAIA for this job: the head-to-head, the switch guide, the product guide. */
  readonly pickLinks: readonly {
    readonly href: string;
    readonly label: string;
  }[];
  /** Slugs in rank order, GAIA excluded. Each must resolve via getComparison. */
  readonly rankedSlugs: readonly string[];
  readonly bestFor: Record<string, string>;
  readonly shortVersion: Record<string, string>;
  /** Sections answering the query's variants (by use, by device), rendered after the pick. */
  readonly useCaseSections?: readonly BestHubUseCase[];
  readonly faqs: Array<{ question: string; answer: string }>;
  readonly comparisonsTitle: string;
  readonly alternativesTitle: string;
  /** Paid placement, rendered after the ranked picks and kept out of the ranking. */
  readonly sponsoredPlacement?: SponsoredPlacementData;
}

export function generateBestHubMetadata(
  config: Pick<
    BestHubConfig,
    "pageTitle" | "pageDescription" | "pagePath" | "keywords"
  >,
) {
  return generatePageMetadata({
    title: fillCurrentYear(config.pageTitle),
    description: config.pageDescription,
    path: config.pagePath,
    markdown: true,
    keywords: config.keywords.map(fillCurrentYear),
  });
}

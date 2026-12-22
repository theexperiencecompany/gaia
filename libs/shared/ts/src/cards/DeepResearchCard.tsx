import {
  Accordion,
  accordionVariants,
  Box,
  ExternalLink,
  Heading,
  TabPanels,
  Text,
} from "@card-kit";
import { InternetIcon, LinkBackwardIcon, SearchIcon } from "@icons";
import { useState } from "react";
import type { DeepResearchResults, EnhancedWebResult } from "../chat";
import { SearchResultsCard } from "./SearchResultsCard";
import { safeUrl } from "./safeUrl";

const accordionStyles = accordionVariants({ density: "compact" });

interface DeepResearchCardProps {
  deep_research_results: DeepResearchResults;
}

export function DeepResearchCard({
  deep_research_results,
}: DeepResearchCardProps) {
  const [isExpanded, setIsExpanded] = useState(true);
  const { original_search, enhanced_results, metadata } = deep_research_results;

  return (
    <Box className="w-full">
      <Accordion
        className="w-full max-w-(--breakpoint-sm)"
        defaultExpandedKeys={["1"]}
        onExpandedChange={(keys) => setIsExpanded(keys.has("1"))}
      >
        <Accordion.Item id="1" className="w-screen max-w-(--breakpoint-sm)">
          <Accordion.Heading>
            <Accordion.Trigger
              aria-label="Deep Research Results"
              className={accordionStyles.trigger()}
            >
              <Box className="h-full w-fit rounded-lg bg-white/10 p-1 px-3 text-sm font-medium transition-colors hover:bg-white/20">
                {isExpanded
                  ? "Hide Deep research Results"
                  : "Show Deep research Results"}
              </Box>
              <Accordion.Indicator className={accordionStyles.indicator()} />
            </Accordion.Trigger>
          </Accordion.Heading>
          <Accordion.Panel>
            <Box className={accordionStyles.content()}>
              <TabPanels
                aria-label="Deep Research Results"
                tabs={[
                  ...(enhanced_results?.length
                    ? [
                        {
                          id: "enhanced",
                          label: "Enhanced Results",
                          content: (
                            <EnhancedWebResults results={enhanced_results} />
                          ),
                        },
                      ]
                    : []),
                  ...(original_search
                    ? [
                        {
                          id: "original",
                          label: "Original Search",
                          icon: <SearchIcon className="h-4 w-4" />,
                          content: (
                            <SearchResultsCard
                              search_results={original_search}
                            />
                          ),
                        },
                      ]
                    : []),
                  ...(metadata
                    ? [
                        {
                          id: "metadata",
                          label: "Search Info",
                          icon: <InternetIcon />,
                          content: <SearchMetadata metadata={metadata} />,
                        },
                      ]
                    : []),
                ]}
              />
            </Box>
          </Accordion.Panel>
        </Accordion.Item>
      </Accordion>
    </Box>
  );
}

interface EnhancedWebResultsProps {
  results: EnhancedWebResult[];
}

function EnhancedWebResults({ results }: EnhancedWebResultsProps) {
  return (
    <Box className="space-y-4">
      {results.map((result) => (
        <Box
          key={result.url}
          className="rounded-2xl bg-zinc-800 p-4 shadow-md transition-shadow hover:shadow-lg"
        >
          <Heading className="truncate text-sm font-medium text-accent">
            <ExternalLink href={result.url} className="hover:text-white">
              {result.title}
            </ExternalLink>
          </Heading>

          <Box className="mb-2 flex flex-wrap items-center gap-x-4 text-sm text-zinc-400">
            <Box className="flex items-center gap-1">
              <LinkBackwardIcon width={13} height={13} />
              <ExternalLink
                href={result.url}
                className="max-w-xs truncate hover:text-accent hover:underline"
              >
                {safeUrl(result.url)?.hostname ?? result.url}
              </ExternalLink>
            </Box>
          </Box>
        </Box>
      ))}
    </Box>
  );
}

interface SearchMetadataProps {
  metadata: {
    total_content_size?: number;
    elapsed_time?: number;
    query?: string;
  };
}

function SearchMetadata({ metadata }: SearchMetadataProps) {
  return (
    <Box className="rounded-lg bg-zinc-800 p-4">
      <Heading className="text-base mb-2 font-medium text-accent">
        Search Statistics
      </Heading>
      <Box className="space-y-2 text-sm">
        {metadata.query && (
          <Box className="flex items-center justify-between">
            <Text className="text-zinc-400">Search Query:</Text>
            <Text className="font-medium">{metadata.query}</Text>
          </Box>
        )}
        {metadata.elapsed_time != null && metadata.elapsed_time > 0 && (
          <Box className="flex items-center justify-between">
            <Text className="text-zinc-400">Processing Time:</Text>
            <Text className="font-medium">
              {metadata.elapsed_time.toFixed(2)} seconds
            </Text>
          </Box>
        )}
        {metadata.total_content_size != null &&
          metadata.total_content_size > 0 && (
            <Box className="flex items-center justify-between">
              <Text className="text-zinc-400">Content Size:</Text>
              <Text className="font-medium">
                {(metadata.total_content_size / 1024).toFixed(2)} KB
              </Text>
            </Box>
          )}
      </Box>
    </Box>
  );
}

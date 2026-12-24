import { Box, TabPanels, Text } from "@card-kit";
import { SearchIcon } from "@icons";
import type { DeepResearchResults } from "../chat";
import { CollapsibleList } from "./CollapsibleList";
import { LinkRows } from "./LinkRows";
import { SearchResultsCard } from "./SearchResultsCard";

interface DeepResearchCardProps {
  deep_research_results: DeepResearchResults;
}

export function DeepResearchCard({
  deep_research_results: { original_search, enhanced_results = [], metadata },
}: Readonly<DeepResearchCardProps>) {
  const sources = (
    <Box className="space-y-2">
      <LinkRows links={enhanced_results} />
      {metadata?.query && (
        <Text className="block px-3 text-xs text-ink-faint">
          Searched for {metadata.query}
          {metadata.elapsed_time
            ? ` in ${metadata.elapsed_time.toFixed(1)} seconds`
            : ""}
        </Text>
      )}
    </Box>
  );
  if (!original_search && enhanced_results.length === 0) return null;
  return (
    <CollapsibleList
      icon={<SearchIcon width={20} height={20} />}
      count={enhanced_results.length}
      label="Research source"
    >
      {original_search ? (
        <TabPanels
          aria-label="Deep research results"
          tabs={[
            { id: "sources", label: "Read in full", content: sources },
            {
              id: "search",
              label: "First search",
              content: <SearchResultsCard search_results={original_search} />,
            },
          ]}
        />
      ) : (
        sources
      )}
    </CollapsibleList>
  );
}

import type {
  ConnectorToolEntry,
  MyIntegrationItem,
} from "@shared/api/generated";
import {
  type IntegrationToolEntry,
  integrationToolEntries,
} from "@shared/integrations";
import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";

import { integrationQueries } from "../api/queries";

export interface UseIntegrationToolsReturn {
  tools: IntegrationToolEntry[];
  mentionNames: string[];
  /** A connector's commands or endpoints, grouped by the server; empty for any other integration. */
  connectorTools: ConnectorToolEntry[];
  isLoading: boolean;
}

/**
 * Tools belonging to one integration, with readable display labels
 * (formatted, category-prefix-stripped). Fetched on demand from
 * GET /integrations/{id}/tools. `mentionNames` is the deduped label list
 * driving `@` mention autocomplete in custom instructions.
 */
export const useIntegrationTools = (
  integration: MyIntegrationItem,
  categoryPrefix?: string,
): UseIntegrationToolsReturn => {
  const { data, isLoading } = useQuery(
    integrationQueries.tools(integration.id),
  );

  const { tools, mentionNames } = useMemo(() => {
    const entries = integrationToolEntries(data?.tools ?? [], categoryPrefix);

    const mentionNames = Array.from(
      new Set(
        entries.flatMap((entry) =>
          entry.mentionLabel ? [entry.mentionLabel] : [],
        ),
      ),
    );

    return { tools: entries, mentionNames };
  }, [data, categoryPrefix]);

  return {
    tools,
    mentionNames,
    connectorTools: data?.connectorTools ?? [],
    isLoading,
  };
};

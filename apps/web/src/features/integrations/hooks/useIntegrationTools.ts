import type {
  ConnectorToolEntry,
  MyIntegrationItem,
} from "@shared/api/generated";
import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { formatToolName, toTitleCase } from "@/features/chat/utils/chatUtils";

import { integrationQueries } from "../api/queries";
import { escapeRegExp } from "../utils/toolMentions";

export interface IntegrationToolEntry {
  name: string;
  /** The row's label: the tool's, plus the argument value a per-value rule covers. */
  label: string;
  /** The tool's own label, which `@` mentions offer once per tool. */
  mentionLabel: string;
  destructive: boolean;
  /** The server's HIL key for this tool's approval override; sent back unchanged. */
  approvalKey: string;
}

/**
 * A rule the server keeps per argument value (its `rule_value`, e.g. `send`)
 * names that value after the tool's label, so each row says what it allows.
 */
function ruleLabel(
  label: string,
  ruleValue: string | null | undefined,
): string {
  return ruleValue ? `${label}: ${toTitleCase(ruleValue)}` : label;
}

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
    const prefixRegex = categoryPrefix
      ? new RegExp(`^${escapeRegExp(categoryPrefix)}\\s*`, "i")
      : null;

    const entries: IntegrationToolEntry[] = (data?.tools ?? []).map((tool) => {
      const formatted = formatToolName(tool.name);
      const stripped = prefixRegex
        ? formatted.replace(prefixRegex, "").trim()
        : formatted;
      // Stripping a category prefix can leave a lowercase leading character
      // (e.g. removing "Gmail" from "Gmailsearch" yields "search"), so
      // re-apply Title Case to guarantee every word starts uppercase.
      const label = toTitleCase(stripped || formatted);
      return {
        name: tool.name,
        label: ruleLabel(label, tool.rule_value),
        mentionLabel: label,
        destructive: tool.destructive ?? false,
        approvalKey: tool.approval_key,
      };
    });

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

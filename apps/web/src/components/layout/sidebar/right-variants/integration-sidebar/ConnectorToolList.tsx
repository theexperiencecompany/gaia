"use client";

import type {
  ConnectorToolEntry,
  ConnectorToolGroup,
} from "@shared/api/generated";
import { useQueryClient } from "@tanstack/react-query";

import { TruncatedText } from "@/components/shared/TruncatedText";
import { integrationKeys } from "@/features/integrations/api/queryKeys";
import { useHilPreferences } from "@/features/settings/hooks/useHilPreferences";
import { ToolChip } from "./ToolChip";

const GROUPS: { group: ConnectorToolGroup; title: string }[] = [
  { group: "runs_freely", title: "Runs without asking" },
  { group: "asks_first", title: "Asks first" },
  { group: "always_allowed", title: "Always allowed" },
];

interface ConnectorToolListProps {
  integrationId: string;
  tools: ConnectorToolEntry[];
}

/** A connector's commands or endpoints in the groups the server sent; an always-allowed one can be revoked. */
export function ConnectorToolList({
  integrationId,
  tools,
}: ConnectorToolListProps) {
  const queryClient = useQueryClient();
  const { clearToolApproval } = useHilPreferences();

  const revoke = (approvalKey: string) =>
    clearToolApproval(approvalKey, () =>
      queryClient.invalidateQueries({
        queryKey: integrationKeys.tools(integrationId),
      }),
    );

  return (
    <div className="flex flex-col gap-4">
      {GROUPS.map(({ group, title }) => {
        const rows = tools.filter((tool) => tool.group === group);
        if (rows.length === 0) return null;
        return (
          <section key={group} aria-label={title}>
            <h3 className="mb-1.5 text-xs font-medium text-ink-faint">
              {title}
            </h3>
            <div className="flex flex-wrap gap-2">
              {rows.map(({ name, command, approval_key: approvalKey }) => (
                <ToolChip
                  key={`${group}:${name}`}
                  onRemove={
                    group === "always_allowed" && approvalKey
                      ? () => revoke(approvalKey)
                      : undefined
                  }
                  removeLabel={`Revoke always allowed for ${name}`}
                >
                  <TruncatedText
                    fullText={command ? `${name} (${command})` : undefined}
                  >
                    {name}
                  </TruncatedText>
                </ToolChip>
              ))}
            </div>
          </section>
        );
      })}
    </div>
  );
}

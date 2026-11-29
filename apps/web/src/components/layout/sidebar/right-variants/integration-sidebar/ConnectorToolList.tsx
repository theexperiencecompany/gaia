"use client";

import { Cancel01Icon } from "@icons";
import type {
  ConnectorToolEntry,
  ConnectorToolGroup,
} from "@shared/api/generated";
import { useQueryClient } from "@tanstack/react-query";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { TruncatedText } from "@/components/shared/TruncatedText";
import { integrationKeys } from "@/features/integrations/api/queryKeys";
import { useHilPreferences } from "@/features/settings/hooks/useHilPreferences";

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
            <h3 className="mb-1.5 text-xs font-medium text-zinc-500">
              {title}
            </h3>
            <ul className="flex flex-col gap-1">
              {rows.map(({ name, detail, approval_key: approvalKey }) => (
                <li
                  key={`${group}:${name}`}
                  className="flex min-h-8 items-center justify-between gap-2 rounded-xl bg-zinc-800 px-3 py-1 text-sm text-zinc-300"
                >
                  <span className="flex min-w-0 items-center gap-1.5">
                    <TruncatedText className="font-mono text-xs">
                      {name}
                    </TruncatedText>
                    {detail && (
                      <span className="shrink-0 text-xs text-zinc-500">
                        {detail}
                      </span>
                    )}
                  </span>
                  {group === "always_allowed" && approvalKey && (
                    <GaiaButton
                      size="sm"
                      variant="ghost"
                      tone="muted"
                      isIconOnly
                      aria-label={`Revoke always allowed for ${name}`}
                      className="size-6 shrink-0"
                      onPress={() => revoke(approvalKey)}
                    >
                      <Cancel01Icon className="size-3.5" />
                    </GaiaButton>
                  )}
                </li>
              ))}
            </ul>
          </section>
        );
      })}
    </div>
  );
}

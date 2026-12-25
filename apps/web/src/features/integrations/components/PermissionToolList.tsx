"use client";

import { InputGroup, Switch } from "@heroui/react";
import { Search01Icon } from "@icons";
import { inputVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { TruncatedText } from "@/components/shared/TruncatedText";
import {
  type IntegrationPermissions,
  useToolFilter,
} from "@/features/integrations/hooks/useIntegrationPermissions";
import type { IntegrationToolEntry } from "@/features/integrations/hooks/useIntegrationTools";
import {
  isModeInert,
  SEARCH_THRESHOLD,
  TOOL_SECTIONS,
} from "@/features/integrations/utils/permissionCopy";
import { PermissionCard } from "./PermissionCard";

interface PermissionToolListProps {
  tools: IntegrationToolEntry[];
  permissions: IntegrationPermissions;
}

/**
 * The modal's second decision: which of this integration's tools GAIA is
 * allowed to stop on. When the chosen mode is "Never" no action asks, so the
 * list is replaced by the off notice and the one press that turns approvals on.
 */
export const PermissionToolList = ({
  tools,
  permissions,
}: PermissionToolListProps) => {
  const { query, setQuery, visible } = useToolFilter(tools);
  const inert = isModeInert(permissions.mode);

  if (inert) {
    return (
      <PermissionCard
        title="Approval rules are off"
        description="No action will stop GAIA for approval while Never is selected."
      >
        <div className="flex items-center gap-3 rounded-xl bg-warning-soft px-3 py-2">
          <p className="flex-1 text-xs leading-relaxed text-warning">
            Turn approvals on to choose which actions GAIA asks about.
          </p>
          <GaiaButton
            size="sm"
            variant="default-soft"
            className="h-7 shrink-0"
            isPending={permissions.isSavingMode}
            onPress={() => permissions.changeMode("auto")}
          >
            Turn on
          </GaiaButton>
        </div>
      </PermissionCard>
    );
  }

  const grouped = visible.some(
    (tool) => tool.destructive !== visible[0]?.destructive,
  );

  return (
    <PermissionCard
      title="Actions GAIA asks about"
      description={`${permissions.askCount} of ${tools.length} turned on. Everything else runs without asking.`}
      action={
        permissions.deviations > 0 && (
          <GaiaButton
            size="sm"
            variant="ghost"
            tone="muted"
            inset="tight"
            className="-mr-1 h-7 shrink-0 text-xs"
            isPending={permissions.isSavingTools}
            onPress={permissions.resetToDefaults}
          >
            Reset to defaults
          </GaiaButton>
        )
      }
    >
      {tools.length > SEARCH_THRESHOLD && (
        <InputGroup
          className={inputVariants({ size: "sm", className: "mb-2" })}
          variant="secondary"
        >
          <InputGroup.Prefix>
            <Search01Icon className="size-4 text-ink-faint" />
          </InputGroup.Prefix>
          <InputGroup.Input
            placeholder="Search tools"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </InputGroup>
      )}

      {TOOL_SECTIONS.map(({ key, title, destructive }) => {
        const items = visible.filter(
          (tool) => tool.destructive === destructive,
        );
        if (items.length === 0) return null;
        return (
          <div key={key} className="mb-3 last:mb-0">
            {/* A heading only earns its place when there is a second group to
                tell this one apart from. */}
            {grouped && (
              <h4 className="px-2 pb-1 text-xs font-medium text-ink-faint">
                {title}
              </h4>
            )}
            {items.map((tool) => (
              <div
                key={tool.approvalKey}
                className="flex items-center justify-between gap-3 rounded-xl px-2 py-1.5 hover:bg-tint"
              >
                <div className="min-w-0 text-sm text-ink-body">
                  <TruncatedText>{tool.label}</TruncatedText>
                </div>
                <Switch
                  size="sm"
                  isSelected={permissions.asks(tool)}
                  onChange={(next) => permissions.toggle(tool, next)}
                  aria-label={`Ask before running ${tool.label}`}
                >
                  <Switch.Content>
                    <Switch.Control>
                      <Switch.Thumb />
                    </Switch.Control>
                  </Switch.Content>
                </Switch>
              </div>
            ))}
          </div>
        );
      })}

      {visible.length === 0 && (
        <p className="py-8 text-center text-xs text-ink-faint">
          No tools match.
        </p>
      )}
    </PermissionCard>
  );
};

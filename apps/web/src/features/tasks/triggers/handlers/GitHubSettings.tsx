/**
 * GitHub Trigger Settings
 *
 * UI configuration for GitHub triggers: repository selection with infinite
 * scroll, or manual owner/repo entry.
 */

"use client";

import { ListBox, Select } from "@heroui/react";
import { useState } from "react";
import { fieldVariants } from "@/components/shared/fieldVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { GaiaListBoxItem } from "@/components/shared/GaiaListBoxItem";
import { GaiaSelectValue } from "@/components/shared/GaiaSelectValue";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { TriggerConnectionPrompt } from "@/features/tasks/triggers/components/TriggerConnectionPrompt";
import {
  TriggerSettingRow,
  TriggerSettingsCard,
} from "@/features/tasks/triggers/components/TriggerSettingsCard";
import { TriggerTagInput } from "@/features/tasks/triggers/components/TriggerTagInput";
import { useInfiniteTriggerOptions } from "@/features/tasks/triggers/hooks/useInfiniteTriggerOptions";
import {
  isTriggerOption,
  type TriggerOption,
} from "@/features/tasks/triggers/hooks/useTriggerOptions";
import type { TriggerSettingsProps } from "@/features/tasks/triggers/registry";
import type { TriggerConfigDraft } from "@/features/tasks/triggers/types";

type GitHubTriggerData = {
  trigger_name: string;
  repos?: string[];
};

export interface GitHubConfig extends TriggerConfigDraft {
  trigger_name?: string;
  trigger_data?: GitHubTriggerData;
}

/** A repository, or the trailing "Loading more..." row while a page is fetched. */
type RepoItem = TriggerOption & { isLoader?: boolean };

const LOADER_ITEM: RepoItem = {
  value: "loading-more",
  label: "Loading more...",
  isLoader: true,
};

// Accepts "owner/repo" with valid GitHub name segments.
function isValidRepo(value: string): boolean {
  const parts = value.split("/");
  if (parts.length !== 2) return false;
  const [owner, repo] = parts;
  const githubNameRegex = /^[a-zA-Z0-9]([a-zA-Z0-9-_]*[a-zA-Z0-9])?$/;
  return githubNameRegex.test(owner) && githubNameRegex.test(repo);
}

export function GitHubSettings({
  triggerConfig,
  onConfigChange,
}: Readonly<TriggerSettingsProps>) {
  const { integrations } = useIntegrations();
  const config = triggerConfig as GitHubConfig;
  const triggerData = config.trigger_data;
  const integrationId = "github";

  const integration = integrations.find((i) => i.id === integrationId);
  const isConnected = integration?.status === "connected";

  const [useManualInput, setUseManualInput] = useState(false);

  const triggerSlug = config.trigger_name || "";

  const { data, fetchNextPage, hasNextPage, isFetchingNextPage, isLoading } =
    useInfiniteTriggerOptions(
      integrationId,
      triggerSlug,
      "repo",
      isConnected && !!triggerSlug && !useManualInput,
    );

  const repoOptions: RepoItem[] = (data?.pages ?? [])
    .flat()
    .filter(isTriggerOption);

  const updateTriggerData = (updates: Partial<GitHubTriggerData>) => {
    const currentTriggerData = triggerData || {
      trigger_name: config.trigger_name || "",
    };

    // Prepare new data
    const newData = {
      ...currentTriggerData,
      ...updates,
    };

    onConfigChange({
      ...config,
      trigger_data: newData,
    });
  };

  const handleSelectionChange = (keys: React.Key[]) => {
    const selectedKeys = keys.map(String);

    updateTriggerData({
      repos: selectedKeys,
    });
  };

  // Fetch the next page once the listbox is scrolled to its bottom.
  const attachScrollLoader = (listbox: HTMLElement | null) => {
    if (!listbox) return;
    listbox.onscroll = () => {
      const bottom =
        listbox.scrollHeight - listbox.scrollTop === listbox.clientHeight;
      if (bottom && hasNextPage && !isFetchingNextPage) {
        fetchNextPage();
      }
    };
  };

  if (!isConnected) {
    return <TriggerConnectionPrompt integrationId={integrationId} />;
  }

  const currentSelectedKeys = triggerData?.repos || [];

  const repoLabel = (repo: string) =>
    repoOptions.find((option) => option.value === repo)?.label ?? repo;

  let selectValue = `${currentSelectedKeys.length} repositories selected`;
  if (currentSelectedKeys.length === 0) selectValue = "Select repositories";
  else if (currentSelectedKeys.length === 1)
    selectValue = repoLabel(currentSelectedKeys[0] as string) || "1 repository";

  return (
    <TriggerSettingsCard>
      <TriggerSettingRow label="Repositories" wide>
        {!useManualInput ? (
          <div className="space-y-2">
            <Select
              aria-label="Repositories"
              placeholder="Select repositories"
              selectionMode="multiple"
              value={currentSelectedKeys}
              onChange={handleSelectionChange}
              className={fieldVariants({
                labelPlacement: "inside",
                className: "w-full",
              })}
            >
              <Select.Trigger className="w-full">
                <GaiaSelectValue>
                  {isLoading && currentSelectedKeys.length === 0
                    ? "Loading..."
                    : selectValue}
                </GaiaSelectValue>
                <Select.Indicator />
              </Select.Trigger>
              <Select.Popover>
                <ListBox ref={attachScrollLoader}>
                  {(hasNextPage
                    ? [...repoOptions, LOADER_ITEM]
                    : repoOptions
                  ).map((item) => (
                    <GaiaListBoxItem
                      key={item.value}
                      id={item.value}
                      textValue={item.label}
                      isDisabled={item.isLoader}
                      className={item.isLoader ? "h-unit-8" : ""}
                    >
                      {item.isLoader ? (
                        <div className="flex justify-center w-full">
                          <span className="text-xs text-zinc-500">
                            {item.label}
                          </span>
                        </div>
                      ) : (
                        item.label
                      )}
                    </GaiaListBoxItem>
                  ))}
                </ListBox>
              </Select.Popover>
            </Select>
            <div className="flex justify-between items-center">
              <span className="text-xs text-zinc-500">
                {repoOptions.length} loaded
              </span>
              <button
                type="button"
                onClick={() => setUseManualInput(true)}
                className="text-xs text-accent hover:underline cursor-pointer"
              >
                Or enter manually
              </button>
            </div>
            {hasNextPage && !isLoading && (
              <GaiaButton
                size="sm"
                variant="ghost"
                className="w-full text-xs"
                onPress={() => fetchNextPage()}
                isPending={isFetchingNextPage}
              >
                Load more repositories
              </GaiaButton>
            )}
          </div>
        ) : (
          <TriggerTagInput
            values={triggerData?.repos || []}
            onChange={(repos) => updateTriggerData({ repos })}
            validate={isValidRepo}
            prefix="github.com/"
            placeholder="octocat/hello-world"
            emptyPlaceholder="octocat/hello-world"
            description={
              <button
                type="button"
                onClick={() => setUseManualInput(false)}
                className="cursor-pointer font-medium text-accent hover:underline"
              >
                Back to list
              </button>
            }
          />
        )}
      </TriggerSettingRow>
    </TriggerSettingsCard>
  );
}

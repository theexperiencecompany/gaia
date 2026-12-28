import type { PublicIntegrationDetailResponse } from "@gaia/shared/api/generated";
import {
  type IntegrationToolEntry,
  integrationToolEntries,
} from "@gaia/shared/integrations";
import { formatCompactNumber } from "@gaia/shared/utils";
import { useRouter } from "expo-router";
import { useState } from "react";
import { View } from "react-native";
import { Button } from "@/components/card-kit/button";
import { Text } from "@/components/card-kit/elements";
import { Sheet } from "@/components/card-kit/sheet";
import {
  SettingsError,
  SettingsSkeleton,
} from "@/features/settings/components/SettingsStates";
import { usePublicIntegration } from "../hooks/useCommunity";
import { useConnectInPlace } from "../hooks/useConnectInPlace";
import { useIntegrations } from "../hooks/useIntegrations";
import { isAdded } from "../integration-state";
import { IntegrationIcon } from "./IntegrationIcon";
import { KeyField } from "./KeyField";
import { ToolChips } from "./ToolChips";

interface CommunitySheetProps {
  slug: string | undefined;
  onClose: () => void;
}

/** One community integration in full, to add. */
export function CommunitySheet({ slug, onClose }: CommunitySheetProps) {
  const { data, error, refetch } = usePublicIntegration(slug);
  return (
    <Sheet title={data?.name ?? ""} isOpen={!!slug} onClose={onClose}>
      {data ? (
        <Details key={data.integrationId} integration={data} />
      ) : error ? (
        <SettingsError error={error} onRetry={() => void refetch()} />
      ) : (
        <SettingsSkeleton rows={3} />
      )}
    </Sheet>
  );
}

function Details({
  integration,
}: {
  integration: PublicIntegrationDetailResponse;
}) {
  const { integrationId, name, description, iconUrl, creator } = integration;
  const router = useRouter();
  const { integrations, addIntegration, connectIntegration } =
    useIntegrations();
  const { connect, isConnecting, needsKey, failure } = useConnectInPlace(
    name,
    (key: string | undefined) =>
      integration.source === "platform"
        ? connectIntegration(integrationId, { bearer_token: key })
        : addIntegration(integrationId, key),
  );
  const [asksForKey, setAsksForKey] = useState(false);
  if (needsKey && !asksForKey) setAsksForKey(true);
  const addedCount = integration.cloneCount ?? 0;
  const tools: IntegrationToolEntry[] = integrationToolEntries(
    (integration.tools ?? []).map((tool) => ({
      ...tool,
      approval_key: tool.name,
    })),
    name,
  );
  const credit = [
    creator?.name ? `Made by ${creator.name}` : null,
    addedCount > 0
      ? `Added ${formatCompactNumber(addedCount)} ${addedCount === 1 ? "time" : "times"}`
      : null,
  ].filter((part) => part !== null);

  return (
    <View testID="community-details" className="gap-6">
      <View className="gap-3">
        <IntegrationIcon
          integrationId={integrationId}
          iconUrl={iconUrl}
          size={44}
        />
        <Text className="text-base text-ink-body">{description}</Text>
        {credit.length > 0 ? (
          <Text className="text-sm text-ink-muted">{credit.join(", ")}</Text>
        ) : null}
      </View>
      {isAdded(integrations, integrationId) ? (
        <Button
          variant="secondary"
          onPress={() =>
            router.dismissTo({
              pathname: "/integrations",
              params: { id: integrationId },
            })
          }
        >
          <Text>Open in your integrations</Text>
        </Button>
      ) : asksForKey ? (
        <KeyField
          name={name}
          label="Add"
          isConnecting={isConnecting}
          failure={failure}
          onSubmit={connect}
        />
      ) : (
        <Button isPending={isConnecting} onPress={() => connect(undefined)}>
          <Text>Add</Text>
        </Button>
      )}
      {failure && !asksForKey ? (
        <Text className="text-sm text-danger">{failure}</Text>
      ) : null}
      {tools.length > 0 ? <ToolChips tools={tools} /> : null}
    </View>
  );
}

import type { MyIntegrationItem } from "@gaia/shared/api/generated";
import { usesBearerAuth } from "@gaia/shared/integrations";
import {
  CONNECT_ACTION_LABEL,
  formatRelativeTime,
  integrationConnectionState,
} from "@gaia/shared/utils";
import { useState } from "react";
import { View } from "react-native";
import { Button } from "@/components/card-kit/button";
import { Chip } from "@/components/card-kit/chip";
import { Text } from "@/components/card-kit/elements";
import { Sheet } from "@/components/card-kit/sheet";
import { GaiaNote } from "@/features/mascot/notes/GaiaNote";
import { useConnectInPlace } from "../hooks/useConnectInPlace";
import { type ConnectOptions, useIntegrations } from "../hooks/useIntegrations";
import { canConnect, problemOf } from "../integration-state";
import { IntegrationAccounts } from "./IntegrationAccounts";
import { IntegrationIcon } from "./IntegrationIcon";
import { IntegrationTools } from "./IntegrationTools";
import { KeyField } from "./KeyField";
import { RemoveIntegration } from "./RemoveIntegration";

interface IntegrationSheetProps {
  /** The one asked for; undefined when the user's list does not hold it. */
  integration: MyIntegrationItem | undefined;
  isOpen: boolean;
  onClose: () => void;
}

/** One integration in full: what it is, how it stands and what GAIA can do with it. */
export function IntegrationSheet({
  integration,
  isOpen,
  onClose,
}: IntegrationSheetProps) {
  return (
    <Sheet title={integration?.name ?? ""} isOpen={isOpen} onClose={onClose}>
      {integration ? (
        <Details
          key={integration.id}
          integration={integration}
          onRemoved={onClose}
        />
      ) : (
        <GaiaNote
          testID="integration-missing"
          activity={{ state: "nothing" }}
          title="That one isn't here"
          line="It may have been removed. The rest are still in your list."
          action={{ label: "Show all integrations", onPress: onClose }}
        />
      )}
    </Sheet>
  );
}

function StatusChip({ integration }: { integration: MyIntegrationItem }) {
  const { status, expiredAt } = integration;
  const state = integrationConnectionState(status);
  const problem = problemOf(integration);
  if (!problem && state !== "connected") return null;
  const since =
    state === "expired" && expiredAt ? ` ${formatRelativeTime(expiredAt)}` : "";
  const problemColor = state === "disconnected" ? "default" : "warning";
  return (
    <Chip size="sm" color={problem ? problemColor : "success"}>
      <Chip.Label>{`${problem ?? "Connected"}${since}`}</Chip.Label>
    </Chip>
  );
}

interface DetailsProps {
  integration: MyIntegrationItem;
  onRemoved: () => void;
}

function Details({ integration, onRemoved }: DetailsProps) {
  const { id, name, description, category, iconUrl, creator } = integration;
  const state = integrationConnectionState(integration.status);
  const { connectIntegration } = useIntegrations();
  const { connect, isConnecting, needsKey, failure } = useConnectInPlace(
    name,
    (options: ConnectOptions) => connectIntegration(id, options),
  );
  const [asksForKey, setAsksForKey] = useState(() =>
    usesBearerAuth(integration),
  );
  if (needsKey && !asksForKey) setAsksForKey(true);
  const isStarted = state !== "disconnected";
  const hasAccounts =
    integration.managedBy === "composio" &&
    (state === "connected" || state === "expired");
  return (
    <View testID="integration-details" className="gap-6">
      <View className="gap-3">
        <View className="flex-row items-center gap-3">
          <IntegrationIcon
            integrationId={id}
            iconUrl={iconUrl}
            category={category}
            size={44}
          />
          <StatusChip integration={integration} />
        </View>
        <Text className="text-base text-ink-body">{description}</Text>
        {creator?.name ? (
          <Text className="text-sm text-ink-muted">
            {`Made by ${creator.name}`}
          </Text>
        ) : null}
      </View>
      {integration.instanceSetupRequired && state !== "connected" ? (
        <Text className="text-sm text-ink-muted">
          {`${name} isn't set up on this server. Ask whoever runs it to set it up.`}
        </Text>
      ) : null}
      {canConnect(integration) ? (
        asksForKey ? (
          <KeyField
            name={name}
            label={CONNECT_ACTION_LABEL[state]}
            isConnecting={isConnecting}
            failure={failure}
            onSubmit={(key) => connect({ bearer_token: key })}
          />
        ) : (
          <Button isPending={isConnecting} onPress={() => connect({})}>
            <Text>{CONNECT_ACTION_LABEL[state]}</Text>
          </Button>
        )
      ) : null}
      {failure && !asksForKey ? (
        <Text className="text-sm text-danger">{failure}</Text>
      ) : null}
      {hasAccounts ? (
        <IntegrationAccounts
          integrationId={id}
          name={name}
          isConnecting={isConnecting}
          onConnect={(accountId) => connect({ account_id: accountId })}
        />
      ) : null}
      <IntegrationTools integration={integration} />
      {isStarted && integration.managedBy !== "internal" ? (
        <RemoveIntegration integration={integration} onRemoved={onRemoved} />
      ) : null}
    </View>
  );
}

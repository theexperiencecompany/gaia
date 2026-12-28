import {
  Box,
  Button,
  Chip,
  IntegrationIcon,
  Paragraph,
  Spinner,
  Text,
  TruncatedText,
} from "@card-kit";
import {
  ConnectorConnect,
  useConnectorAccount,
  useIntegrations,
  useRefreshIntegrations,
} from "@card-kit/app";
import { AlertCircleIcon } from "@icons";
import { useEffect, useState } from "react";
import type { MyIntegrationItem } from "../api/generated";
import { connectedAsLabel } from "../settings/platformLinks";
import type { IntegrationConnectionData } from "../types";
import {
  type ConnectionPromptState,
  connectionPromptState,
  PROMPT_ACTION_LABEL,
} from "../utils/integrationStatus";
import { IntegrationStatusChip } from "./IntegrationStatusChip";
import { surfaceVariants } from "./surface";
import { type KeyCredentials, useInlineConnect } from "./useInlineConnect";

interface IntegrationConnectCardProps {
  integration_connection_required: IntegrationConnectionData;
}

interface ConnectPanelProps {
  integration: MyIntegrationItem;
  expired?: boolean;
  addAccount?: boolean;
  connectedAccounts?: string[];
  reconnectAccountId?: string;
}

interface SubtitleProps {
  integration: MyIntegrationItem;
  isConnected: boolean;
  toolsCount: number | null;
  account: string | null;
}

/** The line under the name: who it connected as, its tools once connected, else what it does. */
function subtitleOf({
  integration,
  isConnected,
  toolsCount,
  account,
}: SubtitleProps): string {
  if (isConnected && account) return connectedAsLabel(account);
  if (isConnected && toolsCount != null) return `${toolsCount} tools available`;
  return integration.connector?.capability ?? integration.description;
}

interface InlineConnectActionProps {
  integration: MyIntegrationItem;
  state: ConnectionPromptState;
  /** The last attempt's failure; null at rest. */
  error: string | null;
  /** That failure was the service refusing the key. */
  refused: boolean;
  connecting: boolean;
  connect: (credentials?: KeyCredentials) => void;
  signedIn: (accountLabel: string) => void;
}

function InlineConnectAction({
  integration,
  state,
  error,
  refused,
  connecting,
  connect,
  signedIn,
}: Readonly<InlineConnectActionProps>) {
  // A connector, or an MCP server behind a bearer token, takes its credential in-card;
  // the value is POSTed straight to the API and never enters chat or the LLM.
  if (integration.connectMethods.length > 0) {
    return (
      <ConnectorConnect
        integrationId={integration.id}
        integrationName={integration.name}
        methods={integration.connectMethods}
        connector={integration.connector ?? null}
        size="sm"
        submitLabel={PROMPT_ACTION_LABEL[state]}
        isPending={connecting}
        error={error}
        isRefused={refused}
        onSubmitKey={connect}
        onSignedIn={signedIn}
      />
    );
  }
  return (
    <Box className="flex w-full flex-col gap-2.5">
      {/* The chat reply says why; the card only reports a connect that failed. */}
      {error && (
        <Box className="flex w-fit items-center gap-2 rounded-xl bg-warning-soft p-3">
          <AlertCircleIcon className="mt-0.5 shrink-0 text-warning" size={16} />
          <Paragraph className="text-xs text-warning">{error}</Paragraph>
        </Box>
      )}
      <Box className="flex">
        <Button
          variant="primary"
          isPending={connecting}
          onPress={() => connect()}
        >
          {PROMPT_ACTION_LABEL[state]}
        </Button>
      </Box>
    </Box>
  );
}

// Owns the inline connect flow; the credential stays in the card's form, never a
// chat message, a tool argument, or persisted anywhere.
function ConnectPanel({
  integration,
  expired,
  addAccount,
  connectedAccounts,
  reconnectAccountId,
}: Readonly<ConnectPanelProps>) {
  const { phase, toolsCount, accountLabel, error, refused, connect, signedIn } =
    useInlineConnect(integration.id, reconnectAccountId);

  const state = connectionPromptState(
    { expired, add_account: addAccount },
    integration.connectionState,
  );
  const isConnected = phase === "connected" || state === "connected";
  const isAvailable = integration.source === "custom" || integration.available;
  const { isSigningIn, storedAccount } = useConnectorAccount(
    integration.id,
    Boolean(integration.connector) && isConnected,
  );

  return (
    <Box
      className={surfaceVariants({
        className: "w-full max-w-md text-ink-strong",
      })}
    >
      <Box className="flex flex-col gap-3">
        <Box className="flex items-start gap-3">
          <Box className="shrink-0 pt-0.5">
            <IntegrationIcon
              integrationId={integration.id}
              iconUrl={integration.iconUrl}
              category={integration.category}
              size={22}
            />
          </Box>
          <Box className="flex min-w-0 flex-1 flex-col gap-1">
            <Box className="flex min-w-0 items-center gap-2">
              <TruncatedText className="text-sm font-medium">
                {integration.name}
              </TruncatedText>
              <IntegrationStatusChip
                // Adding an account leaves the integration connected while the card asks for more.
                state={
                  isConnected || state === "add_account" ? "connected" : state
                }
                failed={phase === "failed" && !isConnected}
                connecting={isSigningIn && !isConnected}
              />
            </Box>
            <TruncatedText
              lines={2}
              className="text-xs font-light text-ink-muted"
            >
              {subtitleOf({
                integration,
                isConnected,
                toolsCount,
                account: accountLabel ?? storedAccount,
              })}
            </TruncatedText>
          </Box>
        </Box>

        {state === "add_account" && connectedAccounts?.length ? (
          <Box className="flex flex-col gap-1.5">
            <Text className="text-xs text-ink-muted">Already connected</Text>
            <Box className="flex flex-wrap gap-1.5">
              {connectedAccounts.map((name) => (
                <Chip key={name} size="sm" variant="soft">
                  {name}
                </Chip>
              ))}
            </Box>
          </Box>
        ) : null}

        {!isConnected && isAvailable && (
          <InlineConnectAction
            integration={integration}
            state={state}
            error={error}
            refused={refused}
            connecting={phase === "connecting"}
            connect={connect}
            signedIn={signedIn}
          />
        )}
      </Box>
    </Box>
  );
}

export function IntegrationConnectCard({
  integration_connection_required,
}: Readonly<IntegrationConnectCardProps>) {
  const {
    integration_id,
    expired,
    add_account,
    connected_accounts,
    reconnect_account,
    integration_name,
  } = integration_connection_required;
  const refresh = useRefreshIntegrations();
  const { integrations, isPending } = useIntegrations();
  const [hasLookedAgain, setHasLookedAgain] = useState(false);
  const integration = integrations.find((i) => i.id === integration_id);
  // A connector the agent defined this turn is newer than the loaded list.
  const missing = !isPending && !integration;
  useEffect(() => {
    if (!missing || hasLookedAgain) return;
    void refresh().finally(() => setHasLookedAgain(true));
  }, [missing, hasLookedAgain, refresh]);

  return integration ? (
    <ConnectPanel
      integration={integration}
      expired={expired}
      addAccount={add_account}
      connectedAccounts={connected_accounts}
      reconnectAccountId={reconnect_account?.id}
    />
  ) : (
    // Catalog still loading: the streamed name + spinner, rather than flashing
    // empty until the integrations snapshot resolves.
    <Box
      className={surfaceVariants({
        className: "flex w-full max-w-md items-center gap-3 text-ink-strong",
      })}
    >
      {missing && hasLookedAgain ? null : <Spinner size="sm" />}
      <Box className="flex min-w-0 flex-col gap-1">
        <TruncatedText className="text-sm font-medium">
          {integration_name ?? "Integration"}
        </TruncatedText>
        {missing && hasLookedAgain && (
          <Text className="text-xs text-ink-muted">
            Couldn't find it in your integrations.
          </Text>
        )}
      </Box>
    </Box>
  );
}

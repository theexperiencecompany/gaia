import {
  Box,
  Button,
  Chip,
  IntegrationIcon,
  Paragraph,
  Spinner,
  Text,
  TextEntry,
} from "@card-kit";
import { useIntegrations } from "@card-kit/app";
import { AlertCircleIcon } from "@icons";
import type {
  IntegrationConnectionData,
  MyIntegrationItem,
} from "../api/generated";
import {
  type ConnectionPromptState,
  connectionPromptState,
  PROMPT_ACTION_LABEL,
} from "../utils/integrationStatus";
import { CollapsibleList } from "./CollapsibleList";
import { surfaceVariants } from "./surface";
import { useInlineConnect } from "./useInlineConnect";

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

function StatusChip({
  isConnected,
  failed,
  state,
}: Readonly<{
  isConnected: boolean;
  failed: boolean;
  state: ConnectionPromptState;
}>) {
  // Adding an account leaves the integration connected while the card asks for more.
  if (isConnected || (state === "add_account" && !failed)) {
    return (
      <Chip size="sm" variant="soft" color="success">
        Connected
      </Chip>
    );
  }
  const isDanger = failed || state === "expired";
  return (
    <Chip size="sm" variant="soft" color={isDanger ? "danger" : "warning"}>
      {failed
        ? "Failed"
        : state === "expired"
          ? "Disconnected"
          : "Not Connected"}
    </Chip>
  );
}

interface InlineConnectActionProps {
  error: string | undefined;
  failed: boolean;
  state: ConnectionPromptState;
  needsBearerToken: boolean;
  token: string;
  setToken: (value: string) => void;
  connecting: boolean;
  connect: (token?: string) => void;
}

function InlineConnectAction({
  error,
  failed,
  state,
  needsBearerToken,
  token,
  setToken,
  connecting,
  connect,
}: Readonly<InlineConnectActionProps>) {
  const isDanger = failed || state === "expired";
  return (
    <Box className="flex w-full flex-col gap-2">
      {/* The chat reply says why; the card only reports a connect that failed. */}
      {failed && (
        <Box className="flex w-fit items-center gap-2 rounded-xl bg-warning-soft p-3">
          <AlertCircleIcon className="mt-0.5 shrink-0 text-warning" size={16} />
          <Paragraph className="text-xs text-warning">{error}</Paragraph>
        </Box>
      )}

      <Box className="flex items-center gap-2">
        {needsBearerToken && (
          <TextEntry
            isSecret
            className="max-w-xs"
            placeholder="Paste API token"
            value={token}
            onChange={setToken}
            isDisabled={connecting}
          />
        )}
        <Button
          variant={isDanger ? "danger-soft" : "primary"}
          isPending={connecting}
          isDisabled={needsBearerToken && !token.trim()}
          onPress={() => connect(needsBearerToken ? token : undefined)}
        >
          {failed ? "Retry" : PROMPT_ACTION_LABEL[state]}
        </Button>
      </Box>
    </Box>
  );
}

// Owns the inline connect flow so the token stays local component state, cleared
// on success — never a chat message, a tool argument, or persisted anywhere.
function ConnectPanel({
  integration,
  expired,
  addAccount,
  connectedAccounts,
  reconnectAccountId,
}: Readonly<ConnectPanelProps>) {
  const { phase, token, setToken, toolsCount, error, connect } =
    useInlineConnect(integration.id, reconnectAccountId);

  const state = connectionPromptState(
    { expired, add_account: addAccount },
    integration.status,
  );
  const isConnected = phase === "connected" || state === "connected";
  const isAvailable = integration.source === "custom" || integration.available;
  // Bearer/API-key servers collect their token in-card; the value is POSTed
  // straight to the API and never enters chat or the LLM.
  const needsBearerToken = Boolean(
    integration.authType === "bearer" && integration.requiresAuth,
  );
  const connecting = phase === "connecting";
  const failed = phase === "failed";

  return (
    <Box
      className={surfaceVariants({
        tone: "panel",
        className: "w-fit max-w-2xl text-ink-strong",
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
            <Box className="flex items-center gap-2">
              <Text className="text-sm font-medium">{integration.name}</Text>
              <StatusChip
                isConnected={isConnected}
                failed={failed}
                state={state}
              />
            </Box>
            <Paragraph className="text-xs font-light text-ink-muted">
              {isConnected && toolsCount != null
                ? `${toolsCount} tools available`
                : integration.description}
            </Paragraph>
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
            error={error}
            failed={failed}
            state={state}
            needsBearerToken={needsBearerToken}
            token={token}
            setToken={setToken}
            connecting={connecting}
            connect={connect}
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
  const { integrations } = useIntegrations();
  const integration = integrations.find((i) => i.id === integration_id);

  return (
    <CollapsibleList
      icon={
        <IntegrationIcon
          integrationId={integration_id}
          iconUrl={integration?.iconUrl}
          category={integration?.category}
          size={22}
        />
      }
      count={1}
      label={
        expired
          ? "Reconnect Required"
          : add_account
            ? "Add Account"
            : "Integration Required"
      }
      isCollapsible={true}
    >
      {integration ? (
        <ConnectPanel
          integration={integration}
          expired={expired}
          addAccount={add_account}
          connectedAccounts={connected_accounts}
          reconnectAccountId={reconnect_account?.id}
        />
      ) : (
        // Catalog still loading: header from the streamed name + spinner, rather
        // than flashing empty until the integrations snapshot resolves.
        <Box
          className={surfaceVariants({
            tone: "panel",
            className: "flex w-fit items-center gap-3 text-ink-strong",
          })}
        >
          <Spinner size="sm" />
          <Text className="text-sm font-medium">
            {integration_name ?? "Integration"}
          </Text>
        </Box>
      )}
    </CollapsibleList>
  );
}

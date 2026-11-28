import { Chip, Input, Spinner } from "@heroui/react";
import { AlertCircleIcon } from "@icons";
import type {
  ConnectorCardInfo,
  MyIntegrationItem,
} from "@shared/api/generated";
import {
  type ConnectionPromptState,
  connectionPromptState,
  PROMPT_ACTION_LABEL,
} from "@shared/utils";
import { useEffect } from "react";
import CollapsibleListWrapper from "@/components/shared/CollapsibleListWrapper";
import { inputVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { ConnectorKeyInfo } from "@/features/integrations/components/ConnectorKeyInfo";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import { useInlineIntegrationConnect } from "@/features/integrations/hooks/useInlineIntegrationConnect";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { usePrimaryAccountName } from "@/features/integrations/hooks/usePrimaryAccountName";
import type { IntegrationConnectionData } from "@/features/integrations/types";

interface IntegrationConnectionPromptProps {
  integration_connection_required: IntegrationConnectionData;
}

interface IntegrationConnectCardProps {
  integration: MyIntegrationItem;
  message: string;
  expired?: boolean;
  addAccount?: boolean;
  connectedAccounts?: string[];
  reconnectAccountId?: string;
}

function StatusChip({
  isConnected,
  failed,
  state,
}: {
  isConnected: boolean;
  failed: boolean;
  state: ConnectionPromptState;
}) {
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

/** The line under the name: who it connected as, its tools once connected, else what it does. */
function cardSubtitle(
  integration: MyIntegrationItem,
  isConnected: boolean,
  toolsCount: number | null,
  accountLabel: string | null,
): string {
  if (isConnected && accountLabel) return `Connected as ${accountLabel}`;
  if (isConnected && toolsCount != null) return `${toolsCount} tools available`;
  return integration.connector?.capability ?? integration.description;
}

/** A connected connector's subtitle read from its stored account, as after a reload. */
function StoredAccountSubtitle({
  integrationId,
  fallback,
}: {
  integrationId: string;
  fallback: string;
}) {
  const { name } = usePrimaryAccountName(integrationId);
  return <>{name ? `Connected as ${name}` : fallback}</>;
}

interface InlineConnectActionProps {
  message: string;
  error: string | undefined;
  failed: boolean;
  state: ConnectionPromptState;
  needsBearerToken: boolean;
  connector: ConnectorCardInfo | null;
  token: string;
  setToken: (value: string) => void;
  connecting: boolean;
  connect: (token?: string) => void;
}

function InlineConnectAction({
  message,
  error,
  failed,
  state,
  needsBearerToken,
  connector,
  token,
  setToken,
  connecting,
  connect,
}: InlineConnectActionProps) {
  const isDanger = failed || state === "expired";
  // A connector's key is checked against the service before it is saved.
  const verifying = connecting && connector !== null;
  return (
    <div className="flex w-full flex-col gap-2">
      <div className="flex w-fit items-center gap-2 rounded-xl bg-warning-100/10 p-3">
        <AlertCircleIcon
          className="mt-0.5 shrink-0 text-warning-500"
          size={16}
        />
        <p className="text-xs text-warning-700 dark:text-warning-400">
          {failed ? error : message}
        </p>
      </div>

      {connector && <ConnectorKeyInfo connector={connector} />}

      <div className="flex w-full items-center gap-2">
        {needsBearerToken && (
          <Input
            type="password"
            aria-label={connector?.keyLabel ?? "API token"}
            className={inputVariants({
              size: "sm",
              className: "min-w-64 flex-1",
            })}
            placeholder={
              connector ? `Paste your ${connector.keyLabel}` : "Paste API token"
            }
            autoComplete="off"
            value={token}
            onChange={(e) => setToken(e.target.value)}
            disabled={connecting}
          />
        )}
        <GaiaButton
          variant={isDanger ? "danger-soft" : "primary"}
          isPending={connecting}
          isDisabled={needsBearerToken && !token.trim()}
          onPress={() => connect(needsBearerToken ? token : undefined)}
        >
          {verifying
            ? "Verifying…"
            : failed
              ? "Retry"
              : PROMPT_ACTION_LABEL[state]}
        </GaiaButton>
      </div>
    </div>
  );
}

// Owns the inline connect flow so the token stays local component state, cleared
// on success — never a chat message, a tool argument, or persisted anywhere.
function IntegrationConnectCard({
  integration,
  message,
  expired,
  addAccount,
  connectedAccounts,
  reconnectAccountId,
}: IntegrationConnectCardProps) {
  const { phase, token, setToken, toolsCount, accountLabel, error, connect } =
    useInlineIntegrationConnect(integration.id, reconnectAccountId);

  const state = connectionPromptState(
    { expired, add_account: addAccount },
    integration.status,
    integration.managedBy,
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
  const connector = integration.connector ?? null;

  return (
    <div className="w-fit max-w-2xl rounded-3xl bg-zinc-800/50 p-4 text-white">
      <div className="flex flex-col gap-3">
        <div className="flex items-start gap-3">
          <div className="shrink-0 pt-0.5">
            <IntegrationIcon
              integrationId={integration.id}
              iconUrl={integration.iconUrl}
              category={integration.category}
              size={22}
            />
          </div>
          <div className="flex min-w-0 flex-1 flex-col gap-1">
            <div className="flex items-center gap-2">
              <span className="text-sm font-medium">{integration.name}</span>
              <StatusChip
                isConnected={isConnected}
                failed={failed}
                state={state}
              />
            </div>
            <p className="text-xs font-light text-zinc-400">
              {connector && isConnected && !accountLabel ? (
                <StoredAccountSubtitle
                  integrationId={integration.id}
                  fallback={cardSubtitle(
                    integration,
                    isConnected,
                    toolsCount,
                    accountLabel,
                  )}
                />
              ) : (
                cardSubtitle(integration, isConnected, toolsCount, accountLabel)
              )}
            </p>
          </div>
        </div>

        {state === "add_account" && connectedAccounts?.length ? (
          <div className="flex flex-col gap-1.5">
            <span className="text-xs text-zinc-400">Already connected</span>
            <div className="flex flex-wrap gap-1.5">
              {connectedAccounts.map((name) => (
                <Chip key={name} size="sm" variant="soft">
                  {name}
                </Chip>
              ))}
            </div>
          </div>
        ) : null}

        {!isConnected && isAvailable && (
          <InlineConnectAction
            message={message}
            error={error}
            failed={failed}
            state={state}
            needsBearerToken={needsBearerToken}
            connector={connector}
            token={token}
            setToken={setToken}
            connecting={connecting}
            connect={connect}
          />
        )}
      </div>
    </div>
  );
}

export default function IntegrationConnectionPrompt({
  integration_connection_required,
}: IntegrationConnectionPromptProps) {
  const {
    integration_id,
    message,
    expired,
    add_account,
    connected_accounts,
    reconnect_account,
    integration_name,
  } = integration_connection_required;
  const { integrations, isPending, refreshIntegrations } = useIntegrations();
  const integration = integrations.find((i) => i.id === integration_id);
  // A connector the agent defined this turn is newer than the loaded list.
  const missing = !isPending && !integration;
  useEffect(() => {
    if (missing) refreshIntegrations();
  }, [missing, refreshIntegrations]);

  return (
    <CollapsibleListWrapper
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
        <IntegrationConnectCard
          integration={integration}
          message={message}
          expired={expired}
          addAccount={add_account}
          connectedAccounts={connected_accounts}
          reconnectAccountId={reconnect_account?.id}
        />
      ) : (
        // Catalog still loading: header from the streamed name + spinner, rather
        // than flashing empty until the integrations snapshot resolves.
        <div className="flex w-fit items-center gap-3 rounded-3xl bg-zinc-800/50 p-4 text-white">
          <Spinner size="sm" />
          <span className="text-sm font-medium">
            {integration_name ?? "Integration"}
          </span>
        </div>
      )}
    </CollapsibleListWrapper>
  );
}

import { Chip, Spinner } from "@heroui/react";
import { AlertCircleIcon } from "@icons";
import type { MyIntegrationItem } from "@shared/api/generated";
import {
  type ConnectionPromptState,
  connectionPromptState,
  PROMPT_ACTION_LABEL,
} from "@shared/utils";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { TruncatedText } from "@/components/shared/TruncatedText";
import { invalidateIntegrationCaches } from "@/features/integrations/api/queryKeys";
import { ConnectorConnect } from "@/features/integrations/components/ConnectorConnect";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import { IntegrationStatusChip } from "@/features/integrations/components/IntegrationStatusChip";
import { useIsSigningIn } from "@/features/integrations/hooks/useCliLogin";
import { useInlineIntegrationConnect } from "@/features/integrations/hooks/useInlineIntegrationConnect";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import { usePrimaryAccountName } from "@/features/integrations/hooks/usePrimaryAccountName";
import type {
  IntegrationConnectionData,
  KeyCredentials,
} from "@/features/integrations/types";
import { connectedAsLabel } from "@/utils/connectedAsLabel";

interface IntegrationConnectionPromptProps {
  integration_connection_required: IntegrationConnectionData;
}

interface IntegrationConnectCardProps {
  integration: MyIntegrationItem;
  expired?: boolean;
  addAccount?: boolean;
  connectedAccounts?: string[];
  reconnectAccountId?: string;
}

/** The line under the name: who it connected as, its tools once connected, else what it does. */
function cardSubtitle(
  integration: MyIntegrationItem,
  isConnected: boolean,
  toolsCount: number | null,
  accountLabel: string | null,
): string {
  if (isConnected && accountLabel) return connectedAsLabel(accountLabel);
  if (isConnected && toolsCount != null) return `${toolsCount} tools available`;
  return integration.connector?.capability ?? integration.description;
}

const SUBTITLE_CLASS_NAME = "text-xs font-light text-zinc-400";

/** A connected connector's subtitle read from its stored account, as after a reload. */
function StoredAccountSubtitle({
  integrationId,
  fallback,
}: {
  integrationId: string;
  fallback: string;
}) {
  const { name } = usePrimaryAccountName(integrationId);
  return (
    <TruncatedText lines={2} className={SUBTITLE_CLASS_NAME}>
      {name ? connectedAsLabel(name) : fallback}
    </TruncatedText>
  );
}

interface InlineConnectActionProps {
  integration: MyIntegrationItem;
  problem: string | null;
  failed: boolean;
  state: ConnectionPromptState;
  takesCredential: boolean;
  error: string | null;
  connecting: boolean;
  connect: (credentials?: KeyCredentials) => void;
  signedIn: (accountLabel: string) => void;
}

function InlineConnectAction({
  integration,
  problem,
  failed,
  state,
  takesCredential,
  error,
  connecting,
  connect,
  signedIn,
}: InlineConnectActionProps) {
  return (
    <div className="flex w-full flex-col gap-2.5">
      {/* The chat reply says why; the card only reports a connect that failed. */}
      {problem && (
        <div className="flex w-fit items-center gap-2 rounded-xl bg-warning-100/10 p-3">
          <AlertCircleIcon
            className="mt-0.5 shrink-0 text-warning-500"
            size={16}
          />
          <p className="text-xs text-warning-700 dark:text-warning-400">
            {problem}
          </p>
        </div>
      )}
      {takesCredential ? (
        <ConnectorConnect
          integrationId={integration.id}
          integrationName={integration.name}
          methods={integration.connectMethods}
          connector={integration.connector ?? null}
          size="sm"
          submitLabel={PROMPT_ACTION_LABEL[state]}
          isPending={connecting}
          error={failed ? error : null}
          onSubmitKey={connect}
          onSignedIn={signedIn}
        />
      ) : (
        <div className="flex">
          <GaiaButton
            variant="primary"
            isPending={connecting}
            onPress={() => connect()}
          >
            {PROMPT_ACTION_LABEL[state]}
          </GaiaButton>
        </div>
      )}
    </div>
  );
}

// Owns the inline connect flow; the credential stays in the card's form, never a
// chat message, a tool argument, or persisted anywhere.
function IntegrationConnectCard({
  integration,
  expired,
  addAccount,
  connectedAccounts,
  reconnectAccountId,
}: IntegrationConnectCardProps) {
  const signingIn = useIsSigningIn(integration.id);
  const { phase, toolsCount, accountLabel, error, connect, signedIn } =
    useInlineIntegrationConnect(integration.id, reconnectAccountId);

  const state = connectionPromptState(
    { expired, add_account: addAccount },
    integration.connectionState,
  );
  const isConnected = phase === "connected" || state === "connected";
  const isAvailable = integration.source === "custom" || integration.available;
  const connector = integration.connector ?? null;
  const subtitle = cardSubtitle(
    integration,
    isConnected,
    toolsCount,
    accountLabel,
  );
  // A connector, or an MCP server behind a bearer token, takes its credential in-card;
  // the value is POSTed straight to the API and never enters chat or the LLM.
  const takesCredential =
    connector !== null ||
    Boolean(integration.authType === "bearer" && integration.requiresAuth);
  const connecting = phase === "connecting";
  const failed = phase === "failed";
  // Only a failed connect gets words here; a key form shows its own refusal.
  const problem = failed && !takesCredential ? (error ?? null) : null;

  return (
    <div className="w-full max-w-md rounded-2xl bg-zinc-800 p-4 text-white">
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
            <div className="flex min-w-0 items-center gap-2">
              <TruncatedText className="text-sm font-medium">
                {integration.name}
              </TruncatedText>
              <IntegrationStatusChip
                // Adding an account leaves the integration connected while the card asks for more.
                state={
                  isConnected || state === "add_account" ? "connected" : state
                }
                failed={failed && !isConnected}
                connecting={signingIn && !isConnected}
              />
            </div>
            {connector && isConnected && !accountLabel ? (
              <StoredAccountSubtitle
                integrationId={integration.id}
                fallback={subtitle}
              />
            ) : (
              <TruncatedText lines={2} className={SUBTITLE_CLASS_NAME}>
                {subtitle}
              </TruncatedText>
            )}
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
            integration={integration}
            problem={problem}
            failed={failed}
            state={state}
            takesCredential={takesCredential}
            error={error ?? null}
            connecting={connecting}
            connect={connect}
            signedIn={signedIn}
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
    expired,
    add_account,
    connected_accounts,
    reconnect_account,
    integration_name,
  } = integration_connection_required;
  const queryClient = useQueryClient();
  const { integrations, isPending } = useIntegrations();
  const integration = integrations.find((i) => i.id === integration_id);
  // A connector the agent defined this turn is newer than the loaded list.
  const missing = !isPending && !integration;
  useEffect(() => {
    if (missing) invalidateIntegrationCaches(queryClient);
  }, [missing, queryClient]);

  return integration ? (
    <IntegrationConnectCard
      integration={integration}
      expired={expired}
      addAccount={add_account}
      connectedAccounts={connected_accounts}
      reconnectAccountId={reconnect_account?.id}
    />
  ) : (
    // Catalog still loading: the streamed name + spinner, rather than flashing
    // empty until the integrations snapshot resolves.
    <div className="flex w-full max-w-md items-center gap-3 rounded-2xl bg-zinc-800 p-4 text-white">
      <Spinner size="sm" />
      <TruncatedText className="text-sm font-medium">
        {integration_name ?? "Integration"}
      </TruncatedText>
    </div>
  );
}

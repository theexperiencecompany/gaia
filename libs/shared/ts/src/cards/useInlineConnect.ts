import { useConnectIntegration } from "@card-kit/app";
import { useCallback, useState } from "react";
import type {
  ConnectIntegrationRequest,
  ConnectIntegrationResponse,
} from "../api/generated";
import {
  CredentialRefusedError,
  connectOutcomeMessage,
  useConnectAttempt,
} from "./useConnectAttempt";

/** How a connect ended, on whichever app ran it. */
type ConnectResult = Pick<
  ConnectIntegrationResponse,
  "toolsCount" | "accountLabel" | "message" | "credentialRefused"
> & {
  /**
   * Web leaves for the service's sign-in; the desktop app opens it in a browser and stays;
   * the phone shows it over the chat, where it can be closed.
   */
  status:
    | ConnectIntegrationResponse["status"]
    | "redirecting"
    | "opened"
    | "dismissed";
};

/** What a key connect sends: an MCP server's one token, or a connector's fields by name. */
export type KeyCredentials = Pick<
  ConnectIntegrationRequest,
  "connector_fields"
>;

type ConnectPhase = "idle" | "connecting" | "connected" | "failed";

/**
 * Drives an integration connect from inside the chat card: no modal, no leaving
 * the conversation. Owns the attempt's phase and outcome; the credential itself
 * stays in the card's form and goes straight to the API, never into chat or tool_data.
 * The live catalog (/integrations/me) stays the source of truth once the phase settles.
 */
export function useInlineConnect(integrationId: string, accountId?: string) {
  const connectIntegration = useConnectIntegration();
  const { pending, error, refused, start, settle, fail } = useConnectAttempt();
  const [connected, setConnected] = useState(false);
  const [toolsCount, setToolsCount] = useState<number | null>(null);
  const [accountLabel, setAccountLabel] = useState<string | null>(null);

  const connect = useCallback(
    async (credentials?: KeyCredentials) => {
      setConnected(false);
      start();
      try {
        const result: ConnectResult = await connectIntegration(integrationId, {
          ...credentials,
          account_id: accountId,
        });
        if (result.status === "connected") {
          setToolsCount(result.toolsCount);
          setAccountLabel(result.accountLabel);
          setConnected(true);
          settle();
        } else if (result.status === "redirecting") {
          // OAuth: the browser is navigating away; leave the button spinning.
        } else if (
          result.status === "opened" ||
          result.status === "dismissed"
        ) {
          settle();
        } else {
          const message = connectOutcomeMessage(result);
          fail(
            result.credentialRefused
              ? new CredentialRefusedError(message)
              : message,
          );
        }
      } catch (e) {
        fail(e);
      }
    },
    [connectIntegration, integrationId, accountId, start, settle, fail],
  );

  /** A CLI sign-in the server finished: the same outcome as a key that connected. */
  const signedIn = useCallback(
    (label: string) => {
      setAccountLabel(label);
      setConnected(true);
      settle();
    },
    [settle],
  );

  let phase: ConnectPhase = "idle";
  if (connected) phase = "connected";
  else if (pending) phase = "connecting";
  else if (error) phase = "failed";

  return {
    phase,
    toolsCount,
    accountLabel,
    error,
    refused,
    connect,
    signedIn,
  };
}

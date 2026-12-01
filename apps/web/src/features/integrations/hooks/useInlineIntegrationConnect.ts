"use client";

import { useCallback, useState } from "react";

import {
  connectOutcomeMessage,
  useConnectAttempt,
} from "@/features/integrations/hooks/useConnectAttempt";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import type {
  ConnectIntegrationOutcome,
  KeyCredentials,
} from "@/features/integrations/types";

type ConnectPhase = "idle" | "connecting" | "connected" | "failed";

/**
 * Drives an integration connect from inside the chat card: no modal, no leaving
 * the conversation. Owns the attempt's phase and outcome; the credential itself
 * stays in the card's form and goes straight to the API, never into chat or tool_data.
 * The live catalog (/integrations/me) stays the source of truth once the phase settles.
 */
export function useInlineIntegrationConnect(
  integrationId: string,
  accountId?: string,
) {
  const { connectIntegrationWithoutToast } = useIntegrations();
  const attempt = useConnectAttempt();
  const [connected, setConnected] = useState(false);
  const [toolsCount, setToolsCount] =
    useState<ConnectIntegrationOutcome["toolsCount"]>(null);
  const [accountLabel, setAccountLabel] =
    useState<ConnectIntegrationOutcome["accountLabel"]>(null);

  const { start, settle, fail } = attempt;

  const connect = useCallback(
    async (credentials?: KeyCredentials) => {
      setConnected(false);
      start();
      try {
        const result = await connectIntegrationWithoutToast(integrationId, {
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
        } else {
          fail(connectOutcomeMessage(result));
        }
      } catch (e) {
        fail(e);
      }
    },
    [
      connectIntegrationWithoutToast,
      integrationId,
      accountId,
      start,
      settle,
      fail,
    ],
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
  else if (attempt.pending) phase = "connecting";
  else if (attempt.error) phase = "failed";

  return {
    phase,
    toolsCount,
    accountLabel,
    error: attempt.error ?? undefined,
    connect,
    signedIn,
  };
}

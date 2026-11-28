"use client";

import { useCallback, useState } from "react";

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
  const [phase, setPhase] = useState<ConnectPhase>("idle");
  const [toolsCount, setToolsCount] =
    useState<ConnectIntegrationOutcome["toolsCount"]>(null);
  const [accountLabel, setAccountLabel] =
    useState<ConnectIntegrationOutcome["accountLabel"]>(null);
  const [error, setError] = useState<string | undefined>();

  const connect = useCallback(
    async (credentials?: KeyCredentials) => {
      setPhase("connecting");
      setError(undefined);
      try {
        const result = await connectIntegrationWithoutToast(integrationId, {
          ...credentials,
          account_id: accountId,
        });
        if (result.status === "connected") {
          setToolsCount(result.toolsCount);
          setAccountLabel(result.accountLabel);
          setPhase("connected");
        } else if (result.status === "redirecting") {
          // OAuth: the browser is navigating away; leave the button spinning.
        } else {
          setPhase("failed");
          setError(`Connection failed: ${result.status}`);
        }
      } catch (e) {
        setPhase("failed");
        setError(e instanceof Error ? e.message : "Connection failed");
      }
    },
    [connectIntegrationWithoutToast, integrationId, accountId],
  );

  /** A CLI sign-in the server finished: the same outcome as a key that connected. */
  const signedIn = useCallback((label: string) => {
    setAccountLabel(label);
    setError(undefined);
    setPhase("connected");
  }, []);

  return { phase, toolsCount, accountLabel, error, connect, signedIn };
}

"use client";

import { useCallback, useState } from "react";

import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import type { ConnectIntegrationOutcome } from "@/features/integrations/types";

type ConnectPhase = "idle" | "connecting" | "connected" | "failed";

/**
 * Drives an integration connect from inside the chat card — no modal, no leaving
 * the conversation. Owns the local phase + the bearer token (React state only,
 * cleared once the attempt settles, never persisted to chat/tool_data). The live catalog
 * (/integrations/me) remains the source of truth once the phase settles.
 */
export function useInlineIntegrationConnect(
  integrationId: string,
  accountId?: string,
) {
  const { connectIntegrationWithoutToast } = useIntegrations();
  const [phase, setPhase] = useState<ConnectPhase>("idle");
  const [token, setToken] = useState("");
  const [toolsCount, setToolsCount] =
    useState<ConnectIntegrationOutcome["toolsCount"]>(null);
  const [accountLabel, setAccountLabel] =
    useState<ConnectIntegrationOutcome["accountLabel"]>(null);
  const [error, setError] = useState<string | undefined>();

  const connect = useCallback(
    async (bearerToken?: string) => {
      setPhase("connecting");
      setError(undefined);
      try {
        const result = await connectIntegrationWithoutToast(integrationId, {
          bearerToken,
          accountId,
        });
        if (result.status === "connected") {
          setToolsCount(result.toolsCount);
          setAccountLabel(result.accountLabel);
          setToken(""); // drop the secret the moment it's no longer needed
          setPhase("connected");
        } else if (result.status === "redirecting") {
          // OAuth: the browser is navigating away; leave the button spinning.
        } else {
          setToken("");
          setPhase("failed");
          setError(`Connection failed: ${result.status}`);
        }
      } catch (e) {
        setToken("");
        setPhase("failed");
        setError(e instanceof Error ? e.message : "Connection failed");
      }
    },
    [connectIntegrationWithoutToast, integrationId, accountId],
  );

  return { phase, token, setToken, toolsCount, accountLabel, error, connect };
}

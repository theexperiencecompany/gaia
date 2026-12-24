import { useIntegrations } from "@card-kit/app";
import { useCallback, useState } from "react";

/** How a connect ended, on whichever app ran it. */
interface ConnectResult {
  /**
   * Web leaves for the service's sign-in; the desktop app opens it in a browser and stays;
   * the phone shows it over the chat, where it can be closed.
   */
  status:
    | "connected"
    | "redirecting"
    | "redirect"
    | "opened"
    | "dismissed"
    | "error";
  toolsCount: number | null;
}

type ConnectPhase = "idle" | "connecting" | "connected" | "failed";

/**
 * Drives an integration connect from inside the chat card — no modal, no leaving
 * the conversation. Owns the local phase + the bearer token (React state only,
 * cleared on success, never persisted to chat/tool_data). The live catalog
 * (/integrations/me) remains the source of truth once the phase settles.
 */
export function useInlineConnect(integrationId: string, accountId?: string) {
  const { connectIntegration } = useIntegrations();
  const [phase, setPhase] = useState<ConnectPhase>("idle");
  const [token, setToken] = useState("");
  const [toolsCount, setToolsCount] = useState<number | null>(null);
  const [error, setError] = useState<string | undefined>();

  const connect = useCallback(
    async (bearerToken?: string) => {
      setPhase("connecting");
      setError(undefined);
      try {
        const result: ConnectResult = await connectIntegration(integrationId, {
          bearerToken,
          accountId,
        });
        if (result.status === "connected") {
          setToolsCount(result.toolsCount);
          setToken(""); // drop the secret the moment it's no longer needed
          setPhase("connected");
        } else if (result.status === "redirecting") {
          // OAuth: the browser is navigating away; leave the button spinning.
        } else if (
          result.status === "opened" ||
          result.status === "dismissed"
        ) {
          setPhase("idle");
        } else {
          setPhase("failed");
          setError(`Connection failed: ${result.status}`);
        }
      } catch (e) {
        setPhase("failed");
        setError(e instanceof Error ? e.message : "Connection failed");
      }
    },
    [connectIntegration, integrationId, accountId],
  );

  return { phase, token, setToken, toolsCount, error, connect };
}
